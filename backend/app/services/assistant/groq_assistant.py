"""Groq HR Assistant service with dual API key and dual model automatic fallback."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class AssistantUnavailableError(RuntimeError):
    """Raised when no configured Groq credentials succeed."""


@dataclass(frozen=True)
class GroqReply:
    content: str
    slot_used: int  # 1 or 2 (kept internal, never exposed in HR UI)
    model_used: str


class GroqAssistantService:
    """Calls Groq OpenAI-compatible chat completions with automatic Key-1 -> Key-2 fallback."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key_1: str | None = None,
        model_1: str | None = None,
        api_key_2: str | None = None,
        model_2: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        settings = get_settings()
        self.base_url = (base_url or settings.GROQ_API_BASE_URL).rstrip("/")
        self.api_key_1 = (api_key_1 if api_key_1 is not None else settings.GROQ_API_KEY_1) or ""
        self.model_1 = model_1 or settings.GROQ_MODEL_1
        self.api_key_2 = (api_key_2 if api_key_2 is not None else settings.GROQ_API_KEY_2) or ""
        self.model_2 = model_2 or settings.GROQ_MODEL_2
        self._transport = transport

    def configured_slots(self) -> list[tuple[int, str, str]]:
        """Return active `(slot_index, api_key, model_name)` credential pairs."""
        slots: list[tuple[int, str, str]] = []
        if self.api_key_1.strip():
            slots.append((1, self.api_key_1.strip(), self.model_1))
        if self.api_key_2.strip():
            slots.append((2, self.api_key_2.strip(), self.model_2))
        return slots

    def chat(
        self,
        *,
        messages: list[dict[str, str]],
        temperature: float = 0.25,
        max_tokens: int = 800,
    ) -> GroqReply:
        """Send chat completion request, seamlessly falling back to slot 2 if slot 1 fails."""
        slots = self.configured_slots()
        if not slots:
            raise AssistantUnavailableError(
                "HR Assistant credentials are not configured. Contact your System Administrator."
            )

        client_kwargs: dict[str, Any] = {"timeout": 35.0}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        failures: list[str] = []
        with httpx.Client(**client_kwargs) as client:
            for slot_idx, api_key, model in slots:
                try:
                    resp = client.post(
                        f"{self.base_url}/chat/completions",
                        headers={
                            "Authorization": f"Bearer {api_key}",
                            "Content-Type": "application/json",
                        },
                        json={
                            "model": model,
                            "messages": messages,
                            "temperature": temperature,
                            "max_tokens": max_tokens,
                        },
                    )
                    if resp.status_code != 200:
                        logger.warning(
                            "Groq slot %s failed with HTTP %s; trying fallback if available.",
                            slot_idx,
                            resp.status_code,
                        )
                        failures.append(f"slot_{slot_idx}:HTTP_{resp.status_code}")
                        continue

                    data = resp.json()
                    content = (
                        ((data.get("choices") or [{}])[0].get("message") or {}).get("content")
                        or ""
                    ).strip()
                    if not content:
                        failures.append(f"slot_{slot_idx}:empty_response")
                        continue

                    return GroqReply(content=content, slot_used=slot_idx, model_used=model)
                except (httpx.HTTPError, ValueError, KeyError) as exc:
                    logger.warning(
                        "Groq slot %s request error (%s); trying fallback if available.",
                        slot_idx,
                        type(exc).__name__,
                    )
                    failures.append(f"slot_{slot_idx}:{type(exc).__name__}")
                    continue

        raise AssistantUnavailableError(
            "Assistant is temporarily busy across all configured keys. Please try again shortly."
        )
