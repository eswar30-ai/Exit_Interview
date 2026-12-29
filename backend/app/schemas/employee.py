"""Department and Employee schemas with date & duplicate validation."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

INTERVIEW_STATUSES = {
    "Pending",
    "Scheduled",
    "Waiting",
    "In Progress",
    "Completed",
    "Cancelled",
    "Processing",
    "Processed",
    "Failed",
}


class DepartmentCreate(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=500)


class DepartmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    description: str | None = None


class EmployeeBase(BaseModel):
    employee_code: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    full_name: str = Field(min_length=2, max_length=150)
    email: EmailStr
    phone: str | None = Field(default=None, max_length=32)
    department_id: int = Field(gt=0)
    designation: str = Field(min_length=2, max_length=120)
    business_unit: str | None = Field(default=None, max_length=120)
    reporting_manager: str | None = Field(default=None, max_length=150)
    ctc: str | None = Field(default=None, max_length=64)
    date_of_joining: date
    resignation_date: date | None = None
    last_working_day: date | None = None
    resignation_reason: str | None = Field(default=None, max_length=2000)
    interview_status: str = Field(default="Pending", max_length=32)

    @model_validator(mode="after")
    def _validate_dates_and_status(self) -> "EmployeeBase":
        if self.interview_status not in INTERVIEW_STATUSES:
            raise ValueError(f"Unsupported interview_status: {self.interview_status}")
        if self.resignation_date and self.resignation_date < self.date_of_joining:
            raise ValueError("Resignation date cannot be earlier than date of joining.")
        if self.last_working_day and self.date_of_joining and self.last_working_day < self.date_of_joining:
            raise ValueError("Last working day cannot be earlier than date of joining.")
        if self.resignation_date and self.last_working_day and self.last_working_day < self.resignation_date:
            raise ValueError("Last working day cannot be earlier than resignation date.")
        return self


class EmployeeCreate(EmployeeBase):
    pass


class EmployeeUpdate(BaseModel):
    employee_code: str | None = Field(default=None, min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    full_name: str | None = Field(default=None, min_length=2, max_length=150)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=32)
    department_id: int | None = Field(default=None, gt=0)
    designation: str | None = Field(default=None, min_length=2, max_length=120)
    business_unit: str | None = Field(default=None, max_length=120)
    reporting_manager: str | None = Field(default=None, max_length=150)
    ctc: str | None = Field(default=None, max_length=64)
    date_of_joining: date | None = None
    resignation_date: date | None = None
    last_working_day: date | None = None
    resignation_reason: str | None = Field(default=None, max_length=2000)
    interview_status: str | None = Field(default=None, max_length=32)

    @model_validator(mode="after")
    def _validate_status(self) -> "EmployeeUpdate":
        if self.interview_status is not None and self.interview_status not in INTERVIEW_STATUSES:
            raise ValueError(f"Unsupported interview_status: {self.interview_status}")
        return self


class EmployeeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    employee_code: str
    full_name: str
    email: EmailStr
    phone: str | None = None
    department_id: int
    department: DepartmentOut
    designation: str
    business_unit: str | None = None
    reporting_manager: str | None = None
    ctc: str | None = None
    date_of_joining: date
    resignation_date: date | None = None
    last_working_day: date | None = None
    resignation_reason: str | None = None
    interview_status: str
    created_at: datetime
    updated_at: datetime


class EmployeeListResponse(BaseModel):
    items: list[EmployeeOut]
    total: int
    page: int
    page_size: int
