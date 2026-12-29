"""AI4Bharat IndicConformer (600M multilingual) adapter."""

from __future__ import annotations

import importlib.util
import wave
from pathlib import Path

from app.core.config import get_settings
from app.services.gpu_manager import release_gpu_memory, resolve_compute_device
from app.services.speech_to_text.base import (
    STTAdapterCapabilities,
    STTError,
    STTService,
    TranscriptSegmentDTO,
    TranscriptionResult,
)

# 22 scheduled Indian languages supported by ai4bharat/indic-conformer-600m-multilingual.
# Note: English ('en') and automatic language detection are NOT supported natively by this model.
INDIC_CONFORMER_LANGUAGES = [
    "as", "bn", "brx", "doi", "gu", "hi", "kn", "ks", "kok", "mai", "ml",
    "mni", "mr", "ne", "or", "pa", "sa", "sat", "sd", "ta", "te", "ur",
]


class IndicConformerSTTService(STTService):
    """Adapter for `ai4bharat/indic-conformer-600m-multilingual` (MIT License)."""

    provider_name = "indic_conformer"

    def __init__(
        self,
        *,
        model_name: str | None = None,
        hf_token: str | None = None,
        device: str | None = None,
    ) -> None:
        settings = get_settings()
        self.model_name = model_name or settings.INDIC_CONFORMER_MODEL
        self.hf_token = hf_token or settings.HF_TOKEN
        self.device = resolve_compute_device(device or settings.STT_DEVICE)
        self._model = None

    def _dependencies_available(self) -> bool:
        return (
            importlib.util.find_spec("transformers") is not None
            and importlib.util.find_spec("torch") is not None
            and importlib.util.find_spec("torchaudio") is not None
            and importlib.util.find_spec("onnxruntime") is not None
        )

    def _has_weights_or_token(self) -> bool:
        if self.hf_token:
            return True
        if Path(self.model_name).exists():
            return True
        if importlib.util.find_spec("huggingface_hub") is not None:
            from huggingface_hub import try_to_load_from_cache

            cached = try_to_load_from_cache(self.model_name, "config.json")
            if isinstance(cached, str) and Path(cached).is_file():
                return True
        return False

    def capabilities(self) -> STTAdapterCapabilities:
        deps_ok = self._dependencies_available()
        auth_ok = self._has_weights_or_token()
        ready = deps_ok and auth_ok
        if ready:
            notes = (
                "Operational via Transformers + ONNXRuntime for 22 Indian languages. "
                "Requires explicit language code; falls back to FasterWhisper for English or auto-detect."
            )
        elif deps_ok:
            notes = (
                "Runtime packages (transformers, torch, torchaudio, onnxruntime) are installed. "
                "Add HF_TOKEN in backend/.env after accepting gated access on "
                "https://huggingface.co/ai4bharat/indic-conformer-600m-multilingual."
            )
        else:
            notes = "Requires `transformers`, `torch`, `torchaudio`, and `onnxruntime` (not installed)."
        return STTAdapterCapabilities(
            provider=self.provider_name,
            model_name=self.model_name,
            operational=ready,
            license="MIT",
            requires_hf_token=True,
            supported_languages=list(INDIC_CONFORMER_LANGUAGES),
            notes=notes,
        )

    def get_supported_languages(self) -> list[str]:
        return list(INDIC_CONFORMER_LANGUAGES)

    def load(self) -> None:
        if self._model is not None:
            return
        if not self._dependencies_available():
            raise STTError(
                "IndicConformer requires `transformers`, `torch`, `torchaudio`, and `onnxruntime`."
            )
        if not self._has_weights_or_token():
            raise STTError(self.capabilities().notes)
        from transformers import AutoModel

        self._model = AutoModel.from_pretrained(
            self.model_name,
            trust_remote_code=True,
            token=self.hf_token,
        )
        if self.device == "cuda":
            self._model = self._model.to("cuda")

    def unload(self) -> None:
        if self._model is not None:
            del self._model
            self._model = None
            release_gpu_memory("IndicConformerSTTService")

    def detect_language(self, audio_path: Path) -> tuple[str, float]:
        raise STTError(
            "IndicConformer requires a target Indian language code and does not perform standalone LID."
        )

    def transcribe(
        self,
        audio_path: Path,
        *,
        language: str | None = None,
    ) -> TranscriptionResult:
        if not language or language == "auto":
            raise STTError("IndicConformer requires an explicit Indian language override.")
        if language not in INDIC_CONFORMER_LANGUAGES:
            raise STTError(f"IndicConformer does not support language '{language}'.")

        self.load()
        assert self._model is not None

        import torch
        import torchaudio

        wav, sr = torchaudio.load(str(audio_path))
        if wav.shape[0] > 1:
            wav = torch.mean(wav, dim=0, keepdim=True)
        if sr != 16000:
            wav = torchaudio.functional.resample(wav, orig_freq=sr, new_freq=16000)
        if self.device == "cuda":
            wav = wav.to("cuda")

        with torch.no_grad():
            text = self._model(wav, language, "rnnt")

        duration = round(float(wav.shape[-1]) / 16000.0, 3)
        if duration == 0.0 and audio_path.suffix.lower() == ".wav":
            with wave.open(str(audio_path), "rb") as wf:
                duration = round(wf.getnframes() / float(wf.getframerate() or 16000), 3)

        clean_text = str(text or "").strip()
        segments = (
            [
                TranscriptSegmentDTO(
                    start_sec=0.0,
                    end_sec=duration,
                    text=clean_text,
                    language=language,
                    confidence=None,
                )
            ]
            if clean_text
            else []
        )
        return TranscriptionResult(
            language=language,
            language_confidence=None,
            segments=segments,
            provider=self.provider_name,
            model_name=self.model_name,
        )
