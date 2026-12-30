"""Celery background tasks for FFmpeg preprocessing, STT, diarization, translation, summarization, and retention."""

from __future__ import annotations

import logging
from collections import defaultdict
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import write_audit_log
from app.core.config import get_settings
from app.database.base import utcnow
from app.database.session import SessionLocal
from app.models.interview import ExitInterview
from app.models.nlp import TranscriptSegment, TranscriptionJob, Translation
from app.services.diarization.speaker_mapper import (
    PyannoteDiarizer,
    VoiceEmbeddingDiarizer,
    assign_speakers_from_turns,
    merge_consecutive_speaker_segments,
)
from app.services.recording.audio_processor import (
    AudioChunk,
    AudioProcessingError,
    FFmpegAudioProcessor,
)
from app.services.recording.storage_manager import (
    StorageSecurityError,
    compute_file_sha256,
    purge_expired_recordings,
    resolve_safe_recording_path,
)
from app.services.speech_to_text.base import STTError, STTService, TranscriptSegmentDTO
from app.services.speech_to_text.factory import (
    select_stt_service,
    transcribe_chunks_with_service,
    transcribe_hybrid_multilingual,
)
from app.services.speech_to_text.faster_whisper_adapter import FasterWhisperSTTService
from app.services.speech_to_text.sravaani_adapter import SraVaaniSTTService
from app.services.summarization.ollama_summarizer import OllamaSummarizer
from app.services.translation.indictrans2_service import IndicTrans2Service, TranslationError
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def run_audio_preprocessing_pipeline(
    db: Session,
    interview_id: int,
    *,
    audio_processor: FFmpegAudioProcessor | None = None,
    task_id: str | None = None,
) -> dict:
    """Validate, normalize (16 kHz mono WAV), and chunk uploaded interview audio."""
    settings = get_settings()
    processor = audio_processor or FFmpegAudioProcessor()

    interview = db.scalar(
        select(ExitInterview)
        .options(
            joinedload(ExitInterview.employee),
            joinedload(ExitInterview.recordings),
        )
        .where(ExitInterview.id == interview_id, ExitInterview.deleted_at.is_(None))
    )
    if interview is None:
        return {"status": "skipped", "reason": "interview_not_found"}

    ready_recordings = [
        r for r in interview.recordings if r.deleted_at is None and r.status == "Ready"
    ]
    if not ready_recordings:
        raise ValueError("No uploaded audio file ready for processing.")

    interview.status = "Processing"
    interview.employee.interview_status = "Processing"
    db.commit()

    processed_tracks: list[dict] = []
    for rec in ready_recordings:
        job = TranscriptionJob(
            interview_id=interview.id,
            recording_id=rec.id,
            stt_provider=settings.STT_PROVIDER,
            model_name=settings.STT_MODEL_NAME,
            requested_language=interview.preferred_language or "auto",
            status="Preprocessing",
            celery_task_id=task_id,
            attempt_count=1,
            started_at=utcnow(),
        )
        db.add(job)
        db.flush()

        try:
            safe_source = resolve_safe_recording_path(rec.file_path)
            meta = processor.probe_audio(safe_source)
            rec.duration_seconds = meta.duration_seconds
            rec.sample_rate = meta.sample_rate
            rec.file_size_bytes = meta.file_size_bytes
            rec.checksum_sha256 = compute_file_sha256(safe_source)

            work_dir = safe_source.parent / "processed" / f"rec_{rec.id}"
            normalized_wav = work_dir / f"{safe_source.stem}_16k_mono.wav"
            processor.normalize_to_wav(safe_source, normalized_wav, sample_rate=16000, channels=1)

            chunks = processor.split_audio_chunks(
                normalized_wav,
                work_dir / "chunks",
                duration_seconds=meta.duration_seconds,
                chunk_seconds=settings.AUDIO_CHUNK_SECONDS,
            )

            rec.status = "Preprocessed"
            job.status = "Preprocessed"
            job.completed_at = utcnow()
            processed_tracks.append(
                {
                    "recording_id": rec.id,
                    "job_id": job.id,
                    "normalized_wav": str(normalized_wav),
                    "duration_seconds": meta.duration_seconds,
                    "chunk_count": len(chunks),
                    "chunks": [
                        {
                            "index": c.index,
                            "path": str(c.file_path),
                            "start_offset_sec": c.start_offset_sec,
                            "end_offset_sec": c.end_offset_sec,
                            "duration_sec": c.duration_sec,
                        }
                        for c in chunks
                    ],
                }
            )
        except (AudioProcessingError, StorageSecurityError, OSError) as exc:
            rec.status = "Failed"
            job.status = "Failed"
            job.error_message = str(exc)
            job.completed_at = utcnow()
            interview.status = "Failed"
            interview.employee.interview_status = "Failed"
            write_audit_log(
                db,
                action="pipeline.audio_failed",
                resource_type="exit_interview",
                resource_id=interview.id,
                details={"recording_id": rec.id, "error": str(exc)},
            )
            db.commit()
            return {
                "status": "Failed",
                "interview_id": interview.id,
                "error": str(exc),
            }

    write_audit_log(
        db,
        action="pipeline.audio_preprocessed",
        resource_type="exit_interview",
        resource_id=interview.id,
        details={"tracks": len(processed_tracks)},
    )
    db.commit()

    return {
        "status": "Preprocessed",
        "interview_id": interview.id,
        "tracks": processed_tracks,
    }


