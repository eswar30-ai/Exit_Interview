"""Idempotent seed data for roles, departments, and initial accounts."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_password
from app.models.employee import Department
from app.models.user import Role, User

DEFAULT_ROLES = [
    {
        "name": "admin",
        "description": "Platform administrator with full user, settings, and audit access.",
        "permissions": {
            "employees": ["read", "write", "delete"],
            "interviews": ["read", "write", "cancel", "approve"],
            "users": ["read", "write"],
            "settings": ["read", "write"],
            "audit": ["read"],
        },
    },
    {
        "name": "hr",
        "description": "HR specialist managing resignations, exit interviews, transcripts, and reports.",
        "permissions": {
            "employees": ["read", "write", "delete"],
            "interviews": ["read", "write", "cancel", "approve"],
            "users": ["read"],
            "settings": ["read"],
            "audit": ["read"],
        },
    },
    {
        "name": "interviewer",
        "description": "Assigned HR interviewer conducting exit interviews.",
        "permissions": {
            "employees": ["read"],
            "interviews": ["read", "conduct"],
            "users": [],
            "settings": [],
            "audit": [],
        },
    },
]

DEFAULT_DEPARTMENTS = [
    ("ENG", "Engineering", "Software, QA, and infrastructure teams"),
    ("PROD", "Product", "Product management and design"),
    ("HR", "Human Resources", "People operations and talent"),
    ("FIN", "Finance", "Accounting, payroll, and compliance"),
    ("SALES", "Sales", "Enterprise sales and account management"),
    ("OPS", "Operations", "Business and IT operations"),
]


def seed_initial_data(db: Session) -> None:
    """Ensure baseline roles, departments, and initial admin/HR accounts exist."""
    settings = get_settings()

    role_map: dict[str, Role] = {}
    for role_spec in DEFAULT_ROLES:
        role = db.scalar(select(Role).where(Role.name == role_spec["name"]))
        if role is None:
            role = Role(**role_spec)
            db.add(role)
            db.flush()
        role_map[role.name] = role

    for code, name, description in DEFAULT_DEPARTMENTS:
        existing_dept = db.scalar(select(Department).where(Department.code == code))
        if existing_dept is None:
            db.add(Department(code=code, name=name, description=description))

    if db.scalar(select(User.id).limit(1)) is None:
        db.add(
            User(
                email=settings.SEED_ADMIN_EMAIL.lower(),
                full_name="System Administrator",
                password_hash=hash_password(settings.SEED_ADMIN_PASSWORD),
                role_id=role_map["admin"].id,
                is_active=True,
            )
        )
        db.add(
            User(
                email=settings.SEED_HR_EMAIL.lower(),
                full_name="HR Manager",
                password_hash=hash_password(settings.SEED_HR_PASSWORD),
                role_id=role_map["hr"].id,
                is_active=True,
            )
        )

    db.commit()
