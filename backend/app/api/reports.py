"""AI Summarization, HR review, report approval, and PDF export APIs."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.api.admin import _load_platform_settings
from app.api.deps import get_client_ip, require_roles, write_audit_log
from app.api.interviews import resolve_interview_or_404
from app.core.config import get_settings
from app.database.base import utcnow
from app.database.session import get_db
from app.models.interview import ExitInterview
from app.models.nlp import AISummary, HRReview, TranscriptSegment, TranscriptionJob, Translation
from app.models.user import User
from app.schemas.report import (
    ExitInterviewSummaryData,
    FullInterviewReportResponse,
    ReportApproveRequest,
    ReportEmployeeInfo,
    ReportInterviewInfo,
    SummaryResponse,
    SummaryReviewUpdate,
)
from app.schemas.transcript import TranscriptSegmentOut
from app.services.diarization.speaker_mapper import format_timestamp
from app.services.reports.pdf_generator import generate_exit_interview_pdf
from app.services.summarization.ollama_summarizer import (
    OllamaSummarizer,
    SummarizationError,
    format_summary_markdown,
)

router = APIRouter(tags=["AI Summary & Reports"])


def get_summarizer_service() -> OllamaSummarizer:
    """Dependency returning OllamaSummarizer (overridable in tests)."""
    return OllamaSummarizer()


def _build_transcript_for_llm(db: Session, interview_id: int) -> str:
    segments = db.scalars(
        select(TranscriptSegment)
        .where(TranscriptSegment.interview_id == interview_id)
        .order_by(TranscriptSegment.start_time_sec.asc(), TranscriptSegment.segment_index.asc())
    ).all()
    if not segments:
        return ""

    translations = db.scalars(
        select(Translation).where(Translation.interview_id == interview_id)
    ).all()
    trans_map = {t.segment_id: (t.edited_translated_text or t.translated_text) for t in translations}

    lines: list[str] = []
    for seg in segments:
        ts = format_timestamp(seg.start_time_sec)
        original = seg.edited_text or seg.original_text
        translated = trans_map.get(seg.id)
        if translated and seg.original_language != "en":
            lines.append(f"[{ts}] {seg.speaker_label}: {translated} (Original [{seg.original_language}]: {original})")
        else:
            lines.append(f"[{ts}] {seg.speaker_label}: {original}")
    return "\n".join(lines)


def run_interview_summarization(
    db: Session,
    interview: ExitInterview,
    *,
    summarizer: OllamaSummarizer | None = None,
) -> AISummary:
    """Generate and validate structured Qwen3 summary for an interview's transcript."""
    transcript_text = _build_transcript_for_llm(db, interview.id)
    if not transcript_text:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot summarize before a transcript is generated.",
        )

    engine = summarizer or OllamaSummarizer()
    existing = db.scalar(select(AISummary).where(AISummary.interview_id == interview.id))

    try:
        output = engine.summarize(transcript_text)
    except SummarizationError as exc:
        if existing is None:
            existing = AISummary(
                interview_id=interview.id,
                model_name=engine.model_name,
                status="Failed",
                structured_json={},
                attempt_count=3,
                error_message=str(exc),
            )
            db.add(existing)
        else:
            existing.status = "Failed"
            existing.error_message = str(exc)
            existing.attempt_count += 1
        db.commit()
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    payload_dict = output.data.model_dump()
    if existing is None:
        existing = AISummary(
            interview_id=interview.id,
            model_name=output.model_name,
            status="Completed",
            executive_summary=output.data.executive_summary,
            structured_json=payload_dict,
            raw_response=output.raw_response,
            attempt_count=output.attempts,
            error_message=None,
            generated_at=utcnow(),
        )
        db.add(existing)
    else:
        existing.model_name = output.model_name
        existing.status = "Completed"
        existing.executive_summary = output.data.executive_summary
        existing.structured_json = payload_dict
        existing.raw_response = output.raw_response
        existing.attempt_count = output.attempts
        existing.error_message = None
        existing.generated_at = utcnow()

    db.flush()
    return existing


