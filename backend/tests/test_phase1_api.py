"""Phase 1 automated integration tests: schema, auth, RBAC, employees, dashboard, admin."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.database.base import Base
import app.models  # noqa: F401


EXPECTED_TABLES = {
    "users",
    "roles",
    "employees",
    "departments",
    "exit_interviews",
    "meeting_recordings",
    "transcription_jobs",
    "transcript_segments",
    "translations",
    "ai_summaries",
    "hr_reviews",
    "audit_logs",
}


def _login(client: TestClient, email: str, password: str) -> str:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_all_15_database_tables_registered() -> None:
    assert EXPECTED_TABLES.issubset(set(Base.metadata.tables.keys()))


def test_health_and_frontend_assets_served(client: TestClient) -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["gpu_serial_queue"] is True

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert "ExitPulse HR" in index_resp.text

    css_resp = client.get("/css/styles.css")
    assert css_resp.status_code == 200
    js_resp = client.get("/js/app.js")
    assert js_resp.status_code == 200
    logo_resp = client.get("/assets/logo.svg")
    assert logo_resp.status_code == 200


def test_authentication_and_audit_logging(client: TestClient) -> None:
    bad = client.post("/api/auth/login", json={"email": "hr@company.com", "password": "wrong-password"})
    assert bad.status_code == 401

    token = _login(client, "hr@company.com", "HrPass!12345")
    me = client.get("/api/auth/me", headers=_auth_headers(token))
    assert me.status_code == 200
    assert me.json()["email"] == "hr@company.com"
    assert me.json()["role"]["name"] == "hr"

    logout = client.post("/api/auth/logout", headers=_auth_headers(token))
    assert logout.status_code == 200

    logs = client.get("/api/audit-logs", headers=_auth_headers(token))
    assert logs.status_code == 200
    actions = {item["action"] for item in logs.json()["items"]}
    assert {"auth.login_failed", "auth.login", "auth.logout"}.issubset(actions)


def test_employee_crud_duplicate_detection_and_soft_delete(client: TestClient) -> None:
    hr_token = _login(client, "hr@company.com", "HrPass!12345")
    headers = _auth_headers(hr_token)

    depts = client.get("/api/departments", headers=headers).json()
    assert len(depts) >= 1
    dept_id = depts[0]["id"]

    payload = {
        "employee_code": "EMP-1001",
        "full_name": "Aarav Reddy",
        "email": "aarav.reddy@company.com",
        "phone": "+91-9876543210",
        "department_id": dept_id,
        "designation": "Backend Engineer",
        "reporting_manager": "Vikram Mehta",
        "date_of_joining": "2023-01-15",
        "resignation_date": "2026-11-20",
        "last_working_day": "2026-12-20",
        "resignation_reason": "Relocating to another city",
        "interview_status": "Pending",
    }

    created = client.post("/api/employees", json=payload, headers=headers)
    assert created.status_code == 201, created.text
    emp_id = created.json()["id"]

    # Duplicate employee_code (case-insensitive)
    dup_code = {**payload, "employee_code": "emp-1001", "email": "other@company.com"}
    assert client.post("/api/employees", json=dup_code, headers=headers).status_code == 409

    # Duplicate email (case-insensitive)
    dup_email = {**payload, "employee_code": "EMP-1002", "email": "AARAV.REDDY@COMPANY.COM"}
    assert client.post("/api/employees", json=dup_email, headers=headers).status_code == 409

    # Invalid resignation timeline
    bad_dates = {**payload, "employee_code": "EMP-1003", "email": "bad@company.com", "last_working_day": "2026-11-01"}
    assert client.post("/api/employees", json=bad_dates, headers=headers).status_code == 422

    # Search & filter
    listed = client.get("/api/employees?search=Aarav", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    # Update resignation reason & status
    updated = client.put(
        f"/api/employees/{emp_id}",
        json={"interview_status": "Scheduled", "resignation_reason": "Higher studies"},
        headers=headers,
    )
    assert updated.status_code == 200
    assert updated.json()["interview_status"] == "Scheduled"

    # Dashboard reflects resigned employee
    summary = client.get("/api/dashboard/summary", headers=headers)
    assert summary.status_code == 200
    assert summary.json()["kpis"]["total_resigned_employees"] == 1

    # Soft delete hides employee from active queries
    deleted = client.delete(f"/api/employees/{emp_id}", headers=headers)
    assert deleted.status_code == 200
    assert client.get(f"/api/employees/{emp_id}", headers=headers).status_code == 404
    assert client.get("/api/dashboard/summary", headers=headers).json()["kpis"]["total_resigned_employees"] == 0


def test_rbac_user_management_and_settings_do_not_expose_secrets(client: TestClient) -> None:
    admin_token = _login(client, "admin@company.com", "AdminPass!123")
    hr_token = _login(client, "hr@company.com", "HrPass!12345")

    # HR cannot create users or update settings
    new_user = {
        "email": "interviewer@company.com",
        "full_name": "Meera Nair",
        "password": "StrongPass!123",
        "role_name": "interviewer",
    }
    assert client.post("/api/users", json=new_user, headers=_auth_headers(hr_token)).status_code == 403
    assert client.get("/api/settings", headers=_auth_headers(hr_token)).status_code == 403
    assert client.put("/api/settings", json={"recording_retention_days": 60}, headers=_auth_headers(hr_token)).status_code == 403

    # Admin creates interviewer user and updates settings
    created_user = client.post("/api/users", json=new_user, headers=_auth_headers(admin_token))
    assert created_user.status_code == 201

    # Single active System Administrator rule: second admin is rejected
    second_admin = {
        "email": "admin2@company.com",
        "full_name": "Second Admin",
        "password": "StrongPass!123",
        "role_name": "admin",
    }
    assert client.post("/api/users", json=second_admin, headers=_auth_headers(admin_token)).status_code == 400

    # Password change flow for HR user
    assert (
        client.post(
            "/api/auth/change-password",
            json={"current_password": "WrongPassword!1", "new_password": "NewHrPass!12345"},
            headers=_auth_headers(hr_token),
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/auth/change-password",
            json={"current_password": "HrPass!12345", "new_password": "HrPass!12345"},
            headers=_auth_headers(hr_token),
        ).status_code
        == 400
    )
    pw_ok = client.post(
        "/api/auth/change-password",
        json={"current_password": "HrPass!12345", "new_password": "NewHrPass!12345"},
        headers=_auth_headers(hr_token),
    )
    assert pw_ok.status_code == 200
    assert client.post("/api/auth/login", json={"email": "hr@company.com", "password": "HrPass!12345"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "hr@company.com", "password": "NewHrPass!12345"}).status_code == 200
    # Restore original password so downstream assertions in this test aren't affected
    assert (
        client.post(
            "/api/auth/change-password",
            json={"current_password": "NewHrPass!12345", "new_password": "HrPass!12345"},
            headers=_auth_headers(_login(client, "hr@company.com", "NewHrPass!12345")),
        ).status_code
        == 200
    )

    updated_settings = client.put(
        "/api/settings",
        json={"company_name": "Acme India Pvt Ltd", "recording_retention_days": 120},
        headers=_auth_headers(admin_token),
    )
    assert updated_settings.status_code == 200
    settings_body = updated_settings.json()
    assert settings_body["company_name"] == "Acme India Pvt Ltd"
    assert settings_body["recording_retention_days"] == 120
    assert "SECRET_KEY" not in settings_body
    assert "LIVEKIT_API_SECRET" not in settings_body

    # Interviewer cannot create or delete employees
    iv_token = _login(client, "interviewer@company.com", "StrongPass!123")
    depts = client.get("/api/departments", headers=_auth_headers(iv_token)).json()
    forbidden_emp = client.post(
        "/api/employees",
        json={
            "employee_code": "EMP-999",
            "full_name": "Blocked Create",
            "email": "blocked@company.com",
            "department_id": depts[0]["id"],
            "designation": "Analyst",
            "date_of_joining": "2024-01-01",
        },
        headers=_auth_headers(iv_token),
    )
    assert forbidden_emp.status_code == 403


def test_employee_filtering_pagination_and_login_rate_limit(client: TestClient) -> None:
    hr_token = _login(client, "hr@company.com", "HrPass!12345")
    headers = _auth_headers(hr_token)
    depts = client.get("/api/departments", headers=headers).json()
    d0, d1 = depts[0]["id"], depts[1]["id"]

    for idx, (dept, status_val) in enumerate([(d0, "Pending"), (d0, "Scheduled"), (d1, "Completed")], start=1):
        resp = client.post(
            "/api/employees",
            json={
                "employee_code": f"EMP-200{idx}",
                "full_name": f"Employee {idx}",
                "email": f"emp{idx}@company.com",
                "department_id": dept,
                "designation": "Engineer",
                "date_of_joining": "2023-01-01",
                "resignation_date": "2026-11-01",
                "last_working_day": "2026-12-01",
                "interview_status": status_val,
            },
            headers=headers,
        )
        assert resp.status_code == 201

    page1 = client.get("/api/employees?page=1&page_size=2", headers=headers).json()
    assert page1["total"] == 3
    assert len(page1["items"]) == 2

    filtered = client.get(f"/api/employees?department_id={d0}&interview_status=Scheduled", headers=headers).json()
    assert filtered["total"] == 1
    assert filtered["items"][0]["employee_code"] == "EMP-2002"

    # Rate limit check (conftest sets RATE_LIMIT_LOGIN_PER_MINUTE=25; exhaust bucket for this email)
    from app.api.auth import login_rate_limiter

    original_max = login_rate_limiter.max_requests
    login_rate_limiter.max_requests = 2
    login_rate_limiter.reset()
    try:
        for _ in range(2):
            assert client.post("/api/auth/login", json={"email": "hr@company.com", "password": "wrong-password"}).status_code == 401
        blocked = client.post("/api/auth/login", json={"email": "hr@company.com", "password": "wrong-password"})
        assert blocked.status_code == 429
    finally:
        login_rate_limiter.max_requests = original_max
        login_rate_limiter.reset()


def test_settings_parses_comma_and_json_allowed_origins_from_dotenv(tmp_path) -> None:
    from app.core.config import Settings

    env_csv = tmp_path / "csv.env"
    env_csv.write_text("ALLOWED_ORIGINS=http://localhost:8000,http://127.0.0.1:8000\n", encoding="utf-8")
    s_csv = Settings(_env_file=str(env_csv))
    assert s_csv.ALLOWED_ORIGINS == ["http://localhost:8000", "http://127.0.0.1:8000"]

    env_json = tmp_path / "json.env"
    env_json.write_text('ALLOWED_ORIGINS=["https://exit.company.com"]\n', encoding="utf-8")
    s_json = Settings(_env_file=str(env_json))
    assert s_json.ALLOWED_ORIGINS == ["https://exit.company.com"]


def test_mysql_engine_dialect_and_default_database_url(tmp_path) -> None:
    from app.core.config import Settings
    from app.database.session import build_engine

    blank_env = tmp_path / "blank.env"
    blank_env.write_text("", encoding="utf-8")
    settings = Settings(_env_file=str(blank_env))
    assert settings.DATABASE_URL.startswith("mysql+pymysql://")

    mysql_engine = build_engine("mysql+pymysql://exit_user:secret@127.0.0.1:3306/exit_interviews?charset=utf8mb4")
    try:
        assert mysql_engine.dialect.name == "mysql"
        assert mysql_engine.dialect.driver == "pymysql"
    finally:
        mysql_engine.dispose()

