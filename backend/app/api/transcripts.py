"""Transcription, speaker editing, STT capabilities, and IndicTrans2 translation APIs."""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip, require_roles, write_audit_log
from app.api.interviews import resolve_interview_or_404
from app.database.session import get_db
from app.models.nlp import TranscriptSegment, TranscriptionJob, Translation
from app.models.user import User
from app.schemas.transcript import (
    SpeakerAssignRequest,
    STTCapabilityOut,
    TranscriptResponse,
    TranscriptSegmentOut,
    TranscriptSegmentUpdate,
    TranslateRequest,
    TranslationItemOut,
    TranslationResponse,
)
from app.services.diarization.speaker_mapper import format_transcript_text
from app.services.speech_to_text.base import TranscriptSegmentDTO
from app.services.speech_to_text.factory import list_stt_capabilities
from app.services.translation.indictrans2_service import IndicTrans2Service
from app.workers.tasks import translate_interview_segments

router = APIRouter(tags=["Transcription & Translation"])


def get_translator_service() -> IndicTrans2Service:
    """Dependency returning IndicTrans2Service (overridable in tests)."""
    return IndicTrans2Service()


@router.get("/stt/capabilities", response_model=list[STTCapabilityOut])
def stt_capabilities(
    _: User = Depends(require_roles("admin", "hr", "interviewer")),
) -> list[STTCapabilityOut]:
    """Report operational status, license, and supported languages for each STT adapter."""
    return [STTCapabilityOut(**asdict(c)) for c in list_stt_capabilities()]


@router.get("/interviews/{interview_ref}/transcript", response_model=TranscriptResponse)
def get_interview_transcript(
    interview_ref: str,
    speaker: str | None = Query(default=None, max_length=32),
    search: str | None = Query(default=None, max_length=120),
    current_user: User = Depends(require_roles("admin", "hr", "interviewer")),
    db: Session = Depends(get_db),
) -> TranscriptResponse:
    """Retrieve speaker-attributed transcript segments and optional English translations."""
    interview = resolve_interview_or_404(db, interview_ref)
    if current_user.role.name == "interviewer" and interview.interviewer_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    segments = db.scalars(
        select(TranscriptSegment)
        .where(TranscriptSegment.interview_id == interview.id)
        .order_by(TranscriptSegment.start_time_sec.asc(), TranscriptSegment.segment_index.asc())
    ).all()

    translations = db.scalars(
        select(Translation).where(Translation.interview_id == interview.id)
    ).all()
    trans_by_seg = {
        t.segment_id: (t.edited_translated_text or t.translated_text) for t in translations
    }

    job = db.scalar(
        select(TranscriptionJob)
        .where(TranscriptionJob.interview_id == interview.id)
        .order_by(TranscriptionJob.id.desc())
    )

    filtered: list[TranscriptSegment] = []
    search_lower = search.strip().lower() if search and search.strip() else None
    for seg in segments:
        if speaker and seg.speaker_label.upper() != speaker.strip().upper():
            continue
        display_text = seg.edited_text or seg.original_text
        translated = trans_by_seg.get(seg.id, "")
        if search_lower and (
            search_lower not in display_text.lower()
            and search_lower not in seg.original_text.lower()
            and search_lower not in translated.lower()
        ):
            continue
        filtered.append(seg)

    dtos = [
        TranscriptSegmentDTO(
            start_sec=s.start_time_sec,
            end_sec=s.end_time_sec,
            text=s.edited_text or s.original_text,
            language=s.original_language,
            confidence=s.confidence,
            speaker_label=s.speaker_label,
        )
        for s in filtered
    ]

    return TranscriptResponse(
        interview_id=interview.id,
        interview_code=interview.interview_code,
        interview_status=interview.status,
        detected_language=job.detected_language if job else None,
        stt_provider=job.stt_provider if job else None,
        model_name=job.model_name if job else None,
        formatted_transcript=format_transcript_text(dtos),
        segments=[
            TranscriptSegmentOut(
                id=s.id,
                interview_id=s.interview_id,
                segment_index=s.segment_index,
                speaker_label=s.speaker_label,
                start_time_sec=s.start_time_sec,
                end_time_sec=s.end_time_sec,
                original_language=s.original_language,
                original_text=s.original_text,
                edited_text=s.edited_text,
                display_text=s.edited_text or s.original_text,
                translated_text=trans_by_seg.get(s.id),
                confidence=s.confidence,
                is_edited=s.is_edited,
                updated_at=s.updated_at,
            )
            for s in filtered
        ],
    )


