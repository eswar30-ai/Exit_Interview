"""Private audio recording metadata, Range streaming, and manual processing trigger APIs."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip, require_roles, write_audit_log
from app.api.interviews import resolve_interview_or_404
from app.database.session import get_db
from app.models.interview import ExitInterview
from app.models.user import User
from app.services.recording.storage_manager import (
    StorageSecurityError,
    resolve_safe_recording_path,
)
from app.workers.tasks import process_interview_recording_task

router = APIRouter(tags=["Recordings"])

MEDIA_CONTENT_TYPES = {
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".webm": "audio/webm",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
}


def _authorize_interview_access(current_user: User, interview: ExitInterview) -> None:
    role_name = current_user.role.name if current_user.role else ""
    if role_name == "interviewer" and interview.interviewer_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You may only access recordings for interviews assigned to you.",
        )


@router.get("/interviews/{interview_ref}/recording")
def get_interview_recordings(
    interview_ref: str,
    current_user: User = Depends(require_roles("admin", "hr", "interviewer")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return uploaded audio metadata and private authenticated streaming URLs."""
    interview = resolve_interview_or_404(db, interview_ref)
    _authorize_interview_access(current_user, interview)

    items = [
        {
            "id": rec.id,
            "source_filename": rec.source_filename,
            "format": rec.format,
            "duration_seconds": rec.duration_seconds,
            "file_size_bytes": rec.file_size_bytes,
            "sample_rate": rec.sample_rate,
            "status": rec.status,
            "uploaded_at": rec.uploaded_at,
            "retention_until": rec.retention_until,
            "stream_url": f"/api/interviews/{interview.interview_code}/recording/stream?recording_id={rec.id}",
        }
        for rec in interview.recordings
        if rec.deleted_at is None
    ]
    return {
        "interview_id": interview.id,
        "interview_code": interview.interview_code,
        "recordings": items,
    }


def _iter_file_range(path: Path, start: int, end: int, chunk_size: int = 65536) -> Iterator[bytes]:
    with path.open("rb") as fh:
        fh.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            data = fh.read(min(chunk_size, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


@router.get("/interviews/{interview_ref}/recording/stream")
def stream_interview_recording(
    interview_ref: str,
    request: Request,
    recording_id: int | None = None,
    current_user: User = Depends(require_roles("admin", "hr", "interviewer")),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """Private authenticated HTTP Range audio stream for HR playback."""
    interview = resolve_interview_or_404(db, interview_ref)
    _authorize_interview_access(current_user, interview)

    candidates = [r for r in interview.recordings if r.deleted_at is None]
    if recording_id is not None:
        rec = next((r for r in candidates if r.id == recording_id), None)
    else:
        rec = candidates[-1] if candidates else None

    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recording not found.")

    try:
        safe_path = resolve_safe_recording_path(rec.file_path)
    except StorageSecurityError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    if not safe_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audio file unavailable.")

    file_size = safe_path.stat().st_size
    if file_size == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audio file is empty.")

    content_type = MEDIA_CONTENT_TYPES.get(safe_path.suffix.lower(), "application/octet-stream")
    range_header = request.headers.get("range")
    if range_header and range_header.startswith("bytes="):
        spec = range_header[6:].strip()
        start_str, _, end_str = spec.partition("-")
        try:
            start = int(start_str) if start_str else 0
            end = int(end_str) if end_str else file_size - 1
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE) from exc
        if start < 0 or end >= file_size or start > end:
            raise HTTPException(status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE)
        headers = {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(end - start + 1),
        }
        return StreamingResponse(
            _iter_file_range(safe_path, start, end),
            status_code=status.HTTP_206_PARTIAL_CONTENT,
            media_type=content_type,
            headers=headers,
        )

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(file_size),
    }
    return StreamingResponse(
        _iter_file_range(safe_path, 0, file_size - 1),
        status_code=status.HTTP_200_OK,
        media_type=content_type,
        headers=headers,
    )


@router.post("/interviews/{interview_ref}/transcribe")
def trigger_transcription_pipeline(
    interview_ref: str,
    request: Request,
    current_user: User = Depends(require_roles("admin", "hr")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Enqueue or retry audio transcription + AI summary generation for uploaded audio."""
    interview = resolve_interview_or_404(db, interview_ref)
    ready_recs = [
        r for r in interview.recordings if r.deleted_at is None and r.status in {"Ready", "Preprocessed", "Failed"}
    ]
    if not ready_recs:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No uploaded audio file available to process.",
        )

    for r in ready_recs:
        r.status = "Ready"
    interview.status = "Processing"
    interview.employee.interview_status = "Processing"
    db.flush()

    async_res = process_interview_recording_task.delay(interview.id)
    task_id = getattr(async_res, "id", None)

    write_audit_log(
        db,
        action="transcription.enqueue",
        resource_type="exit_interview",
        resource_id=interview.id,
        actor=current_user,
        details={"task_id": task_id},
        ip_address=get_client_ip(request),
    )
    db.commit()
    return {"status": "Queued", "interview_code": interview.interview_code, "task_id": task_id}