def translate_interview_segments(
    db: Session,
    interview: ExitInterview,
    *,
    translator: IndicTrans2Service | None = None,
    source_language_override: str | None = None,
) -> dict:
    """Translate non-English transcript segments to English while keeping originals untouched."""
    settings = get_settings()
    service = translator or IndicTrans2Service()

    segments = db.scalars(
        select(TranscriptSegment)
        .where(TranscriptSegment.interview_id == interview.id)
        .order_by(TranscriptSegment.start_time_sec.asc(), TranscriptSegment.segment_index.asc())
    ).all()
    if not segments:
        return {"status": "skipped", "translated_count": 0}

    grouped: dict[str, list[TranscriptSegment]] = defaultdict(list)
    for seg in segments:
        lang = (source_language_override or seg.original_language or "unknown").strip().lower()
        if lang in {"en", "unknown"}:
            continue
        grouped[lang].append(seg)

    if not grouped:
        return {"status": "skipped", "translated_count": 0, "reason": "no_non_english_segments"}

    translated_count = 0
    errors: list[str] = []

    for src_lang, segs in grouped.items():
        if not service.supports_source_language(src_lang):
            errors.append(f"Unsupported translation source language '{src_lang}'.")
            continue
        try:
            outputs = service.translate_batch(
                [s.original_text for s in segs],
                source_language=src_lang,
                target_language="en",
            )
            db.execute(
                delete(Translation).where(
                    Translation.segment_id.in_([s.id for s in segs])
                )
            )
            for seg, translated_text in zip(segs, outputs):
                db.add(
                    Translation(
                        interview_id=interview.id,
                        segment_id=seg.id,
                        source_language=src_lang,
                        target_language="en",
                        translated_text=translated_text,
                        model_name=service.model_name or settings.INDICTRANS2_MODEL,
                        status="Completed",
                    )
                )
                translated_count += 1
        except (TranslationError, Exception) as exc:
            logger.warning("Translation failed for language '%s' (retaining original transcript): %s", src_lang, exc)
            errors.append(str(exc))

    db.commit()
    return {
        "status": "Completed" if translated_count and not errors else ("Partial" if translated_count else "Failed"),
        "translated_count": translated_count,
        "errors": errors,
    }