def _compose_summary_response(
    interview: ExitInterview,
    ai_summary: AISummary,
    review: HRReview | None,
) -> SummaryResponse:
    ai_data = ExitInterviewSummaryData.model_validate(ai_summary.structured_json or {})
    effective = (
        ExitInterviewSummaryData.model_validate(review.edited_summary_json)
        if review and review.edited_summary_json
        else ai_data
    )
    return SummaryResponse(
        interview_id=interview.id,
        interview_code=interview.interview_code,
        model_name=ai_summary.model_name,
        status=ai_summary.status,
        attempt_count=ai_summary.attempt_count,
        generated_at=ai_summary.generated_at,
        ai_summary=ai_data,
        effective_summary=effective,
        formatted_summary=format_summary_markdown(effective),
        hr_observations=review.hr_observations if review else None,
        hr_corrections=review.hr_corrections if review else None,
        approval_status=review.approval_status if review else "Draft",
        approved_at=review.approved_at if review else None,
    )


def _assemble_full_report(db: Session, interview: ExitInterview) -> FullInterviewReportResponse:
    segments = db.scalars(
        select(TranscriptSegment)
        .where(TranscriptSegment.interview_id == interview.id)
        .order_by(TranscriptSegment.start_time_sec.asc(), TranscriptSegment.segment_index.asc())
    ).all()
    translations = db.scalars(
        select(Translation).where(Translation.interview_id == interview.id)
    ).all()
    trans_map = {t.segment_id: (t.edited_translated_text or t.translated_text) for t in translations}

    job = db.scalar(
        select(TranscriptionJob)
        .where(TranscriptionJob.interview_id == interview.id)
        .order_by(TranscriptionJob.id.desc())
    )
    ai_summary = db.scalar(select(AISummary).where(AISummary.interview_id == interview.id))
    review = db.scalar(select(HRReview).where(HRReview.interview_id == interview.id))
    reviewer = db.get(User, review.reviewer_id) if review else None

    ai_data = (
        ExitInterviewSummaryData.model_validate(ai_summary.structured_json)
        if ai_summary and ai_summary.structured_json
        else None
    )
    effective = (
        ExitInterviewSummaryData.model_validate(review.edited_summary_json)
        if review and review.edited_summary_json
        else ai_data
    )

    recordings = [
        {
            "id": r.id,
            "source_filename": r.source_filename,
            "format": r.format,
            "duration_seconds": r.duration_seconds,
            "status": r.status,
            "stream_url": f"/api/interviews/{interview.interview_code}/recording/stream?recording_id={r.id}",
        }
        for r in interview.recordings
        if r.deleted_at is None
    ]

    return FullInterviewReportResponse(
        employee=ReportEmployeeInfo(
            employee_code=interview.employee.employee_code,
            full_name=interview.employee.full_name,
            email=interview.employee.email,
            phone=interview.employee.phone,
            business_unit=interview.employee.business_unit,
            department=interview.employee.department.name if interview.employee.department else "—",
            designation=interview.employee.designation,
            reporting_manager=interview.employee.reporting_manager,
            ctc=interview.employee.ctc,
            date_of_joining=interview.employee.date_of_joining,
            resignation_date=interview.employee.resignation_date,
            last_working_day=interview.employee.last_working_day,
            resignation_reason=interview.employee.resignation_reason,
        ),
        interview=ReportInterviewInfo(
            interview_id=interview.id,
            interview_code=interview.interview_code,
            reviewer_owner=interview.interviewer.full_name,
            submitted_at=interview.created_at,
            processed_at=interview.processed_at,
            preferred_language=interview.preferred_language,
            detected_language=job.detected_language if job else None,
            status=interview.status,
        ),
        recordings=recordings,
        segments=[
            TranscriptSegmentOut(
                id=s.id,
                interview_id=s.interview_id,
                segment_index=s.segment_index,
                speaker_label=s.speaker_label,
                start_time_sec=s.start_time_sec,
                end_time_sec=s.end_time_sec,
                original_language=s.original_language,
                original_text=s.original_text,
                edited_text=s.edited_text,
                display_text=s.edited_text or s.original_text,
                translated_text=trans_map.get(s.id),
                confidence=s.confidence,
                is_edited=s.is_edited,
                updated_at=s.updated_at,
            )
            for s in segments
        ],
        ai_summary=ai_data,
        effective_summary=effective,
        summary_status=ai_summary.status if ai_summary else None,
        summary_model=ai_summary.model_name if ai_summary else None,
        hr_observations=review.hr_observations if review else None,
        hr_corrections=review.hr_corrections if review else None,
        approval_status=review.approval_status if review else "Draft",
        approved_at=review.approved_at if review else None,
        reviewer_name=reviewer.full_name if reviewer else None,
    )


