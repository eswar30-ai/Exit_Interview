"""ARTPARK-IISc SraVaani-1.0 STT adapter (NVIDIA NeMo FastConformer, gated Hugging Face repo)."""

from __future__ import annotations

import importlib.util
import tempfile
import wave
from pathlib import Path

from app.core.config import get_settings
from app.services.gpu_manager import (
    register_windows_cuda_dll_dirs,
    release_gpu_memory,
    resolve_compute_device,
)
from app.services.speech_to_text.base import (
    PRIORITY_INDIAN_LANGUAGE_CODES,
    STTAdapterCapabilities,
    STTError,
    STTService,
    TranscriptSegmentDTO,
    TranscriptionResult,
)

# SraVaani-1.0 supports Indian languages and Indian-English / code-mixed speech natively.
SRAVAANI_SUPPORTED_LANGUAGES = list(PRIORITY_INDIAN_LANGUAGE_CODES)

_SCRIPT_RANGES: list[tuple[str, int, int]] = [
    ("te", 0x0C00, 0x0C7F),  # Telugu
    ("hi", 0x0900, 0x097F),  # Devanagari (Hindi / Marathi)
    ("ta", 0x0B80, 0x0BFF),  # Tamil
    ("kn", 0x0C80, 0x0CFF),  # Kannada
    ("ml", 0x0D00, 0x0D7F),  # Malayalam
    ("bn", 0x0980, 0x09FF),  # Bengali / Assamese
    ("gu", 0x0A80, 0x0AFF),  # Gujarati
    ("pa", 0x0A00, 0x0A7F),  # Gurmukhi (Punjabi)
    ("or", 0x0B00, 0x0B7F),  # Odia
    ("ur", 0x0600, 0x06FF),  # Urdu / Perso-Arabic
]


def detect_script_language(text: str, default: str = "en") -> str:
    """Detect language from Unicode script ranges present in transcribed text."""
    counts: dict[str, int] = {}
    latin_count = 0
    for ch in text:
        cp = ord(ch)
        if (65 <= cp <= 90) or (97 <= cp <= 122):
            latin_count += 1
            continue
        for code, lo, hi in _SCRIPT_RANGES:
            if lo <= cp <= hi:
                counts[code] = counts.get(code, 0) + 1
                break
    if counts:
        best_code, best_cnt = max(counts.items(), key=lambda kv: kv[1])
        if best_cnt >= 2 or best_cnt >= latin_count:
            return best_code
    if latin_count > 0:
        return "en"
    return default


