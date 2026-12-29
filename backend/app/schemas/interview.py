"""Pydantic schemas for uploaded exit interview submissions and supported languages."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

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
    uploaded_at: datetime | None = None


class InterviewPersonRef(BaseModel):
    id: int
    name: str
    email: str
    code: str | None = None
    department: str | None = None


class InterviewOut(BaseModel):
    id: int
    interview_code: str
    employee: InterviewPersonRef
    interviewer: InterviewPersonRef
    notes: str | None = None
    status: str
    preferred_language: str | None = None
    translate_to_english: bool
    processed_at: datetime | None = None
    recordings: list[RecordingSummaryOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class InterviewListResponse(BaseModel):
    items: list[InterviewOut]
    total: int
    page: int
    page_size: int
