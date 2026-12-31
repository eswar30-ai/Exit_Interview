"""Admin user management, non-secret platform settings, and audit log endpoints."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_client_ip, require_roles, write_audit_log
from app.core.config import get_settings
from app.core.security import hash_password
from app.database.session import get_db
from app.models.audit import AuditLog
from app.models.user import Role, User
from app.schemas.admin import (
    AuditLogListResponse,
    AuditLogOut,
    PlatformSettingsOut,
    PlatformSettingsUpdate,
    UserCreate,
    UserOut,
    UserUpdate,
)

router = APIRouter(tags=["Administration"])


def _runtime_settings_path() -> Path:
    settings = get_settings()
    settings.STORAGE_ROOT.mkdir(parents=True, exist_ok=True)
    return settings.STORAGE_ROOT / "runtime_settings.json"


def _load_platform_settings() -> PlatformSettingsOut:
    env_settings = get_settings()
    overrides: dict = {}
    path = _runtime_settings_path()
    if path.is_file():
        try:
            overrides = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            overrides = {}

    return PlatformSettingsOut(
        company_name=str(overrides.get("company_name") or "Enterprise HR"),
        app_env=env_settings.APP_ENV,
        app_timezone=env_settings.APP_TIMEZONE,
        stt_provider=str(overrides.get("stt_provider") or env_settings.STT_PROVIDER),
        stt_model_name=env_settings.STT_MODEL_NAME,
        translation_enabled=bool(
            overrides.get("translation_enabled", env_settings.TRANSLATION_ENABLED)
        ),
        indictrans2_model=env_settings.INDICTRANS2_MODEL,
        ollama_model=env_settings.OLLAMA_MODEL,
        gpu_serial_queue=env_settings.GPU_SERIAL_QUEUE,
        recording_retention_days=int(
            overrides.get("recording_retention_days", env_settings.RECORDING_RETENTION_DAYS)
        ),
        max_audio_upload_mb=env_settings.MAX_AUDIO_UPLOAD_MB,
        groq_primary_configured=bool((env_settings.GROQ_API_KEY_1 or "").strip()),
        groq_fallback_configured=bool((env_settings.GROQ_API_KEY_2 or "").strip()),
        groq_model_1=env_settings.GROQ_MODEL_1,
        groq_model_2=env_settings.GROQ_MODEL_2,
    )


@router.get("/users", response_model=list[UserOut])
def list_users(
    _: User = Depends(require_roles("admin", "hr")),
    db: Session = Depends(get_db),
) -> list[UserOut]:
    """List active platform users (for User Management and interviewer assignment)."""
    users = (
        db.scalars(
            select(User)
            .options(joinedload(User.role))
            .where(User.deleted_at.is_(None))
            .order_by(User.full_name.asc())
        )
        .all()
    )
    return [UserOut.model_validate(u) for u in users]


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: UserCreate,
    request: Request,
    current_user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> UserOut:
    """Create a new HR, interviewer, or admin user."""
    email_norm = str(payload.email).strip().lower()
    existing = db.scalar(
        select(User).where(func.lower(User.email) == email_norm, User.deleted_at.is_(None))
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"User with email '{email_norm}' already exists.",
        )

    role = db.scalar(select(Role).where(Role.name == payload.role_name))
    if role is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not found.")

    if role.name == "admin":
        existing_admin = db.scalar(
            select(func.count(User.id))
            .join(Role, User.role_id == Role.id)
            .where(Role.name == "admin", User.deleted_at.is_(None), User.is_active.is_(True))
        )
        if existing_admin:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only one System Administrator account is permitted. Create HR Manager accounts instead.",
            )

    user = User(
        email=email_norm,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        role_id=role.id,
        is_active=payload.is_active,
    )
    db.add(user)
    db.flush()
    write_audit_log(
        db,
        action="user.create",
        resource_type="user",
        resource_id=user.id,
        actor=current_user,
        details={"email": user.email, "role": role.name},
        ip_address=get_client_ip(request),
    )
    db.commit()
    loaded = db.scalar(select(User).options(joinedload(User.role)).where(User.id == user.id))
    return UserOut.model_validate(loaded)


@router.put("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    payload: UserUpdate,
    request: Request,
    current_user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> UserOut:
    """Update a platform user's name, role, active state, or password."""
    user = db.scalar(
        select(User)
        .options(joinedload(User.role))
        .where(User.id == user_id, User.deleted_at.is_(None))
    )
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    updates = payload.model_dump(exclude_unset=True)
    if user.id == current_user.id and updates.get("is_active") is False:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot deactivate your own account.",
        )

    if "full_name" in updates and updates["full_name"] is not None:
        user.full_name = updates["full_name"].strip()
    if "password" in updates and updates["password"] is not None:
        user.password_hash = hash_password(updates["password"])
    if "is_active" in updates and updates["is_active"] is not None:
        user.is_active = updates["is_active"]
    if "role_name" in updates and updates["role_name"] is not None:
        role = db.scalar(select(Role).where(Role.name == updates["role_name"]))
        if role is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not found.")
        if user.role.name == "admin" and role.name != "admin":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The sole System Administrator account cannot be demoted.",
            )
        if role.name == "admin" and user.role.name != "admin":
            existing_admin = db.scalar(
                select(func.count(User.id))
                .join(Role, User.role_id == Role.id)
                .where(Role.name == "admin", User.deleted_at.is_(None), User.is_active.is_(True))
            )
            if existing_admin:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Only one System Administrator account is permitted.",
                )
        user.role_id = role.id

    safe_fields = [k for k in updates.keys() if k != "password"]
    if "password" in updates:
        safe_fields.append("password_reset")
    write_audit_log(
        db,
        action="user.update",
        resource_type="user",
        resource_id=user.id,
        actor=current_user,
        details={"updated_fields": sorted(safe_fields)},
        ip_address=get_client_ip(request),
    )
    db.commit()
    loaded = db.scalar(select(User).options(joinedload(User.role)).where(User.id == user.id))
    return UserOut.model_validate(loaded)


