"""External-team and HR direct audio-upload intake API (transcribe + translate + Qwen3 summary)."""

from __future__ import annotations

import logging
import secrets
from datetime import date, timedelta
from pathlib import Path

import jwt
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.api.admin import _load_platform_settings
from app.api.deps import bearer_scheme, get_client_ip, write_audit_log
from app.api.interviews import next_interview_code, resolve_interview_or_404
from app.api.reports import _assemble_full_report
from app.core.config import get_settings
from app.core.security import decode_access_token
from app.database.base import utcnow
from app.database.session import get_db
from app.models.employee import Department, Employee
from app.models.interview import ExitInterview, MeetingRecording
from app.models.nlp import AISummary, TranscriptionJob
from app.models.user import Role, User
from app.schemas.intake import IntakeAudioResponse, IntakeEmployeeInfo
from app.schemas.interview import PRIORITY_LANGUAGES
from app.schemas.report import ExitInterviewSummaryData
from app.services.recording.audio_processor import AudioProcessingError, FFmpegAudioProcessor
from app.services.recording.storage_manager import compute_file_sha256
from app.services.reports.pdf_generator import generate_exit_interview_pdf
from app.services.speech_to_text.base import STTService
from app.services.summarization.ollama_summarizer import (
    OllamaSummarizer,
    format_summary_markdown,
)
from app.services.translation.indictrans2_service import IndicTrans2Service
from app.workers.local_queue import is_redis_broker_reachable, serial_audio_queue
from app.workers.tasks import process_interview_recording_task

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Audio Intake API"])

ALLOWED_AUDIO_EXTENSIONS = {".wav", ".mp3", ".ogg", ".opus", ".m4a", ".webm", ".flac", ".aac"}


def get_intake_audio_processor() -> FFmpegAudioProcessor:
    return FFmpegAudioProcessor()


def get_intake_stt_service() -> STTService | None:
    return None


def get_intake_translator() -> IndicTrans2Service | None:
    return None


def get_intake_summarizer() -> OllamaSummarizer | None:
    return None


def _optional_auth_user(
    credentials: HTTPAuthorizationCredentials | None,
    db: Session,
) -> User | None:
    if credentials is None or not credentials.credentials:
        return None
    try:
        payload = decode_access_token(credentials.credentials)
        user_id = int(payload["uid"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return None
    return db.scalar(
        select(User)
        .options(joinedload(User.role))
        .where(User.id == user_id, User.deleted_at.is_(None), User.is_active.is_(True))
    )


def resolve_intake_actor(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> tuple[User | None, str]:
    """Authenticate either a configured `X-API-Key` service client or an HR/Admin JWT user."""
    settings = get_settings()
    if x_api_key is not None:
        configured = (settings.TEAM_INTAKE_API_KEY or "").strip()
        if not configured or not secrets.compare_digest(x_api_key.strip(), configured):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or disabled X-API-Key.",
            )
        return None, "api-key:team-intake"

    user = _optional_auth_user(credentials, db)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Provide a valid X-API-Key header or HR/Admin Bearer token.",
        )
    role_name = user.role.name if user.role else ""
    if role_name not in {"admin", "hr"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only HR or Admin users may upload interview audio.",
        )
    return user, user.email


def _default_owner(db: Session, actor_user: User | None) -> User:
    if actor_user is not None:
        return actor_user
    hr_user = db.scalar(
        select(User)
        .join(Role, User.role_id == Role.id)
        .where(User.deleted_at.is_(None), User.is_active.is_(True), Role.name.in_(["hr", "admin"]))
        .order_by(User.id.asc())
    )
    if hr_user is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No active HR or Admin user available to assign intake record.",
        )
    return hr_user


def _parse_optional_date(raw: str | None, field_name: str) -> date | None:
    if raw is None or not raw.strip():
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid date format for '{field_name}': '{raw}'. Expected YYYY-MM-DD.",
        ) from exc