@router.post("/interviews/{interview_ref}/summarize", response_model=SummaryResponse)
def generate_interview_summary(
    interview_ref: str,
    request: Request,
    current_user: User = Depends(require_roles("admin", "hr")),
    db: Session = Depends(get_db),
    summarizer: OllamaSummarizer = Depends(get_summarizer_service),
) -> SummaryResponse:
    """Run local Qwen3 summarization via Ollama and store validated structured JSON."""
    interview = resolve_interview_or_404(db, interview_ref)
    ai_summary = run_interview_summarization(db, interview, summarizer=summarizer)
    review = db.scalar(select(HRReview).where(HRReview.interview_id == interview.id))

    write_audit_log(
        db,
        action="summary.generate",
        resource_type="ai_summary",
        resource_id=ai_summary.id,
        actor=current_user,
        details={"model": ai_summary.model_name, "attempts": ai_summary.attempt_count},
        ip_address=get_client_ip(request),
    )
    db.commit()
    db.refresh(ai_summary)
    return _compose_summary_response(interview, ai_summary, review)


@router.get("/interviews/{interview_ref}/summary", response_model=SummaryResponse)
def get_interview_summary(
    interview_ref: str,
    current_user: User = Depends(require_roles("admin", "hr", "interviewer")),
    db: Session = Depends(get_db),
) -> SummaryResponse:
    """Fetch AI summary and HR edited summary/observations."""
    interview = resolve_interview_or_404(db, interview_ref)
    if current_user.role.name == "interviewer" and interview.interviewer_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    ai_summary = db.scalar(select(AISummary).where(AISummary.interview_id == interview.id))
    if ai_summary is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Summary not generated yet.")
    review = db.scalar(select(HRReview).where(HRReview.interview_id == interview.id))
    return _compose_summary_response(interview, ai_summary, review)


@router.put("/interviews/{interview_ref}/summary", response_model=SummaryResponse)
def update_interview_summary_review(
    interview_ref: str,
    payload: SummaryReviewUpdate,
    request: Request,
    current_user: User = Depends(require_roles("admin", "hr")),
    db: Session = Depends(get_db),
) -> SummaryResponse:
    """Save HR edits to the summary, observations, and corrections without overwriting raw AI output."""
    interview = resolve_interview_or_404(db, interview_ref)
    ai_summary = db.scalar(select(AISummary).where(AISummary.interview_id == interview.id))
    if ai_summary is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Generate AI summary first.")

    review = db.scalar(select(HRReview).where(HRReview.interview_id == interview.id))
    if review is None:
        review = HRReview(
            interview_id=interview.id,
            reviewer_id=current_user.id,
            approval_status="Draft",
        )
        db.add(review)

    review.reviewer_id = current_user.id
    if payload.edited_summary is not None:
        review.edited_summary_json = payload.edited_summary.model_dump()
    if payload.hr_observations is not None:
        review.hr_observations = payload.hr_observations.strip() or None
    if payload.hr_corrections is not None:
        review.hr_corrections = payload.hr_corrections.strip() or None

    write_audit_log(
        db,
        action="summary.hr_edit",
        resource_type="hr_review",
        resource_id=interview.id,
        actor=current_user,
        details={"interview_code": interview.interview_code},
        ip_address=get_client_ip(request),
    )
    db.commit()
    db.refresh(review)
    return _compose_summary_response(interview, ai_summary, review)


