"""Abstract STTService contract and shared DTOs for Indian multilingual transcription."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

PRIORITY_INDIAN_LANGUAGE_CODES: tuple[str, ...] = (
    "te",  # Telugu
    "hi",  # Hindi
    "en",  # English
    "ta",  # Tamil
    "kn",  # Kannada
    "ml",  # Malayalam
    "mr",  # Marathi
    "bn",  # Bengali
    "gu",  # Gujarati
    "pa",  # Punjabi
    "or",  # Odia
    "as",  # Assamese
    "ur",  # Urdu
)


class STTError(RuntimeError):
    """Raised when speech recognition fails or an adapter is not operational."""


@dataclass(frozen=True)
class TranscriptSegmentDTO:
    start_sec: float
    end_sec: float
    text: str
    language: str
    confidence: float | None = None
    speaker_label: str = "UNKNOWN"


@dataclass
class TranscriptionResult:
    language: str
    language_confidence: float | None
    segments: list[TranscriptSegmentDTO]
    provider: str
    model_name: str
    fallback_used: bool = False
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class STTAdapterCapabilities:
    provider: str
    model_name: str
    operational: bool
    license: str
    requires_hf_token: bool
    supported_languages: list[str]
    notes: str


class STTService(ABC):
    """Common interchangeable interface across local STT engines."""

    provider_name: str = "base"

    @abstractmethod
    def capabilities(self) -> STTAdapterCapabilities:
        """Report honest operational readiness, licensing, and language coverage."""

    @abstractmethod
    def get_supported_languages(self) -> list[str]:
        """Return ISO-639-1 language codes supported by this adapter."""

    @abstractmethod
    def load(self) -> None:
        """Load the STT model weights into memory/GPU."""

    @abstractmethod
    def unload(self) -> None:
        """Release model weights and clear GPU VRAM."""

    @abstractmethod
    def detect_language(self, audio_path: Path) -> tuple[str, float]:
        """Detect primary spoken language and return `(iso_code, confidence)`."""

    @abstractmethod
    def transcribe(
        self,
        audio_path: Path,
        *,
        language: str | None = None,
    ) -> TranscriptionResult:
        """Transcribe a full audio file into timestamped segments."""

    def transcribe_chunk(
        self,
        chunk_path: Path,
        *,
        start_offset_sec: float = 0.0,
        language: str | None = None,
    ) -> TranscriptionResult:
        """Transcribe an audio chunk and shift timestamps by `start_offset_sec`."""
        result = self.transcribe(chunk_path, language=language)
        if start_offset_sec == 0.0:
            return result
        shifted = [
            TranscriptSegmentDTO(
                start_sec=round(seg.start_sec + start_offset_sec, 3),
                end_sec=round(seg.end_sec + start_offset_sec, 3),
                text=seg.text,
                language=seg.language,
                confidence=seg.confidence,
                speaker_label=seg.speaker_label,
            )
            for seg in result.segments
        ]
        return TranscriptionResult(
            language=result.language,
            language_confidence=result.language_confidence,
            segments=shifted,
            provider=result.provider,
            model_name=result.model_name,
            fallback_used=result.fallback_used,
            warnings=list(result.warnings),
        )