def run_interview_ai_pipeline(
    db: Session,
    interview_id: int,
    *,
    audio_processor: FFmpegAudioProcessor | None = None,
    stt_service: STTService | None = None,
    diarizer: PyannoteDiarizer | None = None,
    translator: IndicTrans2Service | None = None,
    summarizer: OllamaSummarizer | None = None,
    enable_summarization: bool = False,
    task_id: str | None = None,
) -> dict:
    """Execute the serialized 16 GB VRAM pipeline: FFmpeg -> STT -> Diarize -> Translate -> Qwen3."""
    settings = get_settings()
    prep = run_audio_preprocessing_pipeline(
        db,
        interview_id,
        audio_processor=audio_processor,
        task_id=task_id,
    )
    if prep.get("status") != "Preprocessed":
        return prep

    interview = db.scalar(
        select(ExitInterview)
        .options(joinedload(ExitInterview.employee))
        .where(ExitInterview.id == interview_id, ExitInterview.deleted_at.is_(None))
    )
    assert interview is not None

    try:
        use_hybrid_auto = (
            stt_service is None
            and (interview.preferred_language or "auto").strip().lower() == "auto"
            and settings.STT_PROVIDER in {"faster_whisper", "sravaani", "hybrid"}
            and SraVaaniSTTService().capabilities().operational
            and FasterWhisperSTTService().capabilities().operational
        )
        if stt_service is not None:
            active_stt, fallback_used, stt_warnings = stt_service, False, []
            provider_used = active_stt.provider_name
        elif use_hybrid_auto:
            active_stt, fallback_used, stt_warnings = None, False, []
            provider_used = "sravaani+faster_whisper"
        else:
            active_stt, fallback_used, stt_warnings = select_stt_service(
                preferred_provider=settings.STT_PROVIDER,
                requested_language=interview.preferred_language,
            )
            provider_used = active_stt.provider_name

        collected_segments: list[TranscriptSegmentDTO] = []
        detected_language = interview.preferred_language or "unknown"
        primary_job_id: int | None = None

        for track in prep["tracks"]:
            primary_job_id = track["job_id"]
            job = db.get(TranscriptionJob, track["job_id"])
            chunks = [
                AudioChunk(
                    index=c["index"],
                    file_path=Path(c["path"]),
                    start_offset_sec=c["start_offset_sec"],
                    end_offset_sec=c["end_offset_sec"],
                    duration_sec=c["duration_sec"],
                )
                for c in track["chunks"]
            ]

            if use_hybrid_auto:
                res = transcribe_hybrid_multilingual(
                    chunks,
                    Path(track["normalized_wav"]),
                    speaker_label="UNKNOWN",
                    warnings=stt_warnings,
                )
            else:
                assert active_stt is not None
                res = transcribe_chunks_with_service(
                    active_stt,
                    chunks,
                    language=interview.preferred_language,
                    speaker_label="UNKNOWN",
                    fallback_used=fallback_used,
                    warnings=stt_warnings,
                )
            if res.language and res.language != "unknown":
                detected_language = res.language

            active_diarizer = diarizer or PyannoteDiarizer()
            turns = active_diarizer.diarize(Path(track["normalized_wav"]))
            if turns:
                track_segments = assign_speakers_from_turns(res.segments, turns)
            else:
                voice_diarizer = VoiceEmbeddingDiarizer()
                track_segments = voice_diarizer.diarize_segments(
                    Path(track["normalized_wav"]),
                    res.segments,
                )
            track_segments = merge_consecutive_speaker_segments(track_segments)

            collected_segments.extend(track_segments)
            if job is not None:
                job.stt_provider = res.provider
                job.model_name = res.model_name
                job.detected_language = res.language
                job.status = "Completed"
                job.completed_at = utcnow()

        merged = sorted(collected_segments, key=lambda s: (s.start_sec, s.end_sec))

        db.execute(delete(TranscriptSegment).where(TranscriptSegment.interview_id == interview.id))
        db.flush()

        for idx, seg in enumerate(merged):
            db.add(
                TranscriptSegment(
                    interview_id=interview.id,
                    job_id=primary_job_id,
                    segment_index=idx,
                    speaker_label=seg.speaker_label,
                    start_time_sec=seg.start_sec,
                    end_time_sec=seg.end_sec,
                    original_language=seg.language,
                    original_text=seg.text,
                    confidence=seg.confidence,
                    is_edited=False,
                )
            )
        db.flush()

        translation_result: dict = {"status": "skipped", "translated_count": 0}
        if interview.translate_to_english and settings.TRANSLATION_ENABLED:
            translation_result = translate_interview_segments(
                db,
                interview,
                translator=translator,
            )

        summary_status = "skipped"
        if (enable_summarization or summarizer is not None) and merged:
            from app.api.reports import run_interview_summarization

            try:
                ai_sum = run_interview_summarization(
                    db,
                    interview,
                    summarizer=summarizer or OllamaSummarizer(),
                )
                summary_status = ai_sum.status
            except Exception as sum_exc:
                summary_status = f"Failed: {sum_exc}"

        interview.status = "Processed"
        interview.processed_at = utcnow()
        interview.employee.interview_status = "Processed"
        write_audit_log(
            db,
            action="pipeline.transcribed",
            resource_type="exit_interview",
            resource_id=interview.id,
            details={
                "segments": len(merged),
                "detected_language": detected_language,
                "provider": provider_used,
                "fallback_used": fallback_used,
                "translation": translation_result,
                "summary_status": summary_status,
            },
        )
        db.commit()
        return {
            "status": "Processed",
            "interview_id": interview.id,
            "detected_language": detected_language,
            "segment_count": len(merged),
            "translation": translation_result,
            "summary_status": summary_status,
        }
    except (STTError, Exception) as exc:
        logger.exception("AI pipeline failed for interview_id=%s", interview_id)
        interview.status = "Failed"
        interview.employee.interview_status = "Failed"
        for track in prep.get("tracks", []):
            job = db.get(TranscriptionJob, track["job_id"])
            if job is not None:
                job.status = "Failed"
                job.error_message = str(exc)
                job.completed_at = utcnow()
        write_audit_log(
            db,
            action="pipeline.transcription_failed",
            resource_type="exit_interview",
            resource_id=interview.id,
            details={"error": str(exc)},
        )
        db.commit()
        return {"status": "Failed", "interview_id": interview.id, "error": str(exc)}


@celery_app.task(
    bind=True,
    name="app.workers.tasks.process_interview_recording_task",
    max_retries=3,
    default_retry_delay=30,
)
def process_interview_recording_task(self, interview_id: int) -> dict:
    """Celery task executed on the single-concurrency `gpu_pipeline` queue."""
    with SessionLocal() as db:
        try:
            return run_interview_ai_pipeline(
                db,
                interview_id,
                enable_summarization=True,
                task_id=getattr(self.request, "id", None),
            )
        except ValueError as exc:
            return {"status": "rejected", "error": str(exc)}
        except Exception as exc:
            raise self.retry(exc=exc)


@celery_app.task(name="app.workers.tasks.cleanup_expired_recordings_task")
def cleanup_expired_recordings_task() -> dict[str, int]:
    """Periodic maintenance task enforcing configurable recording retention policy."""
    with SessionLocal() as db:
        purged = purge_expired_recordings(db)
        return {"purged_recordings": purged}
