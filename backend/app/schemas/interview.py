"""Pydantic schemas for uploaded exit interview submissions and supported languages."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.database.base import OptionalUTCDatetime, UTCDatetime

PRIORITY_LANGUAGES = {
    "auto": "Auto-detect",
    "te": "Telugu",
    "hi": "Hindi",
    "en": "English",
    "ta": "Tamil",
    "kn": "Kannada",
    "ml": "Malayalam",
    "mr": "Marathi",
    "bn": "Bengali",
    "gu": "Gujarati",
    "pa": "Punjabi",
    "or": "Odia",
    "as": "Assamese",
    "ur": "Urdu",
}


class InterviewUpdate(BaseModel):
    notes: str | None = Field(default=None, max_length=2000)
    preferred_language: str | None = Field(default=None, max_length=32)
    translate_to_english: bool | None = None

    @model_validator(mode="after")
    def _validate_lang(self) -> "InterviewUpdate":
        if self.preferred_language and self.preferred_language not in PRIORITY_LANGUAGES:
            raise ValueError(f"Unsupported language code: {self.preferred_language}")
        return self


class RecordingSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source_filename: str | None = None
    format: str
    duration_seconds: float | None = None
    file_size_bytes: int | None = None
    sample_rate: int | None = None
    status: str
    uploaded_at: OptionalUTCDatetime = None


class InterviewPersonRef(BaseModel):
    id: int
    name: str
    email: str
    code: str | None = None
    department: str | None = None
    business_unit: str | None = None
    designation: str | None = None
    reporting_manager: str | None = None
    resignation_date: date | None = None
    last_working_day: date | None = None


class InterviewOut(BaseModel):
    id: int
    interview_code: str
    employee: InterviewPersonRef
    interviewer: InterviewPersonRef
    notes: str | None = None
    status: str
    preferred_language: str | None = None
    detected_language: str | None = None
    translate_to_english: bool
    has_audio: bool = False
    has_report: bool = False
    approval_status: str | None = None
    processed_at: OptionalUTCDatetime = None
    recordings: list[RecordingSummaryOut] = Field(default_factory=list)
    created_at: UTCDatetime
    updated_at: UTCDatetime


class InterviewListResponse(BaseModel):
    items: list[InterviewOut]
    total: int
    page: int
    page_size: int


class QueueItemOut(BaseModel):
    interview_id: int
    interview_code: str
    employee_code: str
    employee_name: str
    department: str
    designation: str
    status: str
    queue_position: int
    preferred_language: str | None = None
    detected_language: str | None = None
    has_audio: bool = True
    submitted_at: UTCDatetime


class QueueListResponse(BaseModel):
    items: list[QueueItemOut]
    active_count: int
    waiting_count: int
    failed_count: int
