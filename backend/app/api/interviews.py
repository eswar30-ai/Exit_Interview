"""Uploaded exit interview submission listing, detail, update, archive, and language APIs."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_client_ip, get_current_user, require_roles, write_audit_log
from app.database.base import utcnow
from app.database.session import get_db
from app.models.employee import Employee
from app.models.interview import ExitInterview
from app.models.nlp import AISummary, HRReview, TranscriptionJob
from app.models.user import User
from app.schemas.interview import (
    InterviewListResponse,
    InterviewOut,
    InterviewPersonRef,
    InterviewUpdate,
    PRIORITY_LANGUAGES,
    QueueItemOut,
    QueueListResponse,
    RecordingSummaryOut,
)

router = APIRouter(tags=["Exit Interviews"])


def resolve_interview_or_404(db: Session, interview_ref: str) -> ExitInterview:
    """Resolve an active ExitInterview by numeric ID or interview_code (e.g. EX-2026-001)."""
    stmt = (
        select(ExitInterview)
        .options(
            joinedload(ExitInterview.employee).joinedload(Employee.department),
            joinedload(ExitInterview.interviewer),
            joinedload(ExitInterview.recordings),
        )
        .where(ExitInterview.deleted_at.is_(None))
    )
    if interview_ref.isdigit():
        stmt = stmt.where(ExitInterview.id == int(interview_ref))
    else:
        stmt = stmt.where(func.upper(ExitInterview.interview_code) == interview_ref.strip().upper())

    interview = db.scalar(stmt)
    if interview is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exit interview not found.")
    return interview


def next_interview_code(db: Session, year: int) -> str:
    prefix = f"EX-{year}-"
    existing_codes = db.scalars(
        select(ExitInterview.interview_code).where(ExitInterview.interview_code.like(f"{prefix}%"))
    ).all()
    max_seq = 0
    for code in existing_codes:
        tail = code[len(prefix):]
        if tail.isdigit():
            max_seq = max(max_seq, int(tail))
    return f"{prefix}{max_seq + 1:03d}"


def build_interview_out(
    interview: ExitInterview,
    *,
    detected_language: str | None = None,
    has_report: bool = False,
    approval_status: str | None = None,
) -> InterviewOut:
    """Serialize an ExitInterview ORM instance into `InterviewOut`."""
    active_recs = [
        RecordingSummaryOut.model_validate(r)
        for r in interview.recordings
        if r.deleted_at is None
    ]
    return InterviewOut(
        id=interview.id,
        interview_code=interview.interview_code,
        employee=InterviewPersonRef(
            id=interview.employee.id,
            name=interview.employee.full_name,
            email=interview.employee.email,
            code=interview.employee.employee_code,
            department=interview.employee.department.name if interview.employee.department else None,
            business_unit=interview.employee.business_unit,
            designation=interview.employee.designation,
            reporting_manager=interview.employee.reporting_manager,
            resignation_date=interview.employee.resignation_date,
            last_working_day=interview.employee.last_working_day,
        ),
        interviewer=InterviewPersonRef(
            id=interview.interviewer.id,
            name=interview.interviewer.full_name,
            email=interview.interviewer.email,
        ),
        notes=interview.notes,
        status=interview.status,
        preferred_language=interview.preferred_language,
        detected_language=detected_language,
        translate_to_english=interview.translate_to_english,
        has_audio=len(active_recs) > 0,
        has_report=has_report,
        approval_status=approval_status,
        processed_at=interview.processed_at,
        recordings=active_recs,
        created_at=interview.created_at,
        updated_at=interview.updated_at,
    )


def _load_interview_meta_maps(
    db: Session, interview_ids: list[int]
) -> tuple[dict[int, str | None], set[int], dict[int, str]]:
    if not interview_ids:
        return {}, set(), {}
    jobs = db.scalars(
        select(TranscriptionJob)
        .where(TranscriptionJob.interview_id.in_(interview_ids))
        .order_by(TranscriptionJob.id.desc())
    ).all()
    lang_map: dict[int, str | None] = {}
    for job in jobs:
        if job.interview_id not in lang_map:
            lang_map[job.interview_id] = job.detected_language

    sum_ids = set(
        db.scalars(
            select(AISummary.interview_id).where(
                AISummary.interview_id.in_(interview_ids),
                AISummary.status == "Completed",
            )
        ).all()
    )
    reviews = db.scalars(
        select(HRReview).where(HRReview.interview_id.in_(interview_ids))
    ).all()
    approval_map = {rev.interview_id: rev.approval_status for rev in reviews}
    return lang_map, sum_ids, approval_map


@router.get("/languages")
def list_supported_languages(_: User = Depends(get_current_user)) -> list[dict[str, str]]:
    """Return initial priority Indian languages and Auto-detect option."""
    return [{"code": k, "name": v} for k, v in PRIORITY_LANGUAGES.items()]


@router.get("/interviews/queue", response_model=QueueListResponse)
def list_audio_queue(
    include_failed: bool = Query(default=True),
    _: User = Depends(require_roles("admin", "hr")),
    db: Session = Depends(get_db),
) -> QueueListResponse:
    """List audio files currently processing or waiting in the queue (HR-safe metadata only)."""
    statuses = ["Processing", "Queued", "Pending"]
    if include_failed:
        statuses.append("Failed")

    rows = (
        db.scalars(
            select(ExitInterview)
            .options(
                joinedload(ExitInterview.employee).joinedload(Employee.department),
                joinedload(ExitInterview.recordings),
            )
            .where(
                ExitInterview.deleted_at.is_(None),
                ExitInterview.status.in_(statuses),
            )
            .order_by(ExitInterview.id.asc())
        )
        .unique()
        .all()
    )

    lang_map, _, _ = _load_interview_meta_maps(db, [r.id for r in rows])
    items: list[QueueItemOut] = []
    waiting_pos = 1
    active_count = 0
    waiting_count = 0
    failed_count = 0

    for iv in rows:
        pos = 0
        if iv.status == "Processing":
            active_count += 1
            pos = 0
        elif iv.status in {"Queued", "Pending"}:
            waiting_count += 1
            pos = waiting_pos
            waiting_pos += 1
        elif iv.status == "Failed":
            failed_count += 1
            pos = 0

        items.append(
            QueueItemOut(
                interview_id=iv.id,
                interview_code=iv.interview_code,
                employee_code=iv.employee.employee_code,
                employee_name=iv.employee.full_name,
                department=iv.employee.department.name if iv.employee.department else "General",
                designation=iv.employee.designation,
                status=iv.status,
                queue_position=pos,
                preferred_language=iv.preferred_language,
                detected_language=lang_map.get(iv.id),
                has_audio=any(r.deleted_at is None for r in iv.recordings),
                submitted_at=iv.created_at,
            )
        )

    # Order UI items: Processing first, then Queued/Pending ascending, then Failed newest
    items.sort(key=lambda x: (0 if x.status == "Processing" else (1 if x.status in {"Queued", "Pending"} else 2), x.queue_position, x.interview_id))
    return QueueListResponse(
        items=items,
        active_count=active_count,
        waiting_count=waiting_count,
        failed_count=failed_count,
    )


@router.get("/interviews", response_model=InterviewListResponse)
def list_interviews(
    search: str | None = Query(default=None, max_length=120),
    status_filter: str | None = Query(default=None, alias="status", max_length=32),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InterviewListResponse:
    """List uploaded exit interviews with search, status filtering, and pagination."""
    filters = [ExitInterview.deleted_at.is_(None)]
    if status_filter:
        filters.append(ExitInterview.status == status_filter)
    if search and search.strip():
        term = f"%{search.strip().lower()}%"
        filters.append(
            or_(
                func.lower(ExitInterview.interview_code).like(term),
                ExitInterview.employee.has(
                    or_(
                        func.lower(Employee.full_name).like(term),
                        func.lower(Employee.employee_code).like(term),
                    )
                ),
            )
        )

    total = db.scalar(select(func.count(ExitInterview.id)).where(*filters)) or 0
    rows = (
        db.scalars(
            select(ExitInterview)
            .options(
                joinedload(ExitInterview.employee).joinedload(Employee.department),
                joinedload(ExitInterview.interviewer),
                joinedload(ExitInterview.recordings),
            )
            .where(*filters)
            .order_by(ExitInterview.created_at.desc(), ExitInterview.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .unique()
        .all()
    )

    lang_map, sum_ids, approval_map = _load_interview_meta_maps(db, [row.id for row in rows])
    return InterviewListResponse(
        items=[
            build_interview_out(
                row,
                detected_language=lang_map.get(row.id),
                has_report=row.id in sum_ids,
                approval_status=approval_map.get(row.id) or ("Draft" if row.id in sum_ids else None),
            )
            for row in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/interviews/{interview_ref}", response_model=InterviewOut)
def get_interview(
    interview_ref: str,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InterviewOut:
    """Get full exit interview details by ID or interview code."""
    iv = resolve_interview_or_404(db, interview_ref)
    lang_map, sum_ids, approval_map = _load_interview_meta_maps(db, [iv.id])
    return build_interview_out(
        iv,
        detected_language=lang_map.get(iv.id),
        has_report=iv.id in sum_ids,
        approval_status=approval_map.get(iv.id) or ("Draft" if iv.id in sum_ids else None),
    )


@router.put("/interviews/{interview_ref}", response_model=InterviewOut)
def update_interview(
    interview_ref: str,
    payload: InterviewUpdate,
    request: Request,
    current_user: User = Depends(require_roles("admin", "hr")),
    db: Session = Depends(get_db),
) -> InterviewOut:
    """Update notes, preferred language, or translation setting for an interview."""
    interview = resolve_interview_or_404(db, interview_ref)
    updates = payload.model_dump(exclude_unset=True)
    if "notes" in updates:
        interview.notes = updates["notes"].strip() if updates["notes"] else None
    if "preferred_language" in updates and updates["preferred_language"]:
        interview.preferred_language = updates["preferred_language"]
    if "translate_to_english" in updates and updates["translate_to_english"] is not None:
        interview.translate_to_english = updates["translate_to_english"]

    write_audit_log(
        db,
        action="interview.update",
        resource_type="exit_interview",
        resource_id=interview.id,
        actor=current_user,
        details={"updated_fields": sorted(updates.keys())},
        ip_address=get_client_ip(request),
    )
    db.commit()
    return build_interview_out(resolve_interview_or_404(db, str(interview.id)))


@router.delete("/interviews/{interview_ref}")
def archive_interview(
    interview_ref: str,
    request: Request,
    current_user: User = Depends(require_roles("admin", "hr")),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Soft-delete an uploaded interview record."""
    interview = resolve_interview_or_404(db, interview_ref)
    interview.deleted_at = utcnow()
    write_audit_log(
        db,
        action="interview.archive",
        resource_type="exit_interview",
        resource_id=interview.id,
        actor=current_user,
        details={"interview_code": interview.interview_code},
        ip_address=get_client_ip(request),
    )
    db.commit()
    return {"message": f"Interview {interview.interview_code} archived."}
