"""Automated tests for direct audio upload intake API (external team integration & HR upload)."""

from __future__ import annotations

import io
import json
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient

from app.api.intake import (
    get_intake_stt_service,
    get_intake_summarizer,
    get_intake_translator,
)
from app.core.config import get_settings
from app.services.speech_to_text.base import (
    STTAdapterCapabilities,
    STTService,
    TranscriptSegmentDTO,
    TranscriptionResult,
)
from app.services.summarization.ollama_summarizer import OllamaSummarizer
from app.services.translation.indictrans2_service import IndicTrans2Service


def _make_wav_bytes(duration_sec: float = 0.5, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * int(sample_rate * duration_sec))
    return buf.getvalue()


def _login(client: TestClient, email: str, password: str) -> str:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def test_intake_audio_auth_validation_and_standalone_sync_pipeline(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("TEAM_INTAKE_API_KEY", "team-secret-key-123456")
    get_settings.cache_clear()

    wav_bytes = _make_wav_bytes(0.5)

    # 1. Missing or invalid auth rejected
    no_auth = client.post(
        "/api/intake/audio",
        files={"audio_file": ("interview.wav", wav_bytes, "audio/wav")},
    )
    assert no_auth.status_code == 401

    bad_key = client.post(
        "/api/intake/audio",
        headers={"X-API-Key": "wrong-key"},
        files={"audio_file": ("interview.wav", wav_bytes, "audio/wav")},
    )
    assert bad_key.status_code == 401

    # 2. Validation: bad extension, empty file, corrupted wav
    api_headers = {"X-API-Key": "team-secret-key-123456"}
    assert (
        client.post(
            "/api/intake/audio",
            headers=api_headers,
            files={"audio_file": ("notes.txt", b"hello", "text/plain")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/intake/audio",
            headers=api_headers,
            files={"audio_file": ("empty.wav", b"", "audio/wav")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/intake/audio",
            headers=api_headers,
            files={"audio_file": ("corrupt.wav", b"not-a-real-wav-file", "audio/wav")},
        ).status_code
        == 422
    )

    # 3. Override STT, Translator, and Qwen3 Summarizer for deterministic E2E test
    class StubSTT(STTService):
        provider_name = "faster_whisper"
        model_name = "large-v3-turbo"

        def capabilities(self) -> STTAdapterCapabilities:
            return STTAdapterCapabilities("faster_whisper", "large-v3-turbo", True, "MIT", False, ["te", "en"], "ok")

        def get_supported_languages(self) -> list[str]:
            return ["te", "en"]

        def load(self) -> None:
            pass

        def unload(self) -> None:
            pass

        def detect_language(self, audio_path: Path) -> tuple[str, float]:
            return ("te", 0.96)

        def transcribe(self, audio_path: Path, *, language: str | None = None) -> TranscriptionResult:
            return TranscriptionResult(
                language="te",
                language_confidence=0.96,
                segments=[
                    TranscriptSegmentDTO(0.0, 4.5, "నాకు మెరుగైన జీతం మరియు వృద్ధి కావాలి.", "te", 0.95),
                ],
                provider="faster_whisper",
                model_name="large-v3-turbo",
            )

    class StubTranslator(IndicTrans2Service):
        model_name = "ai4bharat/indictrans2-indic-en-1B"

        def translate_batch(self, texts, *, source_language: str, target_language: str = "en", batch_size: int = 8):
            return ["I want better salary and career growth." for _ in texts]

    summary_json = json.dumps(
        {
            "executive_summary": "Employee left seeking better compensation and career growth.",
            "resignation_reasons": ["Better compensation", "Career growth"],
            "salary_feedback": "Requested higher salary.",
            "career_growth_feedback": "Seeking stronger career progression.",
            "work_environment": "Not Discussed",
            "management_feedback": "Not Discussed",
            "team_feedback": "Not Discussed",
            "work_life_balance": "Not Discussed",
            "training_development_feedback": "Not Discussed",
            "employee_suggestions": ["Review pay bands"],
            "positive_feedback": [],
            "negative_feedback": ["Compensation below expectation"],
            "areas_requiring_hr_attention": ["Salary benchmarking"],
            "key_discussion_points": ["Compensation and growth"],
            "hr_action_items": ["Evaluate compensation parity"],
            "important_quotes": [{"speaker": "UNKNOWN", "timestamp": "00:00:00", "quote": "I want better salary and career growth."}],
            "conflicting_or_unclear_statements": [],
            "not_discussed": ["Work Environment", "Management", "Team", "Work-Life Balance", "Training"],
        }
    )
    stub_summarizer = OllamaSummarizer(
        base_url="http://127.0.0.1:11434",
        model_name="qwen3:14b",
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"message": {"content": summary_json}})),
    )

    import threading
    import time

    concurrency_lock = threading.Lock()
    active_workers = 0
    max_concurrent = 0
    gate = threading.Event()
    gate.set()

    class SerialTrackedSTT(StubSTT):
        def transcribe(self, audio_path: Path, *, language: str | None = None) -> TranscriptionResult:
            nonlocal active_workers, max_concurrent
            with concurrency_lock:
                active_workers += 1
                if active_workers > max_concurrent:
                    max_concurrent = active_workers
            try:
                gate.wait(timeout=3.0)
                return super().transcribe(audio_path, language=language)
            finally:
                with concurrency_lock:
                    active_workers -= 1

    def _wait_result(token: str, hdrs: dict[str, str]) -> dict:
        last: dict = {}
        for _ in range(100):
            resp = client.get(f"/api/intake/result/{token}", headers=hdrs)
            assert resp.status_code in (200, 202), resp.text
            last = resp.json()
            if not last["waiting"]:
                assert resp.status_code == 200
                return last
            time.sleep(0.05)
        raise AssertionError(f"Timed out waiting for token {token}: {last}")

    client.app.dependency_overrides[get_intake_stt_service] = lambda: SerialTrackedSTT()
    client.app.dependency_overrides[get_intake_translator] = lambda: StubTranslator()
    client.app.dependency_overrides[get_intake_summarizer] = lambda: stub_summarizer

    try:
        # Hold gate closed briefly so we deterministically verify 202 Waiting + single-file serialization
        gate.clear()

        # 1. Step 1: External team uploads audio_file -> immediate 202 + unique token
        res1 = client.post(
            "/api/intake/audio",
            headers=api_headers,
            files={"audio_file": ("exit_call_1.wav", wav_bytes, "audio/wav")},
            data={"language": "auto", "translate_to_english": "true"},
        )
        assert res1.status_code == 202, res1.text
        q1 = res1.json()
        token1 = q1["token"]
        code = q1["interview_code"]
        assert token1
        assert code.startswith("EX-")
        assert q1["waiting"] is True
        assert q1["status"] in ("Queued", "Processing")
        assert q1["status_url"] == f"/api/intake/result/{token1}"
        assert "transcript" not in q1
        assert "formatted_transcript" not in q1

        # Enqueue a second audio file while first is still processing
        res2 = client.post(
            "/api/intake/audio",
            headers=api_headers,
            files={"audio_file": ("exit_call_2.wav", wav_bytes, "audio/wav")},
            data={"language": "auto", "translate_to_english": "true"},
        )
        assert res2.status_code == 202, res2.text
        token2 = res2.json()["token"]
        assert token2 != token1

        # Step 2 (while queued/processing): GET /api/intake/result/{token2} returns 202 Waiting response
        waiting_res = client.get(f"/api/intake/result/{token2}", headers=api_headers)
        assert waiting_res.status_code == 202, waiting_res.text
        waiting_body = waiting_res.json()
        assert waiting_body["waiting"] is True
        assert waiting_body["status"] in ("Queued", "Processing")
        assert waiting_body["queue_position"] >= 1
        assert "summary" not in waiting_body or waiting_body["summary"] is None

        # Unblock worker and verify both finish serially (max_concurrent == 1)
        gate.set()
        body1 = _wait_result(token1, api_headers)
        body2 = _wait_result(token2, api_headers)

        assert max_concurrent == 1
        assert body1["status"] == "Processed"
        assert body1["detected_language"] == "te"
        assert "transcript" not in body1
        assert "formatted_transcript" not in body1
        assert body1["summary"]["resignation_reasons"] == ["Better compensation", "Career growth"]
        assert "## **Executive Summary**" in body1["formatted_summary"]
        assert "- **Compensation & Salary:**" in body1["formatted_summary"]
        assert body1["summary_status"] == "Completed"
        assert body2["status"] == "Processed"

        # Alias endpoint (/api/intake/audio/{code}) & PDF download using X-API-Key
        fetched = client.get(f"/api/intake/audio/{code}", headers=api_headers)
        assert fetched.status_code == 200
        assert fetched.json()["summary"]["executive_summary"].startswith("Employee left")

        pdf = client.get(f"/api/intake/audio/{code}/pdf", headers=api_headers)
        assert pdf.status_code == 200
        assert pdf.content.startswith(b"%PDF-")

        # Celery dispatch path + full team employee payload fields
        enqueued: list[int] = []
        monkeypatch.setattr(
            "app.api.intake.process_interview_recording_task.delay",
            lambda interview_id: (enqueued.append(interview_id) or SimpleNamespace(id="intake-task-99")),
        )

        # Invalid date format and timeline validation return 422
        assert (
            client.post(
                "/api/intake/audio",
                headers=api_headers,
                files={"audio_file": ("bad_date.wav", wav_bytes, "audio/wav")},
                data={"empid": "1001", "dateOfJoin": "not-a-date"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/intake/audio",
                headers=api_headers,
                files={"audio_file": ("bad_range.wav", wav_bytes, "audio/wav")},
                data={
                    "empid": "1001",
                    "dateOfJoin": "2026-04-01",
                    "resignation_date": "2026-11-30",
                    "lastworking_date": "2026-11-01",
                },
            ).status_code
            == 422
        )

        team_payload = {
            "empid": "1001",
            "name": "Employee Name",
            "bu": "Corporate",
            "department": "IT",
            "designation": "Software Engineer",
            "manager": "Manager Name",
            "ctc": "600000",
            "dateOfJoin": "2026-04-01",
            "lastworking_date": "2026-12-31",
            "resignation_date": "2026-11-30",
        }
        async_res = client.post(
            "/api/intake/audio",
            headers=api_headers,
            files={"audio_file": ("async_call.wav", wav_bytes, "audio/wav")},
            data=team_payload,
        )
        assert async_res.status_code == 202, async_res.text
        async_body = async_res.json()
        assert async_body["status"] == "Queued"
        assert async_body["task_id"] == "intake-task-99"
        assert async_body["employee"] == {
            "empid": "1001",
            "name": "Employee Name",
            "bu": "Corporate",
            "department": "IT",
            "designation": "Software Engineer",
            "manager": "Manager Name",
            "ctc": "600000",
            "dateOfJoin": "2026-04-01",
            "lastworking_date": "2026-12-31",
            "resignation_date": "2026-11-30",
        }
        assert len(enqueued) == 1

        # Verify persisted employee details on GET /api/intake/result/{token} and HR report
        team_poll = client.get(f"/api/intake/result/{async_body['token']}", headers=api_headers)
        assert team_poll.status_code == 202
        assert team_poll.json()["employee"]["ctc"] == "600000"
        assert team_poll.json()["employee"]["bu"] == "Corporate"

        hr_headers = {"Authorization": f"Bearer {_login(client, 'hr@company.com', 'HrPass!12345')}"}
        rep = client.get(f"/api/interviews/{async_body['interview_code']}/report", headers=hr_headers)
        assert rep.status_code == 200
        rep_emp = rep.json()["employee"]
        assert rep_emp["employee_code"] == "1001"
        assert rep_emp["business_unit"] == "Corporate"
        assert rep_emp["department"] == "IT"
        assert rep_emp["designation"] == "Software Engineer"
        assert rep_emp["reporting_manager"] == "Manager Name"
        assert rep_emp["ctc"] == "600000"
        assert rep_emp["date_of_joining"] == "2026-04-01"
        assert rep_emp["last_working_day"] == "2026-12-31"
        assert rep_emp["resignation_date"] == "2026-11-30"

        # HR JWT can also upload directly to an existing interview via /api/interviews/{code}/audio
        existing_upload = client.post(
            f"/api/interviews/{code}/audio",
            headers=hr_headers,
            files={"audio_file": ("followup.wav", wav_bytes, "audio/wav")},
            data={"language": "te"},
        )
        assert existing_upload.status_code == 202
        assert existing_upload.json()["interview_code"] == code
        assert len(enqueued) == 2
    finally:
        gate.set()
        client.app.dependency_overrides.pop(get_intake_stt_service, None)
        client.app.dependency_overrides.pop(get_intake_translator, None)
        client.app.dependency_overrides.pop(get_intake_summarizer, None)
        get_settings.cache_clear()
