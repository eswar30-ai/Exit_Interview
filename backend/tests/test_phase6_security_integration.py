"""Security hardening and end-to-end audio-intake-to-PDF integration tests."""

from __future__ import annotations

import io
import json
import wave
from pathlib import Path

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


def _login(client: TestClient, email: str, password: str) -> str:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _make_wav_bytes() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 8000)
    return buf.getvalue()


def test_security_headers_sqli_protection_and_frontend_secret_isolation(client: TestClient) -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.headers["x-content-type-options"] == "nosniff"
    assert health.headers["x-frame-options"] == "DENY"
    assert health.headers["cache-control"] == "no-store"

    hr_headers = _headers(_login(client, "hr@company.com", "HrPass!12345"))
    sqli = "' OR '1'='1'; DROP TABLE employees; --"
    assert client.get(f"/api/employees?search={sqli}", headers=hr_headers).status_code == 200
    assert client.get(f"/api/interviews?search={sqli}", headers=hr_headers).status_code == 200
    assert client.get(f"/api/audit-logs?search={sqli}", headers=hr_headers).status_code == 200

    frontend_root = Path(__file__).resolve().parents[2] / "frontend"
    for asset in list(frontend_root.rglob("*.js")) + list(frontend_root.rglob("*.html")):
        content = asset.read_text(encoding="utf-8")
        assert "TEAM_INTAKE_API_KEY" not in content
        assert "SECRET_KEY" not in content


