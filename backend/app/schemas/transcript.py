"""Pydantic schemas for multilingual transcription, speaker editing, and translation."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.database.base import UTCDatetime

SPEAKER_LABEL_PATTERN = r"^(HR|EMPLOYEE|UNKNOWN|SPEAKER_\d{2})$"


class STTCapabilityOut(BaseModel):
    provider: str
    model_name: str
    operational: bool
    license: str
    requires_hf_token: bool
    supported_languages: list[str]
    notes: str


class TranscriptSegmentOut(BaseModel):
    id: int
    interview_id: int
    segment_index: int
    speaker_label: str
    start_time_sec: float
    end_time_sec: float
    original_language: str
    original_text: str
    edited_text: str | None = None
    display_text: str
    translated_text: str | None = None
    confidence: float | None = None
    is_edited: bool
    updated_at: UTCDatetime


class TranscriptSegmentUpdate(BaseModel):
    edited_text: str | None = Field(default=None, min_length=1, max_length=10000)
    speaker_label: str | None = Field(default=None, pattern=SPEAKER_LABEL_PATTERN)


class SpeakerAssignRequest(BaseModel):
    mapping: dict[str, str] = Field(..., min_length=1)

    @field_validator("mapping")
    @classmethod
    def _validate_mapping(cls, value: dict[str, str]) -> dict[str, str]:
        import re

        pat = re.compile(SPEAKER_LABEL_PATTERN)
        cleaned: dict[str, str] = {}
        for k, v in value.items():
            src = str(k).strip().upper()
            dst = str(v).strip().upper()
            if not pat.match(src) or not pat.match(dst):
                raise ValueError(f"Invalid speaker label mapping: {src} -> {dst}")
            cleaned[src] = dst
        return cleaned


class TranscriptResponse(BaseModel):
    interview_id: int
    interview_code: str
    interview_status: str
    detected_language: str | None = None
    stt_provider: str | None = None
    model_name: str | None = None
    formatted_transcript: str
    segments: list[TranscriptSegmentOut]


class TranslateRequest(BaseModel):
    source_language: str | None = Field(default=None, max_length=32)


class TranslationItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    segment_id: int
    speaker_label: str
    start_time_sec: float
    end_time_sec: float
    source_language: str
    target_language: str
    original_text: str
    translated_text: str
    edited_translated_text: str | None = None
    model_name: str
    status: str


class TranslationResponse(BaseModel):
    interview_id: int
    interview_code: str
    items: list[TranslationItemOut]