def _resolve_or_create_department(db: Session, department_value: str | None) -> Department:
    clean = (department_value or "").strip()
    if clean:
        dept = db.scalar(
            select(Department).where(
                (func.upper(Department.code) == clean.upper())
                | (func.lower(Department.name) == clean.lower())
            )
        )
        if dept is not None:
            return dept

        base_code = "".join(ch for ch in clean.upper() if ch.isalnum())[:24] or "DEPT"
        candidate = base_code
        idx = 2
        while db.scalar(select(Department.id).where(func.upper(Department.code) == candidate)) is not None:
            candidate = f"{base_code[:20]}_{idx}"
            idx += 1

        dept = Department(
            code=candidate,
            name=clean[:120],
            description=f"Auto-registered department: {clean[:120]}",
        )
        db.add(dept)
        db.flush()
        return dept

    dept = db.scalar(select(Department).order_by(Department.id.asc()))
    if dept is None:
        dept = Department(code="GEN", name="General", description="Default intake department")
        db.add(dept)
        db.flush()
    return dept


def _resolve_or_create_intake_interview(
    db: Session,
    *,
    actor_user: User | None,
    interview_code: str | None,
    empid: str | None,
    name: str | None,
    bu: str | None,
    department: str | None,
    designation: str | None,
    manager: str | None,
    ctc: str | None,
    date_of_join: date | None,
    lastworking_date: date | None,
    resignation_date: date | None,
    employee_email: str | None,
    notes: str | None,
    language: str,
    translate_to_english: bool,
) -> ExitInterview:
    if resignation_date and date_of_join and resignation_date < date_of_join:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="resignation_date cannot be earlier than dateOfJoin.",
        )
    if lastworking_date and date_of_join and lastworking_date < date_of_join:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="lastworking_date cannot be earlier than dateOfJoin.",
        )
    if resignation_date and lastworking_date and lastworking_date < resignation_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="lastworking_date cannot be earlier than resignation_date.",
        )

    if interview_code and interview_code.strip():
        iv = resolve_interview_or_404(db, interview_code.strip())
        iv.preferred_language = language
        iv.translate_to_english = translate_to_english
        if notes and notes.strip():
            iv.notes = notes.strip()
        return iv

    owner = _default_owner(db, actor_user)
    dept = _resolve_or_create_department(db, department)

    emp: Employee | None = None
    if empid and empid.strip():
        emp = db.scalar(
            select(Employee).where(
                func.upper(Employee.employee_code) == empid.strip().upper(),
                Employee.deleted_at.is_(None),
            )
        )
    if emp is None and employee_email and employee_email.strip():
        emp = db.scalar(
            select(Employee).where(
                func.lower(Employee.email) == employee_email.strip().lower(),
                Employee.deleted_at.is_(None),
            )
        )

    if emp is None:
        suffix = secrets.token_hex(3).upper()
        emp_code_final = (empid or f"EXT-{suffix}").strip().upper()
        emp_email_final = (
            employee_email.strip().lower()
            if employee_email and employee_email.strip()
            else f"{emp_code_final.lower()}@intake.company.com"
        )
        emp_name_final = (name or f"External Intake {emp_code_final}").strip()
        emp = Employee(
            employee_code=emp_code_final,
            full_name=emp_name_final,
            email=emp_email_final,
            business_unit=bu.strip() if bu and bu.strip() else None,
            department_id=dept.id,
            designation=(designation or "Exit Interviewee").strip(),
            reporting_manager=manager.strip() if manager and manager.strip() else None,
            ctc=ctc.strip() if ctc and ctc.strip() else None,
            date_of_joining=date_of_join or date.today(),
            resignation_date=resignation_date or date.today(),
            last_working_day=lastworking_date,
            interview_status="Queued",
        )
        db.add(emp)
        db.flush()
    else:
        if name and name.strip():
            emp.full_name = name.strip()
        if bu and bu.strip():
            emp.business_unit = bu.strip()
        if department and department.strip():
            emp.department_id = dept.id
        if designation and designation.strip():
            emp.designation = designation.strip()
        if manager and manager.strip():
            emp.reporting_manager = manager.strip()
        if ctc and ctc.strip():
            emp.ctc = ctc.strip()
        if date_of_join is not None:
            emp.date_of_joining = date_of_join
        if resignation_date is not None:
            emp.resignation_date = resignation_date
        if lastworking_date is not None:
            emp.last_working_day = lastworking_date
        emp.interview_status = "Queued"
        db.flush()

    now = utcnow()
    next_code = next_interview_code(db, now.year)
    intake_token = secrets.token_urlsafe(24)
    iv = ExitInterview(
        interview_code=next_code,
        intake_token=intake_token,
        employee_id=emp.id,
        interviewer_id=owner.id,
        notes=notes.strip() if notes else "Audio intake submission.",
        status="Queued",
        preferred_language=language,
        translate_to_english=translate_to_english,
    )
    db.add(iv)
    db.flush()
    return resolve_interview_or_404(db, str(iv.id))


