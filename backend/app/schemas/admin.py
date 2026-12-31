"""Admin user management, settings, and audit log schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.database.base import OptionalUTCDatetime, UTCDatetime
from app.schemas.auth import RoleOut


class UserCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=150)
    password: str = Field(min_length=8, max_length=128)
    role_name: str = Field(pattern=r"^(admin|hr|interviewer)$")
    is_active: bool = True


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=150)
    password: str | None = Field(default=None, min_length=8, max_length=128)
    role_name: str | None = Field(default=None, pattern=r"^(admin|hr|interviewer)$")
    is_active: bool | None = None


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    full_name: str
    is_active: bool
    last_login_at: OptionalUTCDatetime = None
    created_at: UTCDatetime
    role: RoleOut


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    actor_user_id: int | None
    actor_email: str | None
    action: str
    resource_type: str
    resource_id: str | None
    details_json: dict[str, Any]
    ip_address: str | None
    created_at: UTCDatetime


class AuditLogListResponse(BaseModel):
    items: list[AuditLogOut]
    total: int
    page: int
    page_size: int


class PlatformSettingsOut(BaseModel):
    company_name: str
    app_env: str
    app_timezone: str
    stt_provider: str
    stt_model_name: str
    translation_enabled: bool
    indictrans2_model: str
    ollama_model: str
    gpu_serial_queue: bool
    recording_retention_days: int
    max_audio_upload_mb: int
    groq_primary_configured: bool = False
    groq_fallback_configured: bool = False
    groq_model_1: str = ""
    groq_model_2: str = ""


class PlatformSettingsUpdate(BaseModel):
    company_name: str | None = Field(default=None, min_length=2, max_length=120)
    stt_provider: str | None = Field(default=None, pattern=r"^(faster_whisper|indic_conformer|sravaani)$")
    translation_enabled: bool | None = None
    recording_retention_days: int | None = Field(default=None, ge=7, le=3650)
