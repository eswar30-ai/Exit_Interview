"""Exit interview submission and uploaded audio recording models."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, SoftDeleteMixin, TimestampMixin


class ExitInterview(TimestampMixin, SoftDeleteMixin, Base):
    """Exit interview record created from an uploaded audio submission."""

    __tablename__ = "exit_interviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    interview_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    intake_token: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True, index=True)
    employee_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    interviewer_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="Pending", nullable=False, index=True)
    preferred_language: Mapped[str | None] = mapped_column(String(32), nullable=True)
    translate_to_english: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    employee = relationship("Employee", back_populates="exit_interviews")
    interviewer = relationship("User")
    recordings: Mapped[list[MeetingRecording]] = relationship(
        "MeetingRecording", back_populates="interview"
    )


class MeetingRecording(TimestampMixin, SoftDeleteMixin, Base):
    """Uploaded audio file metadata and retention tracking."""

    __tablename__ = "meeting_recordings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    interview_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exit_interviews.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    format: Mapped[str] = mapped_column(String(16), default="wav", nullable=False)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    file_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sample_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="Ready", nullable=False, index=True)
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retention_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    interview: Mapped[ExitInterview] = relationship("ExitInterview", back_populates="recordings")
