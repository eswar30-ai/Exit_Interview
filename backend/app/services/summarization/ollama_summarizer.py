"""Structured exit interview summarization using local Ollama (Qwen3 14B / 8B)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

import httpx
from pydantic import ValidationError

from app.core.config import get_settings
from app.schemas.report import ExitInterviewSummaryData

THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL | re.IGNORECASE)

SYSTEM_PROMPT = """You are an objective, neutral HR Exit Interview Analyst.
Analyze the complete speaker-attributed exit interview transcript and return ONLY a valid JSON object matching the exact schema below.

STRICT RULES:
1. Separate employee feedback from HR interviewer questions/statements. (When speakers appear as SPEAKER_00/SPEAKER_01, distinguish interviewer vs interviewee from conversational context without fabricating facts.)
2. Use neutral, professional, thorough corporate language.
3. Produce a DETAILED summary:
   - Write comprehensive multi-sentence explanations in "executive_summary" and every discussed feedback string field, highlighting key findings with **bold** markdown emphasis where helpful.
   - Format every item inside list arrays ("resignation_reasons", "employee_suggestions", "positive_feedback", "negative_feedback", "areas_requiring_hr_attention", "key_discussion_points", "hr_action_items") as "**Key Topic:** Detailed grounded explanation." (without leading bullet characters).
4. NEVER invent facts, reasons, or quotes not grounded in the transcript.
5. If a topic was not covered in the conversation, write "Not Discussed" for that string field and list the topic in "not_discussed".
6. Include timestamps (e.g., "00:01:12") for important employee quotes when available.
7. Highlight any conflicting or unclear statements in "conflicting_or_unclear_statements".
8. Do NOT make employment decisions or determine rehire eligibility.
9. Output ONLY raw JSON with no outer markdown fences or commentary.

