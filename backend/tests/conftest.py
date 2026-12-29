"""Pytest fixtures providing an isolated temporary database and FastAPI TestClient."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("SECRET_KEY", "test-only-secret-key-at-least-32-bytes-long")
os.environ.setdefault("RATE_LIMIT_LOGIN_PER_MINUTE", "25")


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Create a fresh SQLite-backed FastAPI app instance per test."""
    db_file = tmp_path / "test_exit_interviews.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("STORAGE_ROOT", str(storage_dir))
    monkeypatch.setenv("SEED_ADMIN_EMAIL", "admin@company.com")
    monkeypatch.setenv("SEED_ADMIN_PASSWORD", "AdminPass!123")
    monkeypatch.setenv("SEED_HR_EMAIL", "hr@company.com")
    monkeypatch.setenv("SEED_HR_PASSWORD", "HrPass!12345")

    from app.core.config import get_settings
    get_settings.cache_clear()

    from app.api.auth import login_rate_limiter
    login_rate_limiter.reset()

    import app.database.session as db_session
    from app.database.base import Base
    import app.models  # noqa: F401

    test_engine = db_session.build_engine(f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setattr(db_session, "engine", test_engine)
    TestSessionLocal = db_session.sessionmaker(
        bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    monkeypatch.setattr(db_session, "SessionLocal", TestSessionLocal)

    import app.main as app_main
    monkeypatch.setattr(app_main, "engine", test_engine)
    monkeypatch.setattr(app_main, "SessionLocal", TestSessionLocal)

    Base.metadata.create_all(bind=test_engine)

    app = app_main.create_app()
    with TestClient(app) as test_client:
        yield test_client

    test_engine.dispose()
    get_settings.cache_clear()
