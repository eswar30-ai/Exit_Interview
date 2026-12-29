"""Schemas for two-step token audio-upload intake and summary retrieval API."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field

from app.schemas.report import ExitInterviewSummaryData


class IntakeEmployeeInfo(BaseModel):
    empid: str
    name: str
    bu: str | None = None
    department: str
    designation: str
    manager: str | None = None
    ctc: str | None = None
    dateOfJoin: date
    lastworking_date: date | None = None
    resignation_date: date | None = None


class IntakeAudioResponse(BaseModel):
    token: str
    interview_id: int
    interview_code: str
    recording_id: int
    status: str
    waiting: bool = False
    queue_position: int | None = None
    retry_after_seconds: int | None = None
    message: str | None = None
    task_id: str | None = None
    employee: IntakeEmployeeInfo | None = None
    detected_language: str | None = None
    stt_provider: str | None = None
    model_name: str | None = None
    summary: ExitInterviewSummaryData | None = None
    formatted_summary: str = ""
    summary_model: str | None = None
    summary_status: str | None = None
    warnings: list[str] = Field(default_factory=list)
    status_url: str
    report_url: str
    pdf_url: str