def _resolve_intake_interview(db: Session, token_or_ref: str) -> ExitInterview:
    clean = token_or_ref.strip()
    by_tok = db.scalar(
        select(ExitInterview)
        .options(
            joinedload(ExitInterview.employee).joinedload(Employee.department),
            joinedload(ExitInterview.interviewer),
            joinedload(ExitInterview.recordings),
        )
        .where(ExitInterview.intake_token == clean, ExitInterview.deleted_at.is_(None))
    )
    if by_tok is not None:
        return by_tok
    return resolve_interview_or_404(db, clean)


def _compute_queue_position(db: Session, interview: ExitInterview) -> int:
    pos = serial_audio_queue.get_position(interview.id)
    if pos > 0:
        return pos
    if interview.status == "Processing":
        return 0
    if interview.status in {"Pending", "Queued"}:
        ahead = (
            db.scalar(
                select(func.count(ExitInterview.id)).where(
                    ExitInterview.deleted_at.is_(None),
                    ExitInterview.status.in_(["Pending", "Queued", "Processing"]),
                    ExitInterview.id < interview.id,
                )
            )
            or 0
        )
        return int(ahead) + 1
    return 0


def _build_intake_response(
    db: Session,
    interview: ExitInterview,
    recording_id: int,
    *,
    task_id: str | None = None,
    warnings: list[str] | None = None,
) -> IntakeAudioResponse:
    token = interview.intake_token or interview.interview_code
    job = db.scalar(
        select(TranscriptionJob)
        .where(TranscriptionJob.interview_id == interview.id)
        .order_by(TranscriptionJob.id.desc())
    )
    ai_sum = db.scalar(select(AISummary).where(AISummary.interview_id == interview.id))

    is_waiting = interview.status in {"Pending", "Queued", "Processing"}
    queue_pos = _compute_queue_position(db, interview) if is_waiting else 0
    err_warnings = list(warnings or [])
    if interview.status == "Failed" and job and job.error_message and job.error_message not in err_warnings:
        err_warnings.append(job.error_message)

    summary_data = (
        ExitInterviewSummaryData.model_validate(ai_sum.structured_json)
        if not is_waiting and ai_sum and ai_sum.structured_json
        else None
    )
    formatted_summary = format_summary_markdown(summary_data) if summary_data else ""

    if interview.status == "Processing":
        msg = "Audio is currently processing on the local GPU worker. Please wait and poll again."
    elif interview.status in {"Pending", "Queued"}:
        msg = f"Audio is in the sequential processing queue (position {queue_pos}). Please wait and poll again."
    elif interview.status == "Failed":
        msg = "Audio processing failed. See warnings for details."
    else:
        msg = "Audio processing complete. Structured summary ready."

    emp = interview.employee
    emp_info = (
        IntakeEmployeeInfo(
            empid=emp.employee_code,
            name=emp.full_name,
            bu=emp.business_unit,
            department=emp.department.name if emp.department else "General",
            designation=emp.designation,
            manager=emp.reporting_manager,
            ctc=emp.ctc,
            dateOfJoin=emp.date_of_joining,
            lastworking_date=emp.last_working_day,
            resignation_date=emp.resignation_date,
        )
        if emp
        else None
    )

    return IntakeAudioResponse(
        token=token,
        interview_id=interview.id,
        interview_code=interview.interview_code,
        recording_id=recording_id,
        status=interview.status,
        waiting=is_waiting,
        queue_position=queue_pos if is_waiting else None,
        retry_after_seconds=5 if is_waiting else None,
        message=msg,
        task_id=task_id,
        employee=emp_info,
        detected_language=job.detected_language if job else None,
        stt_provider=job.stt_provider if job else None,
        model_name=job.model_name if job else None,
        summary=summary_data,
        formatted_summary=formatted_summary,
        summary_model=ai_sum.model_name if ai_sum else None,
        summary_status=ai_sum.status if ai_sum else None,
        warnings=err_warnings,
        status_url=f"/api/intake/result/{token}",
        report_url=f"/api/interviews/{interview.interview_code}/report",
        pdf_url=f"/api/intake/audio/{token}/pdf",
    )