@router.get("/interviews/{interview_ref}/report", response_model=FullInterviewReportResponse)
def get_full_interview_report(
    interview_ref: str,
    current_user: User = Depends(require_roles("admin", "hr", "interviewer")),
    db: Session = Depends(get_db),
) -> FullInterviewReportResponse:
    """Return complete interview report (employee, interview, recordings, transcript, summary, review)."""
    interview = resolve_interview_or_404(db, interview_ref)
    if current_user.role.name == "interviewer" and interview.interviewer_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    return _assemble_full_report(db, interview)


@router.post("/interviews/{interview_ref}/approve", response_model=FullInterviewReportResponse)
def approve_interview_report(
    interview_ref: str,
    payload: ReportApproveRequest,
    request: Request,
    current_user: User = Depends(require_roles("admin", "hr")),
    db: Session = Depends(get_db),
) -> FullInterviewReportResponse:
    """Approve the final exit interview report and archive its generated PDF."""
    interview = resolve_interview_or_404(db, interview_ref)
    ai_summary = db.scalar(select(AISummary).where(AISummary.interview_id == interview.id))
    if ai_summary is None or ai_summary.status != "Completed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot approve a report before AI summary generation completes.",
        )

    review = db.scalar(select(HRReview).where(HRReview.interview_id == interview.id))
    if review is None:
        review = HRReview(interview_id=interview.id, reviewer_id=current_user.id)
        db.add(review)

    review.reviewer_id = current_user.id
    if payload.hr_observations is not None:
        review.hr_observations = payload.hr_observations.strip() or None
    if payload.hr_corrections is not None:
        review.hr_corrections = payload.hr_corrections.strip() or None
    review.approval_status = "Approved"
    review.approved_at = utcnow()
    db.flush()

    full_report = _assemble_full_report(db, interview)
    settings = get_settings()
    pdf_path = settings.STORAGE_ROOT / "reports" / f"{interview.interview_code}_report.pdf"
    platform_cfg = _load_platform_settings()
    generate_exit_interview_pdf(
        full_report,
        company_name=platform_cfg.company_name,
        output_path=pdf_path,
    )
    review.pdf_report_path = str(pdf_path)

    write_audit_log(
        db,
        action="report.approve",
        resource_type="hr_review",
        resource_id=review.id,
        actor=current_user,
        details={"interview_code": interview.interview_code, "pdf_path": str(pdf_path)},
        ip_address=get_client_ip(request),
    )
    db.commit()
    return _assemble_full_report(db, interview)


@router.get("/interviews/{interview_ref}/report/pdf")
def download_interview_report_pdf(
    interview_ref: str,
    request: Request,
    current_user: User = Depends(require_roles("admin", "hr", "interviewer")),
    db: Session = Depends(get_db),
) -> Response:
    """Generate and download a corporate Exit Interview PDF report."""
    interview = resolve_interview_or_404(db, interview_ref)
    if current_user.role.name == "interviewer" and interview.interviewer_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    full_report = _assemble_full_report(db, interview)
    platform_cfg = _load_platform_settings()
    pdf_bytes = generate_exit_interview_pdf(
        full_report,
        company_name=platform_cfg.company_name,
    )

    write_audit_log(
        db,
        action="report.download_pdf",
        resource_type="exit_interview",
        resource_id=interview.id,
        actor=current_user,
        details={"interview_code": interview.interview_code},
        ip_address=get_client_ip(request),
    )
    db.commit()

    filename = f"{interview.interview_code}_Exit_Interview_Report.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
