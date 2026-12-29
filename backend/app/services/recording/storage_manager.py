"""Private recording path validation, checksums, and retention cleanup."""

from __future__ import annotations

import hashlib
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.base import utcnow
from app.models.interview import MeetingRecording


class StorageSecurityError(ValueError):
    """Raised when a recording path escapes the configured private storage directory."""


def recordings_root() -> Path:
    """Return resolved root directory for private interview recordings."""
    root = (get_settings().STORAGE_ROOT / "recordings").resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def resolve_safe_recording_path(raw_path: str) -> Path:
    """Resolve `raw_path` and ensure it resides strictly inside `STORAGE_ROOT/recordings`."""
    root = recordings_root()
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = (root / candidate).resolve()
    else:
        candidate = candidate.resolve()

    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise StorageSecurityError("Recording path escapes private storage directory.") from exc
    return candidate


def compute_file_sha256(file_path: Path) -> str:
    """Compute SHA-256 hex digest of a recording file in streaming chunks."""
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        while True:
            block = fh.read(65536)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def purge_expired_recordings(db: Session) -> int:
    """Soft-delete expired recording records and remove underlying media files."""
    now = utcnow()
    expired = db.scalars(
        select(MeetingRecording).where(
            MeetingRecording.deleted_at.is_(None),
            MeetingRecording.retention_until.is_not(None),
            MeetingRecording.retention_until <= now,
        )
    ).all()

    purged = 0
    for rec in expired:
        try:
            safe_path = resolve_safe_recording_path(rec.file_path)
            if safe_path.is_file():
                safe_path.unlink()
        except (StorageSecurityError, OSError):
            pass
        rec.deleted_at = now
        rec.status = "Expired"
        purged += 1

    if purged:
        db.commit()
    return purged