async def _handle_audio_upload(
    *,
    request: Request,
    response: Response,
    db: Session,
    actor_user: User | None,
    actor_label: str,
    audio_file: UploadFile,
    interview_code: str | None,
    empid: str | None,
    name: str | None,
    bu: str | None,
    department: str | None,
    designation: str | None,
    manager: str | None,
    ctc: str | None,
    date_of_join: str | None,
    lastworking_date: str | None,
    resignation_date: str | None,
    employee_code: str | None,
    employee_name: str | None,
    employee_email: str | None,
    department_code: str | None,
    notes: str | None,
    language: str,
    translate_to_english: bool,
    async_mode: bool,
    audio_processor: FFmpegAudioProcessor,
    stt_service: STTService | None,
    translator: IndicTrans2Service | None,
    summarizer: OllamaSummarizer | None,
) -> IntakeAudioResponse:
    lang_norm = (language or "auto").strip().lower()
    if lang_norm not in PRIORITY_LANGUAGES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unsupported language '{language}'. Supported: {', '.join(PRIORITY_LANGUAGES.keys())}",
        )

    orig_name = Path(audio_file.filename or "upload.wav").name
    ext = Path(orig_name).suffix.lower() or ".wav"
    if ext not in ALLOWED_AUDIO_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported audio format '{ext}'. Allowed: {', '.join(sorted(ALLOWED_AUDIO_EXTENSIONS))}",
        )

    settings = get_settings()
    max_bytes = settings.MAX_AUDIO_UPLOAD_MB * 1024 * 1024

    parsed_doj = _parse_optional_date(date_of_join, "dateOfJoin")
    parsed_lwd = _parse_optional_date(lastworking_date, "lastworking_date")
    parsed_res = _parse_optional_date(resignation_date, "resignation_date")

    interview = _resolve_or_create_intake_interview(
        db,
        actor_user=actor_user,
        interview_code=interview_code,
        empid=(empid if empid is not None else employee_code),
        name=(name if name is not None else employee_name),
        bu=bu,
        department=(department if department is not None else department_code),
        designation=designation,
        manager=manager,
        ctc=ctc,
        date_of_join=parsed_doj,
        lastworking_date=parsed_lwd,
        resignation_date=parsed_res,
        employee_email=employee_email,
        notes=notes,
        language=lang_norm,
        translate_to_english=translate_to_english,
    )

    rec_dir = (settings.STORAGE_ROOT / "recordings" / interview.interview_code).resolve()
    rec_dir.mkdir(parents=True, exist_ok=True)
    dest_path = rec_dir / f"upload_{secrets.token_hex(6)}{ext}"

    total_written = 0
    try:
        with dest_path.open("wb") as out:
            while True:
                chunk = await audio_file.read(65536)
                if not chunk:
                    break
                total_written += len(chunk)
                if total_written > max_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=f"Audio file exceeds {settings.MAX_AUDIO_UPLOAD_MB} MB limit.",
                    )
                out.write(chunk)

        if total_written == 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded audio file is empty.")

        meta = audio_processor.probe_audio(dest_path)
    except HTTPException:
        dest_path.unlink(missing_ok=True)
        db.rollback()
        raise
    except AudioProcessingError as exc:
        dest_path.unlink(missing_ok=True)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid or corrupted audio file: {exc}",
        ) from exc

    now = utcnow()
    rec = MeetingRecording(
        interview_id=interview.id,
        source_filename=orig_name,
        file_path=str(dest_path),
        format=ext.lstrip("."),
        duration_seconds=meta.duration_seconds,
        file_size_bytes=total_written,
        sample_rate=meta.sample_rate,
        checksum_sha256=compute_file_sha256(dest_path),
        status="Ready",
        uploaded_at=now,
        retention_until=now + timedelta(days=settings.RECORDING_RETENTION_DAYS),
    )
    db.add(rec)
    db.flush()

    if not interview.intake_token:
        interview.intake_token = secrets.token_urlsafe(24)
    interview.status = "Queued"
    interview.employee.interview_status = "Queued"

    write_audit_log(
        db,
        action="intake.audio_uploaded",
        resource_type="exit_interview",
        resource_id=interview.id,
        actor=actor_user,
        actor_email=actor_label,
        details={
            "interview_code": interview.interview_code,
            "recording_id": rec.id,
            "size_bytes": total_written,
            "duration_seconds": meta.duration_seconds,
        },
        ip_address=get_client_ip(request),
    )
    db.commit()
    db.expire(interview, ["recordings"])

    # Enqueue strictly onto a single-file sequential GPU pipeline.
    has_custom_overrides = any(x is not None for x in (stt_service, translator, summarizer))
    delay_fn = process_interview_recording_task.delay
    delay_is_monkeypatched = not getattr(delay_fn, "__module__", "").startswith("celery.")

    if delay_is_monkeypatched:
        async_res = delay_fn(interview.id)
        task_id = getattr(async_res, "id", None)
    elif not has_custom_overrides and (
        settings.CELERY_TASK_ALWAYS_EAGER or is_redis_broker_reachable(settings.CELERY_BROKER_URL)
    ):
        async_res = delay_fn(interview.id)
        task_id = getattr(async_res, "id", None)
    else:
        task_id, _pos = serial_audio_queue.enqueue(
            interview.id,
            audio_processor=audio_processor,
            stt_service=stt_service,
            translator=translator,
            summarizer=summarizer,
        )

    response.status_code = status.HTTP_202_ACCEPTED
    response.headers["Retry-After"] = "5"
    db.refresh(interview)
    return _build_intake_response(db, interview, rec.id, task_id=task_id)


