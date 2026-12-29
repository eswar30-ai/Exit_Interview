"""Department and Employee models."""

from __future__ import annotations

from datetime import date

from sqlalchemy import Date, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, SoftDeleteMixin, TimestampMixin


class Department(TimestampMixin, Base):
    """Company department lookup table."""

    __tablename__ = "departments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    employees: Mapped[list[Employee]] = relationship("Employee", back_populates="department")


class Employee(TimestampMixin, SoftDeleteMixin, Base):
    """Resigned employee record managed by HR."""

    __tablename__ = "employees"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    department_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("departments.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    designation: Mapped[str] = mapped_column(String(120), nullable=False)
    business_unit: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    reporting_manager: Mapped[str | None] = mapped_column(String(150), nullable=True)
    ctc: Mapped[str | None] = mapped_column(String(64), nullable=True)
    date_of_joining: Mapped[date] = mapped_column(Date, nullable=False)
    resignation_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    last_working_day: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    resignation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    interview_status: Mapped[str] = mapped_column(
        String(32), default="Pending", nullable=False, index=True
    )

    department: Mapped[Department] = relationship("Department", back_populates="employees")
    exit_interviews: Mapped[list["ExitInterview"]] = relationship(
        "ExitInterview", back_populates="employee"
    )
