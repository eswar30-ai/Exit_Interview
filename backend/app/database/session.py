"""SQLAlchemy engine and session factory configuration."""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


def ensure_mysql_database_exists(database_url: str) -> None:
    """Create target MySQL schema with utf8mb4 charset if it does not yet exist."""
    url_obj = make_url(database_url)
    if not url_obj.drivername.startswith("mysql") or not url_obj.database:
        return

    db_name = url_obj.database.replace("`", "``")
    server_url = url_obj.set(database=None)
    temp_engine = create_engine(server_url, pool_pre_ping=True, future=True)
    try:
        with temp_engine.connect() as conn:
            conn.execute(
                text(
                    f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
            )
            conn.commit()
    except SQLAlchemyError:
        # Proceed normally if database already exists or user lacks global CREATE privilege.
        pass
    finally:
        temp_engine.dispose()


def build_engine(database_url: str | None = None) -> Engine:
    """Create a configured SQLAlchemy Engine for MySQL (or SQLite in unit tests)."""
    url = database_url or get_settings().DATABASE_URL
    is_sqlite = url.startswith("sqlite")
    is_mysql = url.startswith("mysql")

    connect_args: dict[str, object] = {}
    engine_kwargs: dict[str, object] = {"pool_pre_ping": True, "future": True}

    if is_sqlite:
        connect_args = {"check_same_thread": False}
    elif is_mysql:
        connect_args = {"charset": "utf8mb4"}
        engine_kwargs.update({"pool_recycle": 1800, "pool_size": 10, "max_overflow": 20})

    engine = create_engine(
        url,
        connect_args=connect_args,
        **engine_kwargs,
    )
    if is_sqlite:
        @event.listens_for(engine, "connect")
        def _enable_sqlite_fks(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
    return engine


engine = build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a scoped SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