@router.post("/intake/audio", response_model=IntakeAudioResponse)
async def upload_audio_and_analyze(
    request: Request,
    response: Response,
    audio_file: UploadFile = File(...),
    empid: str | None = Form(default=None),
    name: str | None = Form(default=None),
    bu: str | None = Form(default=None),
    department: str | None = Form(default=None),
    designation: str | None = Form(default=None),
    manager: str | None = Form(default=None),
    ctc: str | None = Form(default=None),
    dateOfJoin: str | None = Form(default=None),
    lastworking_date: str | None = Form(default=None),
    resignation_date: str | None = Form(default=None),
    interview_code: str | None = Form(default=None),
    employee_code: str | None = Form(default=None),
    employee_name: str | None = Form(default=None),
    employee_email: str | None = Form(default=None),
    department_code: str | None = Form(default=None),
    notes: str | None = Form(default=None),
    language: str = Form(default="auto"),
    translate_to_english: bool = Form(default=True),
    async_mode: bool = Form(default=False),
    actor: tuple[User | None, str] = Depends(resolve_intake_actor),
    db: Session = Depends(get_db),
    audio_processor: FFmpegAudioProcessor = Depends(get_intake_audio_processor),
    stt_service: STTService | None = Depends(get_intake_stt_service),
    translator: IndicTrans2Service | None = Depends(get_intake_translator),
    summarizer: OllamaSummarizer | None = Depends(get_intake_summarizer),
) -> IntakeAudioResponse:
    """Upload an exit interview audio file along with employee details and receive a tracking token."""
    actor_user, actor_label = actor
    return await _handle_audio_upload(
        request=request,
        response=response,
        db=db,
        actor_user=actor_user,
        actor_label=actor_label,
        audio_file=audio_file,
        interview_code=interview_code,
        empid=empid,
        name=name,
        bu=bu,
        department=department,
        designation=designation,
        manager=manager,
        ctc=ctc,
        date_of_join=dateOfJoin,
        lastworking_date=lastworking_date,
        resignation_date=resignation_date,
        employee_code=employee_code,
        employee_name=employee_name,
        employee_email=employee_email,
        department_code=department_code,
        notes=notes,
        language=language,
        translate_to_english=translate_to_english,
        async_mode=async_mode,
        audio_processor=audio_processor,
        stt_service=stt_service,
        translator=translator,
        summarizer=summarizer,
    )


