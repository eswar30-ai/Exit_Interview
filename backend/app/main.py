"""FastAPI application entrypoint for the Exit Interview Audio Transcription & Summarization Platform."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import admin, assistant, auth, dashboard, employees, intake, interviews, recordings, reports, transcripts
from app.core.config import get_settings
from app.database.base import Base
from app.database.seed import seed_initial_data
from app.database.session import SessionLocal, engine
import app.models  # noqa: F401 - ensure ORM models are registered

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize storage directories and seed baseline roles/departments/accounts."""
    settings = get_settings()
    for sub in ("recordings", "transcripts", "reports"):
        (settings.STORAGE_ROOT / sub).mkdir(parents=True, exist_ok=True)

    if settings.DATABASE_URL.startswith("sqlite"):
        Base.metadata.create_all(bind=engine)

    with SessionLocal() as db:
        seed_initial_data(db)

    yield


def create_app() -> FastAPI:
    """Build and configure the FastAPI application instance."""
    settings = get_settings()
    app = FastAPI(
        title=settings.APP_NAME,
        version="1.0.0",
        docs_url="/api/docs",
        redoc_url="/api/redoc",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key"],
    )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    api_router = APIRouter(prefix="/api")
    api_router.include_router(auth.router)
    api_router.include_router(employees.router)
    api_router.include_router(dashboard.router)
    api_router.include_router(interviews.router)
    api_router.include_router(recordings.router)
    api_router.include_router(transcripts.router)
    api_router.include_router(reports.router)
    api_router.include_router(intake.router)
    api_router.include_router(assistant.router)
    api_router.include_router(admin.router)

    @api_router.get("/health", tags=["Health"])
    def health() -> dict[str, str | bool]:
        return {
            "status": "ok",
            "environment": settings.APP_ENV,
            "gpu_serial_queue": settings.GPU_SERIAL_QUEUE,
        }

    app.include_router(api_router)

    if FRONTEND_DIR.is_dir():
        for subdir in ("css", "js", "assets"):
            target = FRONTEND_DIR / subdir
            if target.is_dir():
                app.mount(f"/{subdir}", StaticFiles(directory=str(target)), name=subdir)

        @app.get("/", include_in_schema=False)
        def serve_index() -> FileResponse:
            return FileResponse(str(FRONTEND_DIR / "index.html"))

    return app


app = create_app()