def test_full_audio_intake_e2e_and_cross_role_rbac(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("TEAM_INTAKE_API_KEY", "e2e-team-intake-key-12345")
    get_settings.cache_clear()

    admin_headers = _headers(_login(client, "admin@company.com", "AdminPass!123"))
    hr_headers = _headers(_login(client, "hr@company.com", "HrPass!12345"))

    client.post(
        "/api/users",
        json={
            "email": "other.interviewer@company.com",
            "full_name": "Rohan Iyer",
            "password": "Password!1234",
            "role_name": "interviewer",
        },
        headers=admin_headers,
    )
    other_iv_headers = _headers(_login(client, "other.interviewer@company.com", "Password!1234"))

    summary_json = json.dumps(
        {
            "executive_summary": "Employee cited relocation and compensation competitiveness.",
            "resignation_reasons": ["Relocation", "Higher compensation"],
            "salary_feedback": "Requested market-aligned salary review.",
            "career_growth_feedback": "Good technical exposure.",
            "work_environment": "Supportive team.",
            "management_feedback": "Positive manager relationship.",
            "team_feedback": "Strong peer collaboration.",
            "work_life_balance": "Balanced.",
            "training_development_feedback": "Not Discussed",
            "employee_suggestions": ["Offer remote relocation policy"],
            "positive_feedback": ["Supportive team"],
            "negative_feedback": ["Compensation lag"],
            "areas_requiring_hr_attention": ["Location flexibility"],
            "key_discussion_points": ["Relocation", "Compensation"],
            "hr_action_items": ["Review remote policy options"],
            "important_quotes": [{"speaker": "UNKNOWN", "timestamp": "00:00:18", "quote": "I am relocating with family."}],
            "conflicting_or_unclear_statements": [],
            "not_discussed": ["Training and Development"],
        }
    )

    class E2ESTT(STTService):
        provider_name = "faster_whisper"
        model_name = "large-v3-turbo"

        def capabilities(self) -> STTAdapterCapabilities:
            return STTAdapterCapabilities("faster_whisper", "large-v3-turbo", True, "MIT", False, ["hi", "en"], "ok")

        def get_supported_languages(self) -> list[str]:
            return ["hi", "en"]

        def load(self) -> None:
            pass

        def unload(self) -> None:
            pass

        def detect_language(self, audio_path: Path) -> tuple[str, float]:
            return ("hi", 0.99)

        def transcribe(self, audio_path: Path, *, language: str | None = None) -> TranscriptionResult:
            return TranscriptionResult(
                "hi",
                0.98,
                [
                    TranscriptSegmentDTO(10.0, 14.0, "आपके इस्तीफे का मुख्य कारण क्या है?", "hi", 0.97),
                    TranscriptSegmentDTO(18.0, 24.0, "मैं परिवार के साथ दूसरे शहर जा रही हूँ।", "hi", 0.96),
                ],
                "faster_whisper",
                "large-v3-turbo",
            )

    class E2ETranslator(IndicTrans2Service):
        model_name = "ai4bharat/indictrans2-indic-en-1B"

        def translate_batch(self, texts, *, source_language: str, target_language: str = "en", batch_size: int = 8):
            return [
                "What is the main reason for your resignation?" if "मुख्य" in t else "I am relocating to another city with family."
                for t in texts
            ]

    e2e_summarizer = OllamaSummarizer(
        base_url="http://127.0.0.1:11434",
        model_name="qwen3:14b",
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"message": {"content": summary_json}})),
    )

    client.app.dependency_overrides[get_intake_stt_service] = lambda: E2ESTT()
    client.app.dependency_overrides[get_intake_translator] = lambda: E2ETranslator()
    client.app.dependency_overrides[get_intake_summarizer] = lambda: e2e_summarizer

    try:
        import time

        intake_res = client.post(
            "/api/intake/audio",
            headers={"X-API-Key": "e2e-team-intake-key-12345"},
            files={"audio_file": ("hindi_exit.wav", _make_wav_bytes(), "audio/wav")},
            data={
                "employee_code": "EMP-7001",
                "employee_name": "Ananya Krishnan",
                "employee_email": "ananya.k@company.com",
                "language": "hi",
                "translate_to_english": "true",
            },
        )
        assert intake_res.status_code == 202, intake_res.text
        queued_body = intake_res.json()
        token = queued_body["token"]
        code = queued_body["interview_code"]
        assert token
        assert queued_body["waiting"] is True
        assert queued_body["status_url"] == f"/api/intake/result/{token}"

        body = queued_body
        for _ in range(80):
            poll = client.get(f"/api/intake/result/{token}", headers={"X-API-Key": "e2e-team-intake-key-12345"})
            assert poll.status_code in (200, 202), poll.text
            body = poll.json()
            if not body["waiting"]:
                assert poll.status_code == 200
                break
            time.sleep(0.05)

        assert body["waiting"] is False
        assert body["status"] == "Processed"
        assert "transcript" not in body
        assert "formatted_summary" in body and "## **Executive Summary**" in body["formatted_summary"]
        assert body["summary"]["resignation_reasons"] == ["Relocation", "Higher compensation"]
        stored_tr = client.get(f"/api/interviews/{code}/transcript", headers=hr_headers)
        assert stored_tr.status_code == 200 and len(stored_tr.json()["segments"]) == 2

        # Unassigned interviewer blocked (403); unauthenticated blocked (401)
        for endpoint in [
            f"/api/interviews/{code}/recording",
            f"/api/interviews/{code}/recording/stream",
            f"/api/interviews/{code}/transcript",
            f"/api/interviews/{code}/translation",
            f"/api/interviews/{code}/summary",
            f"/api/interviews/{code}/report",
            f"/api/interviews/{code}/report/pdf",
        ]:
            assert client.get(endpoint, headers=other_iv_headers).status_code == 403
            assert client.get(endpoint).status_code == 401

        assert client.post(
            f"/api/interviews/{code}/approve",
            json={"hr_observations": "Final review complete."},
            headers=hr_headers,
        ).json()["approval_status"] == "Approved"

        pdf = client.get(f"/api/interviews/{code}/report/pdf", headers=hr_headers)
        assert pdf.status_code == 200
        assert pdf.content.startswith(b"%PDF-")
    finally:
        client.app.dependency_overrides.pop(get_intake_stt_service, None)
        client.app.dependency_overrides.pop(get_intake_translator, None)
        client.app.dependency_overrides.pop(get_intake_summarizer, None)
        get_settings.cache_clear()
