"""Employee and Department management APIs with duplicate detection and soft deletion."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_client_ip, get_current_user, require_roles, write_audit_log
from app.database.base import utcnow
from app.database.session import get_db
from app.models.employee import Department, Employee
from app.models.user import User
from app.schemas.employee import (
    DepartmentCreate,
    DepartmentOut,
    EmployeeCreate,
    EmployeeListResponse,
    EmployeeOut,
    EmployeeUpdate,
)

router = APIRouter(tags=["Employees & Departments"])


def _get_active_employee_or_404(db: Session, employee_id: int) -> Employee:
    employee = db.scalar(
        select(Employee)
        .options(joinedload(Employee.department))
        .where(Employee.id == employee_id, Employee.deleted_at.is_(None))
    )
    if employee is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee not found.")
    return employee


def _check_duplicate_employee(
    db: Session,
    *,
    employee_code: str,
    email: str,
    exclude_id: int | None = None,
) -> None:
    code_norm = employee_code.strip().lower()
    email_norm = email.strip().lower()

    query = select(Employee).where(
        Employee.deleted_at.is_(None),
        or_(
            func.lower(Employee.employee_code) == code_norm,
            func.lower(Employee.email) == email_norm,
        ),
    )
    if exclude_id is not None:
        query = query.where(Employee.id != exclude_id)

    existing = db.scalar(query)
    if existing is not None:
        if existing.employee_code.lower() == code_norm:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Employee ID '{employee_code}' already exists.",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Employee email '{email}' is already registered.",
        )


@router.get("/departments", response_model=list[DepartmentOut])
def list_departments(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DepartmentOut]:
    """List all company departments sorted alphabetically."""
    depts = db.scalars(select(Department).order_by(Department.name.asc())).all()
    return [DepartmentOut.model_validate(d) for d in depts]


@router.post("/departments", response_model=DepartmentOut, status_code=status.HTTP_201_CREATED)
def create_department(
    payload: DepartmentCreate,
    request: Request,
    current_user: User = Depends(require_roles("admin", "hr")),
    db: Session = Depends(get_db),
) -> DepartmentOut:
    """Create a new department."""
    existing = db.scalar(
        select(Department).where(
            or_(
                func.lower(Department.code) == payload.code.strip().lower(),
                func.lower(Department.name) == payload.name.strip().lower(),
            )
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Department code or name already exists.",
        )
    dept = Department(
        code=payload.code.strip().upper(),
        name=payload.name.strip(),
        description=payload.description.strip() if payload.description else None,
    )
    db.add(dept)
    db.flush()
    write_audit_log(
        db,
        action="department.create",
        resource_type="department",
        resource_id=dept.id,
        actor=current_user,
        details={"code": dept.code, "name": dept.name},
        ip_address=get_client_ip(request),
    )
    db.commit()
    db.refresh(dept)
    return DepartmentOut.model_validate(dept)


@router.post("/employees", response_model=EmployeeOut, status_code=status.HTTP_201_CREATED)
def create_employee(
    payload: EmployeeCreate,
    request: Request,
    current_user: User = Depends(require_roles("admin", "hr")),
    db: Session = Depends(get_db),
) -> EmployeeOut:
    """Register a resigned employee with duplicate detection."""
    dept = db.get(Department, payload.department_id)
    if dept is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found.")

    _check_duplicate_employee(db, employee_code=payload.employee_code, email=str(payload.email))

    employee = Employee(
        employee_code=payload.employee_code.strip().upper(),
        full_name=payload.full_name.strip(),
        email=str(payload.email).strip().lower(),
        phone=payload.phone.strip() if payload.phone else None,
        department_id=payload.department_id,
        designation=payload.designation.strip(),
        reporting_manager=payload.reporting_manager.strip() if payload.reporting_manager else None,
        date_of_joining=payload.date_of_joining,
        resignation_date=payload.resignation_date,
        last_working_day=payload.last_working_day,
        resignation_reason=payload.resignation_reason.strip() if payload.resignation_reason else None,
        interview_status=payload.interview_status,
    )
    db.add(employee)
    db.flush()
    write_audit_log(
        db,
        action="employee.create",
        resource_type="employee",
        resource_id=employee.id,
        actor=current_user,
        details={"employee_code": employee.employee_code, "department_id": employee.department_id},
        ip_address=get_client_ip(request),
    )
    db.commit()
    return EmployeeOut.model_validate(_get_active_employee_or_404(db, employee.id))


@router.get("/employees", response_model=EmployeeListResponse)
def list_employees(
    search: str | None = Query(default=None, max_length=120),
    department_id: int | None = Query(default=None, gt=0),
    interview_status: str | None = Query(default=None, max_length=32),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EmployeeListResponse:
    """List employees with search, department/status filters, and pagination."""
    filters = [Employee.deleted_at.is_(None)]
    if department_id is not None:
        filters.append(Employee.department_id == department_id)
    if interview_status:
        filters.append(Employee.interview_status == interview_status)
    if search and search.strip():
        term = f"%{search.strip().lower()}%"
        filters.append(
            or_(
                func.lower(Employee.employee_code).like(term),
                func.lower(Employee.full_name).like(term),
                func.lower(Employee.email).like(term),
                func.lower(Employee.designation).like(term),
                func.lower(func.coalesce(Employee.reporting_manager, "")).like(term),
            )
        )

    total = db.scalar(select(func.count(Employee.id)).where(*filters)) or 0
    rows = (
        db.scalars(
            select(Employee)
            .options(joinedload(Employee.department))
            .where(*filters)
            .order_by(Employee.updated_at.desc(), Employee.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .all()
    )

    return EmployeeListResponse(
        items=[EmployeeOut.model_validate(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/employees/{employee_id}", response_model=EmployeeOut)
def get_employee(
    employee_id: int,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EmployeeOut:
    """Retrieve a single active employee profile."""
    return EmployeeOut.model_validate(_get_active_employee_or_404(db, employee_id))


@router.put("/employees/{employee_id}", response_model=EmployeeOut)
def update_employee(
    employee_id: int,
    payload: EmployeeUpdate,
    request: Request,
    current_user: User = Depends(require_roles("admin", "hr")),
    db: Session = Depends(get_db),
) -> EmployeeOut:
    """Edit employee details or register/update resignation dates."""
    employee = _get_active_employee_or_404(db, employee_id)
    updates = payload.model_dump(exclude_unset=True)

    if "department_id" in updates and db.get(Department, updates["department_id"]) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found.")

    next_code = updates.get("employee_code", employee.employee_code)
    next_email = str(updates.get("email", employee.email))
    _check_duplicate_employee(
        db,
        employee_code=next_code,
        email=next_email,
        exclude_id=employee.id,
    )

    next_doj = updates.get("date_of_joining", employee.date_of_joining)
    next_resig = updates.get("resignation_date", employee.resignation_date)
    next_lwd = updates.get("last_working_day", employee.last_working_day)
    if next_resig and next_resig < next_doj:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Resignation date cannot be earlier than date of joining.",
        )
    if next_lwd and next_lwd < next_doj:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Last working day cannot be earlier than date of joining.",
        )
    if next_resig and next_lwd and next_lwd < next_resig:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Last working day cannot be earlier than resignation date.",
        )

    for field, value in updates.items():
        if field == "employee_code" and value is not None:
            value = value.strip().upper()
        elif field == "email" and value is not None:
            value = str(value).strip().lower()
        elif isinstance(value, str) and field != "interview_status":
            value = value.strip() or None
        setattr(employee, field, value)

    write_audit_log(
        db,
        action="employee.update",
        resource_type="employee",
        resource_id=employee.id,
        actor=current_user,
        details={"updated_fields": sorted(updates.keys())},
        ip_address=get_client_ip(request),
    )
    db.commit()
    return EmployeeOut.model_validate(_get_active_employee_or_404(db, employee.id))


@router.delete("/employees/{employee_id}")
def delete_employee(
    employee_id: int,
    request: Request,
    current_user: User = Depends(require_roles("admin", "hr")),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Soft-delete an employee record while preserving historical audit integrity."""
    employee = _get_active_employee_or_404(db, employee_id)
    employee.deleted_at = utcnow()
    write_audit_log(
        db,
        action="employee.soft_delete",
        resource_type="employee",
        resource_id=employee.id,
        actor=current_user,
        details={"employee_code": employee.employee_code},
        ip_address=get_client_ip(request),
    )
    db.commit()
    return {"message": f"Employee {employee.employee_code} archived."}
