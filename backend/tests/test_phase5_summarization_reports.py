"""Automated tests: Qwen3 summarization, JSON retry validation, HR review, approval, and PDF export."""

from __future__ import annotations

import io
import json
import wave
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient

from app.api.reports import get_summarizer_service
from app.core.config import get_settings
from app.database import session as db_session
from app.models.interview import ExitInterview
from app.models.nlp import TranscriptSegment
from app.services.summarization.ollama_summarizer import (
    OllamaSummarizer,
    SummarizationError,
    format_summary_markdown,
)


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


def _valid_summary_dict() -> dict:
    return {
        "executive_summary": "The employee resigned primarily for higher compensation and role growth in R&D.",
        "resignation_reasons": ["Higher compensation offer", "Limited senior IC growth path"],
        "salary_feedback": "Base pay felt 15% below market benchmarks.",
        "career_growth_feedback": "Clearer promotion criteria requested for Staff Engineer track.",
        "work_environment": "Collaborative engineering culture & strong tooling.",
        "management_feedback": "Supportive direct manager with regular 1:1s.",
        "team_feedback": "Positive peer relationships across platform team.",
        "work_life_balance": "Manageable workload outside quarterly release weeks.",
        "training_development_feedback": "Not Discussed",
        "employee_suggestions": ["Publish transparent level expectations", "Review annual salary bands"],
        "positive_feedback": ["Supportive manager", "Good engineering autonomy"],
        "negative_feedback": ["Below-market base salary"],
        "areas_requiring_hr_attention": ["Compensation benchmarking for senior engineers"],
        "key_discussion_points": ["Resignation drivers", "Manager support", "Pay parity"],
        "hr_action_items": ["Share compensation benchmark findings with Total Rewards"],
        "important_quotes": [
            {
                "speaker": "EMPLOYEE",
                "timestamp": "00:00:19",
                "quote": "I enjoyed working with my manager, but compensation fell behind market.",
            }
        ],
        "conflicting_or_unclear_statements": [],
        "not_discussed": ["Training and Development"],
    }


