"""Pydantic schemas for Qwen3 structured summarization, HR review, and full interview reports."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.database.base import OptionalUTCDatetime, UTCDatetime
from app.schemas.transcript import TranscriptSegmentOut


class ImportantQuote(BaseModel):
    speaker: str = Field(default="EMPLOYEE", max_length=32)
    timestamp: str = Field(default="00:00:00", max_length=32)
    quote: str = Field(min_length=1, max_length=1000)


class ExitInterviewSummaryData(BaseModel):
    """Strict schema validated on every AI summary before database storage."""

    model_config = ConfigDict(extra="forbid")

    executive_summary: str = Field(default="Not Discussed")
    resignation_reasons: list[str] = Field(default_factory=list)
    salary_feedback: str = Field(default="Not Discussed")
    career_growth_feedback: str = Field(default="Not Discussed")
    work_environment: str = Field(default="Not Discussed")
    management_feedback: str = Field(default="Not Discussed")
    team_feedback: str = Field(default="Not Discussed")
    work_life_balance: str = Field(default="Not Discussed")
    training_development_feedback: str = Field(default="Not Discussed")
    employee_suggestions: list[str] = Field(default_factory=list)
    positive_feedback: list[str] = Field(default_factory=list)
    negative_feedback: list[str] = Field(default_factory=list)
    areas_requiring_hr_attention: list[str] = Field(default_factory=list)
    key_discussion_points: list[str] = Field(default_factory=list)
    hr_action_items: list[str] = Field(default_factory=list)
    important_quotes: list[ImportantQuote] = Field(default_factory=list)
    conflicting_or_unclear_statements: list[str] = Field(default_factory=list)
    not_discussed: list[str] = Field(default_factory=list)

    @field_validator(
        "executive_summary",
        "salary_feedback",
        "career_growth_feedback",
        "work_environment",
        "management_feedback",
        "team_feedback",
        "work_life_balance",
        "training_development_feedback",
        mode="before",
    )
    @classmethod
    def _coerce_non_empty_text(cls, value: Any) -> str:
        if value is None:
            return "Not Discussed"
        text = str(value).strip()
        return text or "Not Discussed"


class SummaryResponse(BaseModel):
    interview_id: int
    interview_code: str
    model_name: str
    status: str
    attempt_count: int
    generated_at: OptionalUTCDatetime = None
    ai_summary: ExitInterviewSummaryData
    effective_summary: ExitInterviewSummaryData
    formatted_summary: str = ""
    hr_observations: str | None = None
    hr_corrections: str | None = None
    approval_status: str = "Draft"
    approved_at: OptionalUTCDatetime = None


class SummaryReviewUpdate(BaseModel):
    edited_summary: ExitInterviewSummaryData | None = None
    hr_observations: str | None = Field(default=None, max_length=5000)
    hr_corrections: str | None = Field(default=None, max_length=5000)


class ReportApproveRequest(BaseModel):
    hr_observations: str | None = Field(default=None, max_length=5000)
    hr_corrections: str | None = Field(default=None, max_length=5000)


class ReportEmployeeInfo(BaseModel):
    employee_code: str
    full_name: str
    email: str
    phone: str | None = None
    business_unit: str | None = None
    department: str
    designation: str
    reporting_manager: str | None = None
    ctc: str | None = None
    date_of_joining: date
    resignation_date: date | None = None
    last_working_day: date | None = None
    resignation_reason: str | None = None


class ReportInterviewInfo(BaseModel):
    interview_id: int
    interview_code: str
    reviewer_owner: str
    submitted_at: UTCDatetime
    processed_at: OptionalUTCDatetime = None
    preferred_language: str | None = None
    detected_language: str | None = None
    status: str


class FullInterviewReportResponse(BaseModel):
    employee: ReportEmployeeInfo
    interview: ReportInterviewInfo
    recordings: list[dict[str, Any]]
    segments: list[TranscriptSegmentOut]
    ai_summary: ExitInterviewSummaryData | None = None
    effective_summary: ExitInterviewSummaryData | None = None
    summary_status: str | None = None
    summary_model: str | None = None
    hr_observations: str | None = None
    hr_corrections: str | None = None
    approval_status: str = "Draft"
    approved_at: OptionalUTCDatetime = None
    reviewer_name: str | None = None