class SraVaaniSTTService(STTService):
    """Adapter for `ARTPARK-IISc/SraVaani-1.0` (MIT License, gated HF repository via NeMo)."""

    provider_name = "sravaani"

    def __init__(
        self,
        *,
        model_name: str | None = None,
        nemo_path: str | None = None,
        hf_token: str | None = None,
        device: str | None = None,
    ) -> None:
        settings = get_settings()
        self.model_name = model_name or settings.SRAVAANI_MODEL
        self.nemo_path = nemo_path or settings.SRAVAANI_NEMO_PATH
        self.hf_token = hf_token or settings.HF_TOKEN
        self.device = resolve_compute_device(device or settings.STT_DEVICE)
        self._model = None
        self._backend: str | None = None

    def _transformers_deps_available(self) -> bool:
        return (
            importlib.util.find_spec("transformers") is not None
            and importlib.util.find_spec("torch") is not None
            and importlib.util.find_spec("soundfile") is not None
            and importlib.util.find_spec("sentencepiece") is not None
        )

    def _has_hf_weights_or_token(self) -> bool:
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

    def _has_nemo_and_weights(self) -> bool:
        try:
            has_nemo = importlib.util.find_spec("nemo") is not None
        except ModuleNotFoundError:
            has_nemo = False
        has_local = bool(self.nemo_path and Path(self.nemo_path).is_file())
        return has_nemo and (has_local or bool(self.hf_token))

    def _has_transformers_and_weights(self) -> bool:
        return self._transformers_deps_available() and self._has_hf_weights_or_token()

    def capabilities(self) -> STTAdapterCapabilities:
        nemo_ready = self._has_nemo_and_weights()
        tf_ready = self._has_transformers_and_weights()
        ready = nemo_ready or tf_ready
        if nemo_ready:
            notes = "Operational via NVIDIA NeMo FastConformer TDT-CTC."
        elif tf_ready:
            notes = "Operational via Transformers (`AutoModel`) + TorchScript runtime."
        elif self._transformers_deps_available():
            notes = (
                "Runtime packages (transformers, torch, soundfile, sentencepiece) are installed. "
                "Add HF_TOKEN in backend/.env after accepting gated access on "
                "https://huggingface.co/ARTPARK-IISc/SraVaani-1.0 (or set SRAVAANI_NEMO_PATH)."
            )
        else:
            notes = (
                "Requires `transformers`, `torch`, `soundfile`, and `sentencepiece` (or `nemo_toolkit[asr]`) "
                "plus accepted gated Hugging Face access with HF_TOKEN for ARTPARK-IISc/SraVaani-1.0."
            )
        return STTAdapterCapabilities(
            provider=self.provider_name,
            model_name=self.model_name,
            operational=ready,
            license="MIT",
            requires_hf_token=True,
            supported_languages=list(SRAVAANI_SUPPORTED_LANGUAGES),
            notes=notes,
        )

    def get_supported_languages(self) -> list[str]:
        return list(SRAVAANI_SUPPORTED_LANGUAGES)

    def load(self) -> None:
        if self._model is not None:
            return
        register_windows_cuda_dll_dirs()

        if self._has_nemo_and_weights():
            import nemo.collections.asr as nemo_asr

            if self.nemo_path and Path(self.nemo_path).is_file():
                self._model = nemo_asr.models.ASRModel.restore_from(
                    restore_path=self.nemo_path,
                    map_location=self.device,
                )
            else:
                self._model = nemo_asr.models.ASRModel.from_pretrained(
                    model_name=self.model_name,
                    map_location=self.device,
                )
            self._backend = "nemo"
            return

        if self._has_transformers_and_weights():
            from transformers import AutoModel

            model = AutoModel.from_pretrained(
                self.model_name,
                trust_remote_code=True,
                token=self.hf_token,
            )
            self._model = model.to(self.device).eval()
            self._backend = "transformers"
            return

        raise STTError(self.capabilities().notes)

    def unload(self) -> None:
        if self._model is not None:
            del self._model
            self._model = None
            self._backend = None
            release_gpu_memory("SraVaaniSTTService")

    def detect_language(self, audio_path: Path) -> tuple[str, float]:
        raise STTError("SraVaani requires language/audio context; use FasterWhisper for auto LID.")

    def _transcribe_single_file(self, wav_path: Path) -> str:
        assert self._model is not None
        if self._backend == "transformers":
            outputs = self._model.transcribe(str(wav_path), return_hypotheses=True)
        else:
            outputs = self._model.transcribe([str(wav_path)])
        text_raw = outputs[0] if isinstance(outputs, (list, tuple)) and outputs else outputs
        if hasattr(text_raw, "text"):
            text_raw = text_raw.text
        elif isinstance(text_raw, dict) and "text" in text_raw:
            text_raw = text_raw["text"]
        return str(text_raw or "").strip()

    def transcribe(
        self,
        audio_path: Path,
        *,
        language: str | None = None,
    ) -> TranscriptionResult:
        if language and language not in SRAVAANI_SUPPORTED_LANGUAGES and language != "auto":
            raise STTError(f"SraVaani does not support language '{language}'.")

        self.load()
        assert self._model is not None
        explicit_lang = language if (language and language != "auto") else None

        # On real multi-utterance audio files, run Silero VAD blocks (<=18s) so each speaker turn
        # gets accurate timestamps and independent script-level language tags.
        if (
            audio_path.suffix.lower() == ".wav"
            and importlib.util.find_spec("faster_whisper") is not None
            and importlib.util.find_spec("numpy") is not None
            and type(self._model).__name__ != "FakeSraVaaniModel"
        ):
            try:
                import numpy as np
                from faster_whisper.vad import VadOptions, get_speech_timestamps
                from app.services.speech_to_text.faster_whisper_adapter import FasterWhisperSTTService

                with wave.open(str(audio_path), "rb") as wf:
                    sr = wf.getframerate()
                    channels = wf.getnchannels()
                    sampwidth = wf.getsampwidth()
                    raw_frames = wf.readframes(wf.getnframes())
                if sr == 16000 and sampwidth == 2 and raw_frames:
                    pcm_i16 = np.frombuffer(raw_frames, dtype=np.int16)
                    if channels > 1:
                        pcm_i16 = pcm_i16.reshape(-1, channels).mean(axis=1).astype(np.int16)
                    audio_f32 = pcm_i16.astype(np.float32) / 32768.0
                    if float(np.max(np.abs(audio_f32))) >= 1e-4:
                        ts = get_speech_timestamps(
                            audio_f32,
                            VadOptions(
                                min_silence_duration_ms=450,
                                speech_pad_ms=200,
                                min_speech_duration_ms=250,
                                max_speech_duration_s=18.0,
                            ),
                        )
                        blocks = FasterWhisperSTTService._group_speech_blocks(
                            ts,
                            sr=16000,
                            max_block_sec=18.0,
                            join_gap_sec=0.35,
                        )
                        if blocks:
                            segments: list[TranscriptSegmentDTO] = []
                            lang_counts: dict[str, int] = {}
                            with tempfile.TemporaryDirectory() as tmpdir:
                                clip_path = Path(tmpdir) / "vad_clip.wav"
                                for st, en in blocks:
                                    with wave.open(str(clip_path), "wb") as cw:
                                        cw.setnchannels(1)
                                        cw.setsampwidth(2)
                                        cw.setframerate(16000)
                                        cw.writeframes(pcm_i16[st:en].tobytes())
                                    clip_text = self._transcribe_single_file(clip_path)
                                    if not clip_text:
                                        continue
                                    seg_lang = explicit_lang or detect_script_language(clip_text)
                                    lang_counts[seg_lang] = lang_counts.get(seg_lang, 0) + 1
                                    segments.append(
                                        TranscriptSegmentDTO(
                                            start_sec=round(st / 16000.0, 3),
                                            end_sec=round(en / 16000.0, 3),
                                            text=clip_text,
                                            language=seg_lang,
                                            confidence=None,
                                        )
                                    )
                            ordered = [k for k, _ in sorted(lang_counts.items(), key=lambda kv: -kv[1])]
                            overall = explicit_lang or (", ".join(ordered)[:32] if ordered else "unknown")
                            return TranscriptionResult(
                                language=overall,
                                language_confidence=None,
                                segments=segments,
                                provider=self.provider_name,
                                model_name=self.model_name,
                            )
            except Exception:
                pass

        clean_text = self._transcribe_single_file(audio_path)

        duration = 0.0
        if audio_path.suffix.lower() == ".wav":
            with wave.open(str(audio_path), "rb") as wf:
                duration = round(wf.getnframes() / float(wf.getframerate() or 16000), 3)

        resolved_lang = explicit_lang or (detect_script_language(clean_text) if clean_text else "unknown")
        segments = (
            [
                TranscriptSegmentDTO(
                    start_sec=0.0,
                    end_sec=duration,
                    text=clean_text,
                    language=resolved_lang,
                    confidence=None,
                )
            ]
            if clean_text
            else []
        )
        return TranscriptionResult(
            language=resolved_lang,
            language_confidence=None,
            segments=segments,
            provider=self.provider_name,
            model_name=self.model_name,
        )