def test_ollama_summarizer_retries_invalid_json_and_strips_think_tags() -> None:
    calls: list[dict] = []
    valid_json = json.dumps(_valid_summary_dict())

    def mock_ollama(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        calls.append(payload)
        if len(calls) == 1:
            bad = json.dumps({**_valid_summary_dict(), "rehire_eligible": True})
            return httpx.Response(200, json={"message": {"content": f"<think>reasoning</think>\n{bad}"}})
        return httpx.Response(
            200,
            json={"message": {"content": f"<think>fixed</think>\n```json\n{valid_json}\n```"}},
        )

    summarizer = OllamaSummarizer(
        base_url="http://127.0.0.1:11434",
        model_name="qwen3:14b",
        transport=httpx.MockTransport(mock_ollama),
    )
    out = summarizer.summarize("[00:00:12] HR: Reason?\n[00:00:19] EMPLOYEE: Compensation.")
    assert out.attempts == 2
    assert out.model_name == "qwen3:14b"
    assert calls[0]["model"] == "qwen3:14b"
    assert calls[0]["keep_alive"] == 0
    assert out.data.training_development_feedback == "Not Discussed"

    def always_bad(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"content": "not json at all"}})

    bad_summarizer = OllamaSummarizer(
        base_url="http://127.0.0.1:11434",
        model_name="qwen3:14b",
        transport=httpx.MockTransport(always_bad),
    )
    try:
        bad_summarizer.summarize("[00:00:12] HR: Hello", max_attempts=2)
        assert False, "Expected SummarizationError"
    except SummarizationError as exc:
        assert "2 attempts" in str(exc)

    # Verify repeat-limit 500 error triggers automatic unconstrained fallback
    repeat_calls: list[dict] = []

    def mock_repeat_limit(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        repeat_calls.append(payload)
        if len(repeat_calls) == 1:
            return httpx.Response(500, json={"error": "prediction aborted, token repeat limit reached"})
        return httpx.Response(200, json={"message": {"content": valid_json}})

    repeat_summarizer = OllamaSummarizer(
        base_url="http://127.0.0.1:11434",
        model_name="qwen3:14b",
        transport=httpx.MockTransport(mock_repeat_limit),
    )
    out2 = repeat_summarizer.summarize("[00:00:01] SPEAKER_00: Growth reasons.")
    assert repeat_calls[0]["think"] is False
    assert repeat_calls[0]["format"] == "json"
    assert "format" not in repeat_calls[1]
    assert out2.data.resignation_reasons == _valid_summary_dict()["resignation_reasons"]

    # Ensure format_summary_markdown preserves **Bold:** prefixes inside bullet items
    bold_summary = out2.data.model_copy(
        update={"resignation_reasons": ["**Salary Growth:** Below market rate", "- **Promotion:** Unclear path"]}
    )
    md = format_summary_markdown(bold_summary)
    assert "- **Salary Growth:** Below market rate" in md
    assert "- **Promotion:** Unclear path" in md


def test_summarization_hr_review_approval_and_pdf_export(client: TestClient, monkeypatch) -> None:
    hr_token = _login(client, "hr@company.com", "HrPass!12345")
    hr_headers = _headers(hr_token)
    hr_me = client.get("/api/auth/me", headers=hr_headers).json()
    depts = client.get("/api/departments", headers=hr_headers).json()

    client.post(
        "/api/employees",
        json={
            "employee_code": "EMP-6001",
            "full_name": "Neha Kulkarni & Partners",
            "email": "neha.k@company.com",
            "department_id": depts[0]["id"],
            "designation": "Lead <Platform> Engineer",
            "reporting_manager": "Suresh Babu",
            "date_of_joining": "2020-07-01",
            "resignation_date": "2026-12-01",
            "last_working_day": "2026-12-30",
            "resignation_reason": "Compensation & role growth",
        },
        headers=hr_headers,
    )

    valid_json = json.dumps(_valid_summary_dict())
    mock_sum = OllamaSummarizer(
        base_url="http://127.0.0.1:11434",
        model_name="qwen3:14b",
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(200, json={"message": {"content": valid_json}})
        ),
    )
    client.app.dependency_overrides[get_summarizer_service] = lambda: mock_sum
    monkeypatch.setattr(
        "app.api.intake.process_interview_recording_task.delay",
        lambda interview_id: SimpleNamespace(id="task-sum"),
    )

    try:
        upload = client.post(
            "/api/intake/audio",
            headers=hr_headers,
            files={"audio_file": ("neha.wav", _make_wav_bytes(), "audio/wav")},
            data={"employee_code": "EMP-6001", "language": "en", "async_mode": "true"},
        )
        assert upload.status_code == 202
        code = upload.json()["interview_code"]

        assert client.post(f"/api/interviews/{code}/summarize", headers=hr_headers).status_code == 409

        with db_session.SessionLocal() as db:
            iv_row = db.query(ExitInterview).filter(ExitInterview.interview_code == code).one()
            db.add_all(
                [
                    TranscriptSegment(
                        interview_id=iv_row.id,
                        segment_index=0,
                        speaker_label="HR",
                        start_time_sec=12.0,
                        end_time_sec=17.0,
                        original_language="en",
                        original_text="What is the primary reason for your resignation?",
                    ),
                    TranscriptSegment(
                        interview_id=iv_row.id,
                        segment_index=1,
                        speaker_label="EMPLOYEE",
                        start_time_sec=19.0,
                        end_time_sec=28.0,
                        original_language="en",
                        original_text="I enjoyed working with my manager, but compensation fell behind market.",
                    ),
                ]
            )
            iv_row.status = "Processed"
            db.commit()

        sum_resp = client.post(f"/api/interviews/{code}/summarize", headers=hr_headers)
        assert sum_resp.status_code == 200, sum_resp.text
        assert sum_resp.json()["model_name"] == "qwen3:14b"
        assert sum_resp.json()["status"] == "Completed"
        assert sum_resp.json()["approval_status"] == "Draft"

        edited_data = {**_valid_summary_dict(), "executive_summary": "HR-reviewed summary: compensation & growth."}
        edit_resp = client.put(
            f"/api/interviews/{code}/summary",
            json={
                "edited_summary": edited_data,
                "hr_observations": "Constructive discussion; employee open to alumni network.",
                "hr_corrections": "Clarified 15% pay gap vs internal band.",
            },
            headers=hr_headers,
        )
        assert edit_resp.status_code == 200
        assert edit_resp.json()["effective_summary"]["executive_summary"].startswith("HR-reviewed summary")
        assert edit_resp.json()["ai_summary"]["executive_summary"].startswith("The employee resigned")

        app_resp = client.post(
            f"/api/interviews/{code}/approve",
            json={"hr_observations": "Approved after Total Rewards briefing."},
            headers=hr_headers,
        )
        assert app_resp.status_code == 200
        assert app_resp.json()["approval_status"] == "Approved"
        assert app_resp.json()["reviewer_name"] == hr_me["full_name"]

        archived_pdf = get_settings().STORAGE_ROOT / "reports" / f"{code}_report.pdf"
        assert archived_pdf.is_file()
        assert archived_pdf.read_bytes().startswith(b"%PDF-")

        pdf_resp = client.get(f"/api/interviews/{code}/report/pdf", headers=hr_headers)
        assert pdf_resp.status_code == 200
        assert pdf_resp.headers["content-type"] == "application/pdf"
        assert pdf_resp.content.startswith(b"%PDF-")

        dash = client.get("/api/dashboard/summary", headers=hr_headers).json()
        assert len(dash["recent_reports"]) == 1

        analytics_resp = client.get("/api/dashboard/analytics", headers=hr_headers)
        assert analytics_resp.status_code == 200, analytics_resp.text
        analytics = analytics_resp.json()
        assert analytics["kpis"]["processed_interviews"] >= 1
        assert analytics["kpis"]["approved_reports"] >= 1
        assert analytics["kpis"]["top_driver_label"] != "No Data Yet"
        assert "what_summary" in analytics["executive_pillars"]
        assert "why_summary" in analytics["executive_pillars"]
        assert "improve_summary" in analytics["executive_pillars"]
        assert len(analytics["dimension_health"]) == 7
        assert len(analytics["resignation_drivers"]) >= 1
        assert len(analytics["improvement_actions"]) >= 1
        assert len(analytics["submission_trend"]) >= 1
        assert dash["recent_reports"][0]["approval_status"] == "Approved"

        ev_resp = client.get(
            "/api/dashboard/action-evidence",
            params={"topic": "Compensation parity", "codes": code},
            headers=hr_headers,
        )
        assert ev_resp.status_code == 200, ev_resp.text
        ev_data = ev_resp.json()
        assert len(ev_data["cases"]) == 1
        assert ev_data["cases"][0]["interview_code"] == code
        matched_segs = [seg for seg in ev_data["cases"][0]["segments"] if seg["is_match"]]
        assert len(matched_segs) >= 1
        assert "compensation" in matched_segs[0]["matched_terms"]
    finally:
        client.app.dependency_overrides.pop(get_summarizer_service, None)
