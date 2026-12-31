"""Authentication and user profile schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.database.base import OptionalUTCDatetime, UTCDatetime


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6, max_length=128)


class RoleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None = None
    permissions: dict[str, Any] = Field(default_factory=dict)


class UserMeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    full_name: str
    is_active: bool
    last_login_at: OptionalUTCDatetime = None
    role: RoleOut


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: UTCDatetime
    user: UserMeResponse


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=6, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)
