"""Single-worker FIFO GPU pipeline queue ensuring strictly one audio file processes at a time."""

from __future__ import annotations

import logging
import queue
import socket
import threading
from collections import deque
from urllib.parse import urlparse

from app.database import session as db_session
from app.workers.tasks import run_interview_ai_pipeline

logger = logging.getLogger(__name__)


def is_redis_broker_reachable(broker_url: str, timeout: float = 0.25) -> bool:
    """Quick TCP check to verify whether a Redis broker is listening."""
    try:
        parsed = urlparse(broker_url)
        host = parsed.hostname or "localhost"
        port = parsed.port or 6379
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class SerialAudioQueue:
    """Thread-safe in-process FIFO worker guaranteeing 1 audio file on GPU at a time."""

    def __init__(self) -> None:
        self._queue: queue.Queue[tuple[int, dict]] = queue.Queue()
        self._lock = threading.RLock()
        self._active_id: int | None = None
        self._pending: deque[int] = deque()
        self._worker: threading.Thread | None = None

    def _ensure_worker_started(self) -> None:
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(
                    target=self._run_loop,
                    name="serial-gpu-audio-worker",
                    daemon=True,
                )
                self._worker.start()

    def _run_loop(self) -> None:
        while True:
            interview_id, overrides = self._queue.get()
            with self._lock:
                if interview_id in self._pending:
                    self._pending.remove(interview_id)
                self._active_id = interview_id
            try:
                with db_session.SessionLocal() as db:
                    run_interview_ai_pipeline(
                        db,
                        interview_id,
                        audio_processor=overrides.get("audio_processor"),
                        stt_service=overrides.get("stt_service"),
                        translator=overrides.get("translator"),
                        summarizer=overrides.get("summarizer"),
                        enable_summarization=True,
                        task_id=f"local-fifo-{interview_id}",
                    )
            except Exception:
                logger.exception("SerialAudioQueue failed for interview_id=%s", interview_id)
            finally:
                with self._lock:
                    if self._active_id == interview_id:
                        self._active_id = None
                self._queue.task_done()

    def _position_unlocked(self, interview_id: int) -> int:
        if self._active_id == interview_id:
            return 0
        try:
            return list(self._pending).index(interview_id) + 1
        except ValueError:
            return 0

    def enqueue(self, interview_id: int, **overrides: object) -> tuple[str, int]:
        """Add interview_id to the single-worker FIFO queue; return (task_id, queue_position)."""
        self._ensure_worker_started()
        with self._lock:
            if interview_id != self._active_id and interview_id not in self._pending:
                self._pending.append(interview_id)
                self._queue.put((interview_id, overrides))
            pos = self._position_unlocked(interview_id)
        return f"local-fifo-{interview_id}", pos

    def get_position(self, interview_id: int) -> int:
        """Return 0 if actively processing, 1..N if queued, or 0 if not in memory queue."""
        with self._lock:
            return self._position_unlocked(interview_id)


serial_audio_queue = SerialAudioQueue()