@router.get("/audit-logs", response_model=AuditLogListResponse)
def list_audit_logs(
    action: str | None = Query(default=None, max_length=80),
    resource_type: str | None = Query(default=None, max_length=80),
    search: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    _: User = Depends(require_roles("admin", "hr")),
    db: Session = Depends(get_db),
) -> AuditLogListResponse:
    """Query security and operational audit logs."""
    filters = []
    if action:
        filters.append(AuditLog.action == action)
    if resource_type:
        filters.append(AuditLog.resource_type == resource_type)
    if search and search.strip():
        term = f"%{search.strip().lower()}%"
        filters.append(
            or_(
                func.lower(func.coalesce(AuditLog.actor_email, "")).like(term),
                func.lower(AuditLog.action).like(term),
                func.lower(AuditLog.resource_type).like(term),
            )
        )

    total = db.scalar(select(func.count(AuditLog.id)).where(*filters)) or 0
    rows = (
        db.scalars(
            select(AuditLog)
            .where(*filters)
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .all()
    )

    return AuditLogListResponse(
        items=[AuditLogOut.model_validate(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/settings", response_model=PlatformSettingsOut)
def get_platform_settings(
    _: User = Depends(require_roles("admin")),
) -> PlatformSettingsOut:
    """Return non-secret AI, recording, and retention diagnostics (admin only)."""
    return _load_platform_settings()


@router.put("/settings", response_model=PlatformSettingsOut)
def update_platform_settings(
    payload: PlatformSettingsUpdate,
    request: Request,
    current_user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> PlatformSettingsOut:
    """Persist non-secret platform runtime preferences and log the change."""
    path = _runtime_settings_path()
    current: dict = {}
    if path.is_file():
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            current = {}

    updates = payload.model_dump(exclude_unset=True)
    current.update(updates)
    path.write_text(json.dumps(current, indent=2), encoding="utf-8")

    write_audit_log(
        db,
        action="settings.update",
        resource_type="settings",
        resource_id="runtime",
        actor=current_user,
        details=updates,
        ip_address=get_client_ip(request),
    )
    db.commit()
    return _load_platform_settings()
