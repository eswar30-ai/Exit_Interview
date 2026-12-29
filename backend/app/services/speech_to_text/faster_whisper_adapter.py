"""FasterWhisper local STT adapter using `faster_whisper.WhisperModel`."""

from __future__ import annotations

import importlib.util
import logging
import math
from pathlib import Path

from app.core.config import get_settings
from app.services.gpu_manager import (
    register_windows_cuda_dll_dirs,
    release_gpu_memory,
    resolve_compute_device,
)
from app.services.speech_to_text.base import (
    STTAdapterCapabilities,
    STTError,
    STTService,
    TranscriptSegmentDTO,
    TranscriptionResult,
)

logger = logging.getLogger(__name__)

_CUDA_RUNTIME_ERROR_MARKERS = (
    "cublas",
    "cudnn",
    "cuda",
    "cannot be loaded",
    "is not found",
)

# Whisper supports these priority languages well; Odia ('or') is omitted here intentionally.
FASTER_WHISPER_PRIORITY_LANGUAGES = [
    "en",
    "hi",
    "te",
    "ta",
    "kn",
    "ml",
    "mr",
    "bn",
    "gu",
    "pa",
    "as",
    "ur",
]


class FasterWhisperSTTService(STTService):
    """Local FasterWhisper adapter (MIT License, ~3-4 GB VRAM in float16)."""

    provider_name = "faster_whisper"

    def __init__(
        self,
        *,
        model_name: str | None = None,
        device: str | None = None,
        compute_type: str | None = None,
    ) -> None:
        settings = get_settings()
        self.model_name = model_name or settings.STT_MODEL_NAME
        self.device = resolve_compute_device(device or settings.STT_DEVICE)
        self.compute_type = compute_type or (
            settings.STT_COMPUTE_TYPE if self.device == "cuda" else "int8"
        )
        self._model = None

    def capabilities(self) -> STTAdapterCapabilities:
        installed = importlib.util.find_spec("faster_whisper") is not None
        return STTAdapterCapabilities(
            provider=self.provider_name,
            model_name=self.model_name,
            operational=installed,
            license="MIT",
            requires_hf_token=False,
            supported_languages=list(FASTER_WHISPER_PRIORITY_LANGUAGES),
            notes=(
                "Operational when `faster-whisper` and local/cached CTranslate2 weights are present. "
                "Supports automatic language detection and English/code-mixed speech."
                if installed
                else "Package `faster-whisper` is not installed in the active Python environment."
            ),
        )

    def get_supported_languages(self) -> list[str]:
        return list(FASTER_WHISPER_PRIORITY_LANGUAGES)

    def _is_cuda_runtime_error(self, exc: BaseException) -> bool:
        if self.device != "cuda":
            return False
        msg = str(exc).lower()
        return any(marker in msg for marker in _CUDA_RUNTIME_ERROR_MARKERS)

    def _switch_to_cpu(self, exc: BaseException) -> None:
        logger.warning(
            "FasterWhisper CUDA runtime unavailable (%s). Switching to CPU (int8).",
            exc,
        )
        self.unload()
        self.device = "cpu"
        self.compute_type = "int8"

    def load(self) -> None:
        if self._model is not None:
            return
        if importlib.util.find_spec("faster_whisper") is None:
            raise STTError("`faster-whisper` is not installed in this environment.")
        register_windows_cuda_dll_dirs()
        from faster_whisper import WhisperModel

        try:
            self._model = WhisperModel(
                self.model_name,
                device=self.device,
                compute_type=self.compute_type,
            )
        except Exception as exc:
            if self._is_cuda_runtime_error(exc):
                self._switch_to_cpu(exc)
                self._model = WhisperModel(
                    self.model_name,
                    device=self.device,
                    compute_type=self.compute_type,
                )
            else:
                raise

    def unload(self) -> None:
        if self._model is not None:
            del self._model
            self._model = None
            release_gpu_memory("FasterWhisperSTTService")

    def detect_language(self, audio_path: Path) -> tuple[str, float]:
        self.load()
        assert self._model is not None
        try:
            _, info = self._model.transcribe(str(audio_path), beam_size=1, vad_filter=True)
        except Exception as exc:
            if self._is_cuda_runtime_error(exc):
                self._switch_to_cpu(exc)
                self.load()
                assert self._model is not None
                _, info = self._model.transcribe(str(audio_path), beam_size=1, vad_filter=True)
            else:
                raise
        return str(info.language or "en"), float(info.language_probability or 0.0)

    @staticmethod
    def _segments_from_raw(
        raw_segments: list[object],
        *,
        detected_lang: str,
        offset_sec: float = 0.0,
    ) -> list[TranscriptSegmentDTO]:
        items: list[TranscriptSegmentDTO] = []
        for seg in raw_segments:
            text = (getattr(seg, "text", None) or "").strip()
            if not text:
                continue
            avg_logprob = getattr(seg, "avg_logprob", None)
            confidence = (
                round(min(max(math.exp(float(avg_logprob)), 0.0), 1.0), 4)
                if avg_logprob is not None
                else None
            )
            items.append(
                TranscriptSegmentDTO(
                    start_sec=round(offset_sec + float(seg.start), 3),
                    end_sec=round(offset_sec + float(seg.end), 3),
                    text=text,
                    language=detected_lang,
                    confidence=confidence,
                )
            )
        return items

    def _run_transcribe_call(
        self,
        audio_input: object,
        *,
        language: str | None,
        multilingual: bool,
        vad_filter: bool,
        vad_params: dict | None = None,
    ) -> tuple[list[object], object]:
        kwargs: dict = {
            "language": language,
            "beam_size": 5,
            "condition_on_previous_text": False,
            "repetition_penalty": 1.08,
            "no_speech_threshold": 0.6,
            "vad_filter": vad_filter,
        }
        if multilingual:
            kwargs["multilingual"] = True
        if vad_filter and vad_params:
            kwargs["vad_parameters"] = vad_params

        try:
            raw_iter, info = self._model.transcribe(audio_input, **kwargs)
            return list(raw_iter), info
        except Exception as exc:
            if self._is_cuda_runtime_error(exc):
                self._switch_to_cpu(exc)
                self.load()
                assert self._model is not None
                raw_iter, info = self._model.transcribe(audio_input, **kwargs)
                return list(raw_iter), info
            raise

    @staticmethod
    def _group_speech_blocks(
        speech_ts: list[dict],
        *,
        sr: int = 16000,
        max_block_sec: float = 18.0,
        join_gap_sec: float = 0.35,
    ) -> list[tuple[int, int]]:
        """Group VAD intervals separated by brief intra-utterance pauses (<0.35s) up to 18s."""
        if not speech_ts:
            return []
        blocks: list[list[int]] = [[int(speech_ts[0]["start"]), int(speech_ts[0]["end"])]]
        max_samples = int(max_block_sec * sr)
        join_samples = int(join_gap_sec * sr)
        for item in speech_ts[1:]:
            st = int(item["start"])
            en = int(item["end"])
            prev_st, prev_en = blocks[-1]
            if (st - prev_en) <= join_samples and (en - prev_st) <= max_samples:
                blocks[-1][1] = en
            else:
                blocks.append([st, en])
        return [(b[0], b[1]) for b in blocks]

    def _detect_priority_language(self, clip: object) -> tuple[str, float]:
        """Detect language restricted strictly to supported priority languages."""
        allowed = set(FASTER_WHISPER_PRIORITY_LANGUAGES)
        try:
            det_lang, det_prob, all_probs = self._model.detect_language(clip)
        except Exception:
            _, info = self._model.transcribe(clip, beam_size=1, vad_filter=False)
            det_lang = str(getattr(info, "language", "en") or "en")
            det_prob = float(getattr(info, "language_probability", 0.0) or 0.0)
            all_probs = getattr(info, "all_language_probs", None) or [(det_lang, det_prob)]

        if all_probs:
            filtered = [(code, float(prob)) for code, prob in all_probs if code in allowed]
            if filtered:
                best_code, best_prob = max(filtered, key=lambda kv: kv[1])
                return best_code, best_prob
        if det_lang in allowed:
            return str(det_lang), float(det_prob or 0.0)
        return "en", float(det_prob or 0.0)

    def transcribe(
        self,
        audio_path: Path,
        *,
        language: str | None = None,
    ) -> TranscriptionResult:
        self.load()
        assert self._model is not None
        lang_arg = None if (not language or language == "auto") else language
        vad_params = {
            "min_silence_duration_ms": 450,
            "speech_pad_ms": 200,
            "min_speech_duration_ms": 250,
        }

        # For automatic / multilingual meetings, run VAD and detect language per coherent
        # speech block constrained to priority languages so non-English turns are never
        # hijacked by unrelated languages (e.g. id, fi, es).
        if lang_arg is None and type(self._model).__name__ == "WhisperModel":
            try:
                from faster_whisper.audio import decode_audio
                from faster_whisper.vad import VadOptions, get_speech_timestamps

                audio_16k = decode_audio(str(audio_path), sampling_rate=16000)
                speech_ts = get_speech_timestamps(
                    audio_16k,
                    VadOptions(
                        min_silence_duration_ms=450,
                        speech_pad_ms=200,
                        min_speech_duration_ms=250,
                        max_speech_duration_s=18.0,
                    ),
                )
                blocks = self._group_speech_blocks(speech_ts)
                if blocks:
                    segments: list[TranscriptSegmentDTO] = []
                    lang_counts: dict[str, int] = {}
                    lang_probs: list[float] = []
                    for st_sample, en_sample in blocks:
                        clip = audio_16k[st_sample:en_sample]
                        blk_lang, blk_prob = self._detect_priority_language(clip)
                        raw_segs, _ = self._run_transcribe_call(
                            clip,
                            language=blk_lang,
                            multilingual=False,
                            vad_filter=False,
                        )
                        blk_items = self._segments_from_raw(
                            raw_segs,
                            detected_lang=blk_lang,
                            offset_sec=st_sample / 16000.0,
                        )
                        if blk_items:
                            segments.extend(blk_items)
                            lang_counts[blk_lang] = lang_counts.get(blk_lang, 0) + len(blk_items)
                            lang_probs.append(float(blk_prob))

                    ordered_langs = [
                        k for k, _ in sorted(lang_counts.items(), key=lambda kv: -kv[1]) if k != "unknown"
                    ]
                    summary_lang = ", ".join(ordered_langs)[:32] if ordered_langs else "unknown"
                    avg_prob = round(sum(lang_probs) / len(lang_probs), 4) if lang_probs else None
                    return TranscriptionResult(
                        language=summary_lang,
                        language_confidence=avg_prob,
                        segments=segments,
                        provider=self.provider_name,
                        model_name=self.model_name,
                    )
            except Exception as exc:
                logger.warning("Per-block multilingual VAD pass skipped (%s); using whole-file mode.", exc)

        raw_segments, info = self._run_transcribe_call(
            str(audio_path),
            language=lang_arg,
            multilingual=(lang_arg is None),
            vad_filter=True,
            vad_params=vad_params,
        )
        detected_lang = str(getattr(info, "language", None) or lang_arg or "unknown")
        lang_prob = getattr(info, "language_probability", None)
        segments = self._segments_from_raw(raw_segments, detected_lang=detected_lang)

        return TranscriptionResult(
            language=detected_lang,
            language_confidence=float(lang_prob) if lang_prob is not None else None,
            segments=segments,
            provider=self.provider_name,
            model_name=self.model_name,
        )