@router.put("/transcripts/{segment_id}", response_model=TranscriptSegmentOut)
def update_transcript_segment(
    segment_id: int,
    payload: TranscriptSegmentUpdate,
    request: Request,
    current_user: User = Depends(require_roles("admin", "hr")),
    db: Session = Depends(get_db),
) -> TranscriptSegmentOut:
    """Allow HR to edit transcript wording or speaker label while keeping original_text intact."""
    segment = db.get(TranscriptSegment, segment_id)
    if segment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transcript segment not found.")

    if payload.edited_text is not None:
        segment.edited_text = payload.edited_text.strip()
        segment.is_edited = True
        segment.edited_by_user_id = current_user.id
    if payload.speaker_label is not None:
        segment.speaker_label = payload.speaker_label
        segment.is_edited = True
        segment.edited_by_user_id = current_user.id

    trans = db.scalar(select(Translation).where(Translation.segment_id == segment.id))

    write_audit_log(
        db,
        action="transcript.edit_segment",
        resource_type="transcript_segment",
        resource_id=segment.id,
        actor=current_user,
        details={"interview_id": segment.interview_id, "speaker_label": segment.speaker_label},
        ip_address=get_client_ip(request),
    )
    db.commit()
    db.refresh(segment)

    return TranscriptSegmentOut(
        id=segment.id,
        interview_id=segment.interview_id,
        segment_index=segment.segment_index,
        speaker_label=segment.speaker_label,
        start_time_sec=segment.start_time_sec,
        end_time_sec=segment.end_time_sec,
        original_language=segment.original_language,
        original_text=segment.original_text,
        edited_text=segment.edited_text,
        display_text=segment.edited_text or segment.original_text,
        translated_text=(trans.edited_translated_text or trans.translated_text) if trans else None,
        confidence=segment.confidence,
        is_edited=segment.is_edited,
        updated_at=segment.updated_at,
    )


@router.post("/interviews/{interview_ref}/translate")
def translate_interview(
    interview_ref: str,
    payload: TranslateRequest,
    request: Request,
    current_user: User = Depends(require_roles("admin", "hr")),
    db: Session = Depends(get_db),
    translator: IndicTrans2Service = Depends(get_translator_service),
) -> dict:
    """Translate original transcript segments to English via IndicTrans2 without altering originals."""
    interview = resolve_interview_or_404(db, interview_ref)
    result = translate_interview_segments(
        db,
        interview,
        translator=translator,
        source_language_override=payload.source_language,
    )

    write_audit_log(
        db,
        action="transcript.translate",
        resource_type="exit_interview",
        resource_id=interview.id,
        actor=current_user,
        details=result,
        ip_address=get_client_ip(request),
    )
    db.commit()

    if result.get("status") == "Failed":
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="; ".join(result.get("errors") or ["Translation failed. Original transcript preserved."]),
        )
    return {"interview_code": interview.interview_code, **result}


@router.get("/interviews/{interview_ref}/translation", response_model=TranslationResponse)
def get_interview_translation(
    interview_ref: str,
    current_user: User = Depends(require_roles("admin", "hr", "interviewer")),
    db: Session = Depends(get_db),
) -> TranslationResponse:
    """Return original transcript paired with stored English translations."""
    interview = resolve_interview_or_404(db, interview_ref)
    if current_user.role.name == "interviewer" and interview.interviewer_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    rows = db.execute(
        select(Translation, TranscriptSegment)
        .join(TranscriptSegment, Translation.segment_id == TranscriptSegment.id)
        .where(Translation.interview_id == interview.id)
        .order_by(TranscriptSegment.start_time_sec.asc(), TranscriptSegment.segment_index.asc())
    ).all()

    return TranslationResponse(
        interview_id=interview.id,
        interview_code=interview.interview_code,
        items=[
            TranslationItemOut(
                id=t.id,
                segment_id=t.segment_id,
                speaker_label=seg.speaker_label,
                start_time_sec=seg.start_time_sec,
                end_time_sec=seg.end_time_sec,
                source_language=t.source_language,
                target_language=t.target_language,
                original_text=seg.original_text,
                translated_text=t.translated_text,
                edited_translated_text=t.edited_translated_text,
                model_name=t.model_name,
                status=t.status,
            )
            for t, seg in rows
        ],
    )


@router.post("/interviews/{interview_ref}/speakers/assign")
def assign_interview_speaker_roles(
    interview_ref: str,
    payload: SpeakerAssignRequest,
    request: Request,
    current_user: User = Depends(require_roles("admin", "hr")),
    db: Session = Depends(get_db),
) -> dict:
    """Bulk-map detected voice labels (e.g. SPEAKER_00 -> HR, SPEAKER_01 -> EMPLOYEE)."""
    interview = resolve_interview_or_404(db, interview_ref)
    segments = db.scalars(
        select(TranscriptSegment).where(TranscriptSegment.interview_id == interview.id)
    ).all()
    if not segments:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No transcript segments found.")

    updated_count = 0
    for seg in segments:
        target = payload.mapping.get(seg.speaker_label.upper())
        if target and target != seg.speaker_label:
            seg.speaker_label = target
            seg.is_edited = True
            seg.edited_by_user_id = current_user.id
            updated_count += 1

    write_audit_log(
        db,
        action="transcript.assign_speakers",
        resource_type="exit_interview",
        resource_id=interview.id,
        actor=current_user,
        details={"mapping": payload.mapping, "updated_count": updated_count},
        ip_address=get_client_ip(request),
    )
    db.commit()
    return {
        "interview_code": interview.interview_code,
        "updated_count": updated_count,
        "mapping": payload.mapping,
    }
