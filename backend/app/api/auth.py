"""Authentication API endpoints: login, logout, and current user profile."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_client_ip, get_current_user, write_audit_log
from app.core.config import get_settings
from app.core.security import (
    SlidingWindowRateLimiter,
    create_access_token,
    hash_password,
    verify_password,
)
from app.database.base import utcnow
from app.database.session import get_db
from app.models.user import User
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    TokenResponse,
    UserMeResponse,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])

login_rate_limiter = SlidingWindowRateLimiter(
    max_requests=get_settings().RATE_LIMIT_LOGIN_PER_MINUTE,
    window_seconds=60,
)


@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Authenticate HR/admin/interviewer user and issue a signed JWT."""
    client_ip = get_client_ip(request) or "unknown"
    email_norm = payload.email.strip().lower()
    rate_key = f"{client_ip}:{email_norm}"

    if not login_rate_limiter.allow(rate_key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Please wait a minute and try again.",
        )

    user = db.scalar(
        select(User)
        .options(joinedload(User.role))
        .where(func.lower(User.email) == email_norm, User.deleted_at.is_(None))
    )
    if user is None or not user.is_active or not verify_password(payload.password, user.password_hash):
        write_audit_log(
            db,
            action="auth.login_failed",
            resource_type="user",
            actor_email=email_norm,
            details={"reason": "invalid_credentials_or_inactive"},
            ip_address=client_ip,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    user.last_login_at = utcnow()
    token, expires_at = create_access_token(
        subject=user.email,
        role=user.role.name,
        user_id=user.id,
    )
    write_audit_log(
        db,
        action="auth.login",
        resource_type="user",
        resource_id=user.id,
        actor=user,
        details={"role": user.role.name},
        ip_address=client_ip,
    )
    db.commit()
    db.refresh(user)

    return TokenResponse(
        access_token=token,
        expires_at=expires_at,
        user=UserMeResponse.model_validate(user),
    )


@router.post("/logout")
def logout(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Record explicit user logout in the audit trail."""
    write_audit_log(
        db,
        action="auth.logout",
        resource_type="user",
        resource_id=current_user.id,
        actor=current_user,
        ip_address=get_client_ip(request),
    )
    db.commit()
    return {"message": "Logged out successfully."}


@router.get("/me", response_model=UserMeResponse)
def me(current_user: User = Depends(get_current_user)) -> UserMeResponse:
    """Return the authenticated user's profile and RBAC permissions."""
    return UserMeResponse.model_validate(current_user)


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Allow an authenticated user to change their own password."""
    if not verify_password(payload.current_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect.",
        )
    if payload.current_password == payload.new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be different from your current password.",
        )
    current_user.password_hash = hash_password(payload.new_password)
    write_audit_log(
        db,
        action="auth.change_password",
        resource_type="user",
        resource_id=current_user.id,
        actor=current_user,
        ip_address=get_client_ip(request),
    )
    db.commit()
    return {"message": "Password updated successfully."}
