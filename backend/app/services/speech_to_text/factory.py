"""STT adapter registry and clear capability/language fallback resolution."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from app.core.config import get_settings
from app.services.recording.audio_processor import AudioChunk
from app.services.speech_to_text.base import (
    STTAdapterCapabilities,
    STTError,
    STTService,
    TranscriptSegmentDTO,
    TranscriptionResult,
)
from app.services.speech_to_text.faster_whisper_adapter import FasterWhisperSTTService
from app.services.speech_to_text.indic_conformer_adapter import IndicConformerSTTService
from app.services.speech_to_text.sravaani_adapter import SraVaaniSTTService

ADAPTER_BUILDERS: dict[str, Callable[[], STTService]] = {
    "faster_whisper": FasterWhisperSTTService,
    "indic_conformer": IndicConformerSTTService,
    "sravaani": SraVaaniSTTService,
}


def list_stt_capabilities() -> list[STTAdapterCapabilities]:
    """Return honest operational status and supported languages for every STT adapter."""
    return [builder().capabilities() for builder in ADAPTER_BUILDERS.values()]


def select_stt_service(
    *,
    preferred_provider: str | None = None,
    requested_language: str | None = None,
) -> tuple[STTService, bool, list[str]]:
    """Select an operational STT adapter, falling back to FasterWhisper when needed."""
    settings = get_settings()
    provider = preferred_provider or settings.STT_PROVIDER
    lang = (requested_language or "auto").strip().lower()
    warnings: list[str] = []

    if provider not in ADAPTER_BUILDERS:
        warnings.append(f"Unknown STT provider '{provider}'; falling back to 'faster_whisper'.")
        provider = "faster_whisper"

    primary = ADAPTER_BUILDERS[provider]()
    caps = primary.capabilities()

    needs_fallback = False
    if not caps.operational:
        needs_fallback = True
        warnings.append(f"Primary STT '{provider}' is not operational ({caps.notes}).")
    elif lang == "auto" and provider == "indic_conformer":
        needs_fallback = True
        warnings.append(
            f"'{provider}' requires an explicit language; falling back to 'faster_whisper' for auto-detection."
        )
    elif lang != "auto" and lang not in caps.supported_languages:
        needs_fallback = True
        warnings.append(
            f"'{provider}' does not support language '{lang}'; falling back to 'faster_whisper'."
        )

    if needs_fallback and provider != "faster_whisper":
        fallback = ADAPTER_BUILDERS["faster_whisper"]()
        fb_caps = fallback.capabilities()
        if fb_caps.operational and (lang == "auto" or lang in fb_caps.supported_languages):
            return fallback, True, warnings
        raise STTError(" ".join(warnings + [f"Fallback 'faster_whisper' is also unavailable ({fb_caps.notes})."]))

    if not caps.operational:
        raise STTError(f"STT provider '{provider}' is not operational: {caps.notes}")

    return primary, False, warnings


def _summarize_languages(segments: list[TranscriptSegmentDTO], fallback: str = "unknown") -> str:
    char_counts: dict[str, int] = {}
    for seg in segments:
        lang = (seg.language or "").strip().lower()
        if lang and lang != "unknown":
            chars = len("".join(seg.text.split()))
            char_counts[lang] = char_counts.get(lang, 0) + max(1, chars)
    if not char_counts:
        return fallback
    total_chars = sum(char_counts.values())
    ordered = [k for k, _ in sorted(char_counts.items(), key=lambda kv: -kv[1])]
    significant = [k for k in ordered if k == ordered[0] or (char_counts[k] / max(1, total_chars)) >= 0.05]
    return ", ".join(significant)[:32]


def transcribe_chunks_with_service(
    service: STTService,
    chunks: list[AudioChunk],
    *,
    language: str | None = None,
    speaker_label: str = "UNKNOWN",
    fallback_used: bool = False,
    warnings: list[str] | None = None,
) -> TranscriptionResult:
    """Transcribe ordered audio chunks, merge global timestamps, and always unload model."""
    all_segments: list[TranscriptSegmentDTO] = []
    detected_lang = language if (language and language != "auto") else "unknown"
    lang_conf: float | None = None
    all_warnings = list(warnings or [])

    try:
        service.load()
        for chunk in chunks:
            res = service.transcribe_chunk(
                chunk.file_path,
                start_offset_sec=chunk.start_offset_sec,
                language=language,
            )
            if detected_lang == "unknown" and res.language != "unknown":
                detected_lang = res.language
                lang_conf = res.language_confidence
            for seg in res.segments:
                all_segments.append(
                    TranscriptSegmentDTO(
                        start_sec=seg.start_sec,
                        end_sec=seg.end_sec,
                        text=seg.text,
                        language=seg.language,
                        confidence=seg.confidence,
                        speaker_label=speaker_label,
                    )
                )
    finally:
        service.unload()

    final_lang = detected_lang if (language and language != "auto") else _summarize_languages(all_segments, detected_lang)

    return TranscriptionResult(
        language=final_lang,
        language_confidence=lang_conf,
        segments=all_segments,
        provider=service.provider_name,
        model_name=getattr(service, "model_name", service.provider_name),
        fallback_used=fallback_used,
        warnings=all_warnings,
    )


def transcribe_hybrid_multilingual(
    chunks: list[AudioChunk],
    normalized_wav: Path,
    *,
    speaker_label: str = "UNKNOWN",
    warnings: list[str] | None = None,
) -> TranscriptionResult:
    """Two-pass serialized 16 GB VRAM multilingual STT:
    Pass 1 (SraVaani-1.0) transcribes Indian & code-mixed speech cleanly in native script.
    Pass 2 (FasterWhisper) refines pure-English segments with punctuation and capitalization.
    """
    import wave
    import numpy as np

    sravaani = SraVaaniSTTService()
    fw = FasterWhisperSTTService()

    # Pass 1: SraVaani-1.0 (loaded -> all chunks -> unloaded before FasterWhisper loads)
    sravaani_res = transcribe_chunks_with_service(
        sravaani,
        chunks,
        language="auto",
        speaker_label=speaker_label,
        fallback_used=False,
        warnings=warnings,
    )
    final_segments = list(sravaani_res.segments)

    # Compute dominant language character shares so Pass 2 refines pure English turns AND
    # tiny outlier-script blips (like 1-word "ओके"/"ഓക്കെ") when FasterWhisper confirms English.
    char_by_lang: dict[str, int] = {}
    for s in final_segments:
        char_by_lang[s.language] = char_by_lang.get(s.language, 0) + len("".join(s.text.split()))
    total_chars = max(1, sum(char_by_lang.values()))
    dominant_langs = {
        lang
        for lang, cnt in char_by_lang.items()
        if (cnt / total_chars) >= 0.05
    }

    refine_indices = [
        i
        for i, s in enumerate(final_segments)
        if (s.end_sec - s.start_sec) >= 0.4
        and (s.language == "en" or (s.language not in dominant_langs and len(s.text.strip()) <= 30))
    ]
    if refine_indices and fw.capabilities().operational and normalized_wav.is_file():
        try:
            with wave.open(str(normalized_wav), "rb") as wf:
                sr = wf.getframerate()
                pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
            audio_f32 = pcm.astype(np.float32) / 32768.0
            fw.load()
            replacements: dict[int, list[TranscriptSegmentDTO]] = {}
            for idx in refine_indices:
                seg = final_segments[idx]
                st = max(0, int(seg.start_sec * sr))
                en = min(len(audio_f32), int(seg.end_sec * sr))
                clip = audio_f32[st:en]
                if len(clip) < int(0.4 * sr):
                    continue
                det_lang, det_prob = fw._detect_priority_language(clip)
                if det_lang == "en" and det_prob >= 0.65:
                    raw_segs, _ = fw._run_transcribe_call(
                        clip,
                        language="en",
                        multilingual=False,
                        vad_filter=False,
                    )
                    refined = fw._segments_from_raw(
                        raw_segs,
                        detected_lang="en",
                        offset_sec=seg.start_sec,
                    )
                    clamped = []
                    for r in refined:
                        r_st = round(max(seg.start_sec, min(seg.end_sec, r.start_sec)), 3)
                        r_en = round(min(seg.end_sec, max(r_st + 0.05, r.end_sec)), 3)
                        clamped.append(
                            TranscriptSegmentDTO(
                                start_sec=r_st,
                                end_sec=r_en,
                                text=r.text,
                                language="en",
                                confidence=r.confidence,
                                speaker_label=speaker_label,
                            )
                        )
                    if clamped:
                        replacements[idx] = clamped
            if replacements:
                rebuilt: list[TranscriptSegmentDTO] = []
                for idx, seg in enumerate(final_segments):
                    rebuilt.extend(replacements.get(idx, [seg]))
                final_segments = rebuilt
        finally:
            fw.unload()

    detected_summary = _summarize_languages(final_segments, sravaani_res.language)
    return TranscriptionResult(
        language=detected_summary,
        language_confidence=None,
        segments=final_segments,
        provider="sravaani+faster_whisper",
        model_name=f"{sravaani.model_name} + {fw.model_name}",
        fallback_used=False,
        warnings=list(warnings or []),
    )
