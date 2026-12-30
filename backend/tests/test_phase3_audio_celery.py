"""Automated tests: Celery GPU queue, private audio streaming, FFmpeg chunking, and retention."""

from __future__ import annotations

import io
import json
import subprocess
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.database import session as db_session
from app.models.interview import ExitInterview, MeetingRecording
from app.models.nlp import TranscriptionJob
from app.services.recording.audio_processor import (
    AudioMetadata,
    AudioProcessingError,
    FFmpegAudioProcessor,
)
from app.services.recording.storage_manager import purge_expired_recordings
from app.workers.celery_app import celery_app
from app.workers.tasks import run_audio_preprocessing_pipeline


def _login(client: TestClient, email: str, password: str) -> str:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _create_dummy_wav(path: Path, duration_sec: float = 1.0, sample_rate: int = 16000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = b"\x00\x00" * int(sample_rate * duration_sec)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(frames)


def _make_wav_bytes(duration_sec: float = 1.0, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * int(sample_rate * duration_sec))
    return buf.getvalue()


def test_celery_gpu_serial_queue_configuration() -> None:
    assert celery_app.conf.worker_concurrency == 1
    assert celery_app.conf.worker_prefetch_multiplier == 1
    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.task_routes["app.workers.tasks.process_interview_recording_task"]["queue"] == "gpu_pipeline"


def test_private_recording_streaming_and_reprocess_trigger(client: TestClient, monkeypatch) -> None:
    hr_token = _login(client, "hr@company.com", "HrPass!12345")
    hr_headers = _headers(hr_token)

    enqueued: list[int] = []
    monkeypatch.setattr(
        "app.api.intake.process_interview_recording_task.delay",
        lambda interview_id: (enqueued.append(interview_id) or SimpleNamespace(id="celery-task-1")),
    )
    monkeypatch.setattr(
        "app.api.recordings.process_interview_recording_task.delay",
        lambda interview_id: (enqueued.append(interview_id) or SimpleNamespace(id="celery-task-2")),
    )

    upload = client.post(
        "/api/intake/audio",
        headers=hr_headers,
        files={"audio_file": ("exit_audio.wav", _make_wav_bytes(1.0), "audio/wav")},
        data={"async_mode": "true"},
    )
    assert upload.status_code == 202, upload.text
    code = upload.json()["interview_code"]
    assert len(enqueued) == 1

    # Unauthenticated recording access denied
    assert client.get(f"/api/interviews/{code}/recording").status_code == 401

    # Authenticated metadata & HTTP Range streaming
    meta = client.get(f"/api/interviews/{code}/recording", headers=hr_headers)
    assert meta.status_code == 200
    assert meta.json()["recordings"][0]["status"] == "Ready"

    partial = client.get(
        f"/api/interviews/{code}/recording/stream",
        headers={**hr_headers, "Range": "bytes=0-15"},
    )
    assert partial.status_code == 206
    assert partial.headers["content-range"].startswith("bytes 0-15/")
    assert len(partial.content) == 16

    # Manual reprocess trigger succeeds
    manual = client.post(f"/api/interviews/{code}/transcribe", headers=hr_headers)
    assert manual.status_code == 200
    assert manual.json()["status"] == "Queued"
    assert len(enqueued) == 2


def test_ffmpeg_processor_chunking_and_corrupt_audio_handling(client: TestClient, tmp_path: Path) -> None:
    empty_file = tmp_path / "empty.ogg"
    empty_file.write_bytes(b"")
    proc = FFmpegAudioProcessor(ffmpeg_bin="ffmpeg", ffprobe_bin="ffprobe")
    try:
        proc.probe_audio(empty_file)
        assert False, "Expected AudioProcessingError on 0-byte file"
    except AudioProcessingError as exc:
        assert "empty" in str(exc).lower()

    fake_media = tmp_path / "has_video.webm"
    fake_media.write_bytes(b"fake")
    ffprobe_video_json = json.dumps(
        {
            "streams": [
                {"codec_type": "video", "codec_name": "vp8"},
                {"codec_type": "audio", "codec_name": "opus", "sample_rate": "48000", "channels": 1},
            ],
            "format": {"duration": "12.5"},
        }
    )
    with patch("app.services.recording.audio_processor.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(["ffprobe"], 0, stdout=ffprobe_video_json, stderr="")
        try:
            proc.probe_audio(fake_media)
            assert False, "Expected AudioProcessingError when video stream present"
        except AudioProcessingError as exc:
            assert "video stream" in str(exc).lower()

    # Headerless WebM/Ogg stream: ffprobe lacks format/stream duration ("N/A"), recovers via tags or ffmpeg decode
    streamed_webm = tmp_path / "streamed.webm"
    streamed_webm.write_bytes(b"fake-webm-opus")
    ffprobe_tag_json = json.dumps(
        {
            "streams": [
                {
                    "codec_type": "audio",
                    "codec_name": "opus",
                    "sample_rate": "48000",
                    "channels": 1,
                    "duration": "N/A",
                    "tags": {"DURATION": "00:01:05.250000000"},
                }
            ],
            "format": {"duration": "N/A"},
        }
    )
    with patch("app.services.recording.audio_processor.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(["ffprobe"], 0, stdout=ffprobe_tag_json, stderr="")
        meta_tag = proc.probe_audio(streamed_webm)
    assert meta_tag.duration_seconds == 65.25

    ffprobe_no_dur_json = json.dumps(
        {
            "streams": [{"codec_type": "audio", "codec_name": "opus", "sample_rate": "48000", "channels": 1}],
            "format": {},
        }
    )
    with patch(
        "app.services.recording.audio_processor.subprocess.run",
        side_effect=[
            subprocess.CompletedProcess(["ffprobe"], 0, stdout=ffprobe_no_dur_json, stderr=""),
            subprocess.CompletedProcess(
                ["ffmpeg"],
                0,
                stdout="",
                stderr="size=N/A time=00:00:12.50 bitrate=N/A speed=120x\n",
            ),
        ],
    ):
        meta_dec = proc.probe_audio(streamed_webm)
    assert meta_dec.duration_seconds == 12.5

    wav_src = tmp_path / "long_16k_mono.wav"
    _create_dummy_wav(wav_src, duration_sec=0.5)
    with patch("app.services.recording.audio_processor.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(["ffmpeg"], 0, stdout="", stderr="")
        chunks = proc.split_audio_chunks(
            wav_src,
            tmp_path / "chunks",
            duration_seconds=650.0,
            chunk_seconds=300,
        )
    assert len(chunks) == 3
    assert (chunks[0].start_offset_sec, chunks[0].end_offset_sec) == (0.0, 300.0)
    assert (chunks[1].start_offset_sec, chunks[1].end_offset_sec) == (300.0, 600.0)
    assert (chunks[2].start_offset_sec, chunks[2].end_offset_sec) == (600.0, 650.0)


def test_worker_pipeline_and_retention_cleanup(client: TestClient, monkeypatch) -> None:
    hr_token = _login(client, "hr@company.com", "HrPass!12345")
    hr_headers = _headers(hr_token)
    monkeypatch.setattr(
        "app.api.intake.process_interview_recording_task.delay",
        lambda interview_id: SimpleNamespace(id="task-prep"),
    )
    upload = client.post(
        "/api/intake/audio",
        headers=hr_headers,
        files={"audio_file": ("worker_test.wav", _make_wav_bytes(1.0), "audio/wav")},
        data={"async_mode": "true"},
    )
    code = upload.json()["interview_code"]

    with db_session.SessionLocal() as db:
        iv = db.query(ExitInterview).filter(ExitInterview.interview_code == code).one()
        rec = db.query(MeetingRecording).filter(MeetingRecording.interview_id == iv.id).one()
        rec_path = Path(rec.file_path)

        class StubProcessor(FFmpegAudioProcessor):
            def probe_audio(self, source_path: Path) -> AudioMetadata:
                return AudioMetadata(
                    duration_seconds=45.0,
                    sample_rate=16000,
                    channels=1,
                    codec_name="pcm_s16le",
                    file_size_bytes=source_path.stat().st_size,
                )

            def normalize_to_wav(self, source_path: Path, target_wav_path: Path, **kwargs) -> Path:
                _create_dummy_wav(target_wav_path, duration_sec=0.5)
                return target_wav_path

        result = run_audio_preprocessing_pipeline(db, iv.id, audio_processor=StubProcessor(), task_id="task-xyz")
        assert result["status"] == "Preprocessed"
        assert result["tracks"][0]["duration_seconds"] == 45.0

        job = db.query(TranscriptionJob).filter(TranscriptionJob.interview_id == iv.id).one()
        assert job.status == "Preprocessed"

        # Corrupted audio failure transitions interview and job to Failed
        rec.status = "Ready"
        rec_path.write_bytes(b"")
        db.commit()
        failed_res = run_audio_preprocessing_pipeline(db, iv.id)
        assert failed_res["status"] == "Failed"
        db.refresh(iv)
        assert iv.status == "Failed"

        # Retention cleanup purges expired recording and deletes underlying file
        _create_dummy_wav(rec_path, duration_sec=0.2)
        assert rec_path.is_file()
        rec.retention_until = datetime.now(timezone.utc) - timedelta(days=1)
        db.commit()
        purged = purge_expired_recordings(db)
        assert purged == 1
        assert not rec_path.is_file()
        db.refresh(rec)
        assert rec.deleted_at is not None
        assert rec.status == "Expired"