REQUIRED JSON KEYS:
{
  "executive_summary": "string",
  "resignation_reasons": ["string"],
  "salary_feedback": "string",
  "career_growth_feedback": "string",
  "work_environment": "string",
  "management_feedback": "string",
  "team_feedback": "string",
  "work_life_balance": "string",
  "training_development_feedback": "string",
  "employee_suggestions": ["string"],
  "positive_feedback": ["string"],
  "negative_feedback": ["string"],
  "areas_requiring_hr_attention": ["string"],
  "key_discussion_points": ["string"],
  "hr_action_items": ["string"],
  "important_quotes": [{"speaker": "EMPLOYEE", "timestamp": "00:00:00", "quote": "string"}],
  "conflicting_or_unclear_statements": ["string"],
  "not_discussed": ["string"]
}"""


class SummarizationError(RuntimeError):
    """Raised when Ollama inference fails or never produces valid structured JSON."""


@dataclass
class SummarizationOutput:
    data: ExitInterviewSummaryData
    raw_response: str
    model_name: str
    attempts: int


def extract_json_payload(raw_text: str) -> str:
    """Strip Qwen3 thinking blocks or markdown fences to isolate the JSON object."""
    cleaned = THINK_BLOCK_RE.sub("", raw_text or "").strip()
    fence = JSON_FENCE_RE.search(cleaned)
    if fence:
        return fence.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


_LEADING_BULLET_RE = re.compile(r"^(?:[-•]+|\*(?!\*))\s*")


def _format_bullets(items: list[str], empty_label: str = "None reported.") -> list[str]:
    if not items:
        return [f"- *{empty_label}*"]
    lines: list[str] = []
    for raw in items:
        text = _LEADING_BULLET_RE.sub("", str(raw or "").strip()).strip()
        if text:
            lines.append(f"- {text}")
    return lines or [f"- *{empty_label}*"]


def format_summary_markdown(summary: ExitInterviewSummaryData) -> str:
    """Render a detailed, structured Markdown summary with bold headings and bullet points."""
    sections: list[str] = [
        "## **Executive Summary**",
        summary.executive_summary,
        "",
        "## **Primary Reasons for Resignation**",
        *_format_bullets(summary.resignation_reasons, "Not specified in interview."),
        "",
        "## **Detailed Feedback Breakdown**",
        f"- **Compensation & Salary:** {summary.salary_feedback}",
        f"- **Career Growth & Progression:** {summary.career_growth_feedback}",
        f"- **Work Environment & Culture:** {summary.work_environment}",
        f"- **Management & Leadership:** {summary.management_feedback}",
        f"- **Team & Colleague Collaboration:** {summary.team_feedback}",
        f"- **Workload & Work-Life Balance:** {summary.work_life_balance}",
        f"- **Training & Development:** {summary.training_development_feedback}",
        "",
        "## **Key Discussion Points**",
        *_format_bullets(summary.key_discussion_points, "None recorded."),
        "",
        "## **Positive Feedback**",
        *_format_bullets(summary.positive_feedback, "None recorded."),
        "",
        "## **Negative Feedback & Concerns**",
        *_format_bullets(summary.negative_feedback, "None recorded."),
        "",
        "## **Employee Suggestions**",
        *_format_bullets(summary.employee_suggestions, "None recorded."),
        "",
        "## **Areas Requiring HR Attention**",
        *_format_bullets(summary.areas_requiring_hr_attention, "None flagged."),
        "",
        "## **Actionable Recommendations**",
        *_format_bullets(summary.hr_action_items, "None assigned."),
    ]

    if summary.important_quotes:
        sections.extend(["", "## **Important Quotes**"])
        for q in summary.important_quotes:
            sections.append(f'- **[{q.timestamp}] {q.speaker}:** "{q.quote}"')

    if summary.conflicting_or_unclear_statements:
        sections.extend(
            [
                "",
                "## **Conflicting or Unclear Statements**",
                *_format_bullets(summary.conflicting_or_unclear_statements),
            ]
        )

    if summary.not_discussed:
        sections.extend(
            [
                "",
                "## **Topics Not Discussed**",
                *_format_bullets(summary.not_discussed),
            ]
        )

    return "\n".join(sections).strip()


class OllamaSummarizer:
    """Local Ollama client running Qwen3 with strict Pydantic JSON validation and retries."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        model_name: str | None = None,
        timeout_seconds: float = 180.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        settings = get_settings()
        self.base_url = (base_url or settings.OLLAMA_BASE_URL).rstrip("/")
        self.model_name = model_name or settings.OLLAMA_MODEL
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    def _build_payload(
        self,
        messages: list[dict[str, str]],
        *,
        use_json_format: bool = True,
        disable_think: bool = True,
    ) -> dict:
        payload: dict = {
            "model": self.model_name,
            "messages": messages,
            "stream": False,
            "keep_alive": 0,  # Release VRAM immediately after summarization for 16 GB GPU budget
            "options": {
                "temperature": 0.2,
                "repeat_penalty": 1.15,
                "num_predict": 3072,
                "num_ctx": 8192,
            },
        }
        if use_json_format:
            payload["format"] = "json"
        if disable_think and "qwen3" in self.model_name.lower():
            payload["think"] = False
        return payload

    def _post_chat(self, payload: dict) -> httpx.Response:
        url = f"{self.base_url}/api/chat"
        try:
            with httpx.Client(timeout=self.timeout_seconds, transport=self._transport) as client:
                return client.post(url, json=payload)
        except httpx.HTTPError as exc:
            raise SummarizationError(f"Unable to reach Ollama at {self.base_url}: {exc}") from exc

    def _call_chat(self, messages: list[dict[str, str]]) -> str:
        disable_think = True
        use_json_format = True
        resp = self._post_chat(
            self._build_payload(messages, use_json_format=use_json_format, disable_think=disable_think)
        )

        # Older Ollama builds reject `think`; retry without it cleanly
        if resp.status_code == 400 and "think" in resp.text.lower():
            disable_think = False
            resp = self._post_chat(
                self._build_payload(messages, use_json_format=use_json_format, disable_think=disable_think)
            )

        # Qwen3 grammar-constrained JSON mode can occasionally hit repeat limit on noisy input;
        # fall back to unconstrained JSON prompting + extract_json_payload()
        if resp.status_code >= 400 and "repeat limit" in resp.text.lower():
            use_json_format = False
            resp = self._post_chat(
                self._build_payload(messages, use_json_format=use_json_format, disable_think=disable_think)
            )

        if resp.status_code >= 400:
            raise SummarizationError(f"Ollama API returned {resp.status_code}: {resp.text}")

        body = resp.json()
        content = ((body.get("message") or {}).get("content")) or body.get("response") or ""
        if not str(content).strip():
            raise SummarizationError("Ollama returned an empty summarization response.")
        return str(content)

    def summarize(self, transcript_text: str, *, max_attempts: int = 3) -> SummarizationOutput:
        """Generate and Pydantic-validate structured exit interview summary with controlled retries."""
        if not transcript_text.strip():
            raise SummarizationError("Cannot summarize an empty transcript.")

        messages: list[dict[str, str]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    "Analyze the following exit interview transcript and return ONLY the required JSON object:\n\n"
                    f"{transcript_text}"
                ),
            },
        ]

        last_error = "Unknown validation failure"
        last_raw = ""

        for attempt in range(1, max_attempts + 1):
            last_raw = self._call_chat(messages)
            candidate_json = extract_json_payload(last_raw)
            try:
                parsed_obj = json.loads(candidate_json)
                validated = ExitInterviewSummaryData.model_validate(parsed_obj)
                return SummarizationOutput(
                    data=validated,
                    raw_response=last_raw,
                    model_name=self.model_name,
                    attempts=attempt,
                )
            except (json.JSONDecodeError, ValidationError) as exc:
                last_error = str(exc)
                messages.append({"role": "assistant", "content": last_raw})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Your previous output failed strict JSON/schema validation with error:\n"
                            f"{last_error}\n\n"
                            "Return ONLY a corrected JSON object matching the exact keys and types. "
                            "Do not add extra keys and do not include rehire decisions."
                        ),
                    }
                )

        raise SummarizationError(
            f"Model '{self.model_name}' failed JSON schema validation after {max_attempts} attempts: {last_error}"
        )