@router.post("/interviews/{interview_ref}/audio", response_model=IntakeAudioResponse)
async def upload_audio_to_interview(
    interview_ref: str,
    request: Request,
    response: Response,
    audio_file: UploadFile = File(...),
    language: str = Form(default="auto"),
    translate_to_english: bool = Form(default=True),
    async_mode: bool = Form(default=False),
    actor: tuple[User | None, str] = Depends(resolve_intake_actor),
    db: Session = Depends(get_db),
    audio_processor: FFmpegAudioProcessor = Depends(get_intake_audio_processor),
    stt_service: STTService | None = Depends(get_intake_stt_service),
    translator: IndicTrans2Service | None = Depends(get_intake_translator),
    summarizer: OllamaSummarizer | None = Depends(get_intake_summarizer),
) -> IntakeAudioResponse:
    """Upload an audio file directly to an existing interview and queue summary extraction."""
    actor_user, actor_label = actor
    return await _handle_audio_upload(
        request=request,
        response=response,
        db=db,
        actor_user=actor_user,
        actor_label=actor_label,
        audio_file=audio_file,
        interview_code=interview_ref,
        empid=None,
        name=None,
        bu=None,
        department=None,
        designation=None,
        manager=None,
        ctc=None,
        date_of_join=None,
        lastworking_date=None,
        resignation_date=None,
        employee_code=None,
        employee_name=None,
        employee_email=None,
        department_code=None,
        notes=None,
        language=language,
        translate_to_english=translate_to_english,
        async_mode=async_mode,
        audio_processor=audio_processor,
        stt_service=stt_service,
        translator=translator,
        summarizer=summarizer,
    )


@router.get("/intake/result/{token_or_ref}", response_model=IntakeAudioResponse)
@router.get("/intake/audio/{token_or_ref}", response_model=IntakeAudioResponse)
def get_intake_audio_result(
    token_or_ref: str,
    response: Response,
    _actor: tuple[User | None, str] = Depends(resolve_intake_actor),
    db: Session = Depends(get_db),
) -> IntakeAudioResponse:
    """Poll processing status by token (returns 202 Waiting while queued/processing, 200 Summary when done)."""
    interview = _resolve_intake_interview(db, token_or_ref)
    rec = next((r for r in reversed(interview.recordings) if r.deleted_at is None), None)
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No recording found for this submission.")
    out = _build_intake_response(db, interview, rec.id)
    if out.waiting:
        response.status_code = status.HTTP_202_ACCEPTED
        response.headers["Retry-After"] = "5"
    return out


@router.get("/intake/audio/{token_or_ref}/pdf")
def download_intake_pdf(
    token_or_ref: str,
    request: Request,
    actor: tuple[User | None, str] = Depends(resolve_intake_actor),
    db: Session = Depends(get_db),
) -> Response:
    """Download the PDF report using the intake token or interview code."""
    actor_user, actor_label = actor
    interview = _resolve_intake_interview(db, token_or_ref)
    full_report = _assemble_full_report(db, interview)
    platform_cfg = _load_platform_settings()
    pdf_bytes = generate_exit_interview_pdf(full_report, company_name=platform_cfg.company_name)

    write_audit_log(
        db,
        action="intake.download_pdf",
        resource_type="exit_interview",
        resource_id=interview.id,
        actor=actor_user,
        actor_email=actor_label,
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
