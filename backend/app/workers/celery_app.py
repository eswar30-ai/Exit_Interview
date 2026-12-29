"""Celery app configured with a single-concurrency GPU pipeline queue for 16 GB VRAM."""

from __future__ import annotations

from celery import Celery

from app.core.config import get_settings


def create_celery_app() -> Celery:
    """Create and configure the Celery instance."""
    settings = get_settings()
    app = Celery(
        "exit_interview_worker",
        broker=settings.CELERY_BROKER_URL,
        backend=settings.CELERY_RESULT_BACKEND,
        include=["app.workers.tasks"],
    )
    app.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        worker_concurrency=1 if settings.GPU_SERIAL_QUEUE else 2,
        task_always_eager=settings.CELERY_TASK_ALWAYS_EAGER,
        task_eager_propagates=False,
        task_default_queue="default",
        task_routes={
            "app.workers.tasks.process_interview_recording_task": {"queue": "gpu_pipeline"},
            "app.workers.tasks.cleanup_expired_recordings_task": {"queue": "default"},
        },
        beat_schedule={
            "daily-recording-retention-cleanup": {
                "task": "app.workers.tasks.cleanup_expired_recordings_task",
                "schedule": 86400.0,
            },
        },
    )
    return app


celery_app = create_celery_app()
