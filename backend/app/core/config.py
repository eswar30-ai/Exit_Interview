"""Application settings loaded from environment variables."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, List

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent


class Settings(BaseSettings):
    """Typed runtime settings sourced from environment variables or `.env`."""

    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "Exit Interview Management Platform"
    APP_ENV: str = "development"
    APP_TIMEZONE: str = "Asia/Kolkata"
    DEBUG: bool = False

    SECRET_KEY: str = "dev-insecure-change-in-production-32bytes-minimum"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480

    ALLOWED_ORIGINS: Annotated[List[str], NoDecode] = [
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ]
    RATE_LIMIT_LOGIN_PER_MINUTE: int = 10
    TEAM_INTAKE_API_KEY: str | None = None
    MAX_AUDIO_UPLOAD_MB: int = 250

    DATABASE_URL: str = (
        "mysql+pymysql://exit_user:change_me@127.0.0.1:3306/exit_interviews?charset=utf8mb4"
    )

    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_URL: str = "redis://localhost:6379/0"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/1"

    STORAGE_ROOT: Path = PROJECT_ROOT / "storage"
    RECORDING_RETENTION_DAYS: int = 90
    FFMPEG_BIN: str = "ffmpeg"
    FFPROBE_BIN: str = "ffprobe"
    AUDIO_CHUNK_SECONDS: int = 300
    CELERY_TASK_ALWAYS_EAGER: bool = False

    GPU_SERIAL_QUEUE: bool = True
    STT_PROVIDER: str = "faster_whisper"
    STT_MODEL_NAME: str = "large-v3-turbo"
    STT_DEVICE: str = "auto"
    STT_COMPUTE_TYPE: str = "float16"
    INDIC_CONFORMER_MODEL: str = "ai4bharat/indic-conformer-600m-multilingual"
    SRAVAANI_MODEL: str = "ARTPARK-IISc/SraVaani-1.0"
    SRAVAANI_NEMO_PATH: str | None = None
    PYANNOTE_MODEL: str = "pyannote/speaker-diarization-3.1"
    HF_TOKEN: str | None = None
    TRANSLATION_ENABLED: bool = True
    INDICTRANS2_MODEL: str = "ai4bharat/indictrans2-indic-en-1B"
    OLLAMA_BASE_URL: str = "http://127.0.0.1:11434"
    OLLAMA_MODEL: str = "qwen3:14b"

    GROQ_API_BASE_URL: str = "https://api.groq.com/openai/v1"
    GROQ_API_KEY_1: str | None = None
    GROQ_MODEL_1: str = "llama-3.3-70b-versatile"
    GROQ_API_KEY_2: str | None = None
    GROQ_MODEL_2: str = "llama-3.1-8b-instant"

    SEED_ADMIN_EMAIL: str = "admin@company.com"
    SEED_ADMIN_PASSWORD: str = "ChangeMe!12345"
    SEED_HR_EMAIL: str = "hr@company.com"
    SEED_HR_PASSWORD: str = "ChangeMe!12345"

    @field_validator("ALLOWED_ORIGINS", mode="before")
    @classmethod
    def _parse_origins(cls, value: object) -> List[str]:
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in text.split(",") if item.strip()]
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        return ["http://localhost:8000"]

    @field_validator("STORAGE_ROOT", mode="before")
    @classmethod
    def _resolve_storage(cls, value: object) -> Path:
        path = Path(str(value))
        if not path.is_absolute():
            path = (BACKEND_DIR / path).resolve()
        return path


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
