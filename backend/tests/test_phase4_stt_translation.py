"""Automated tests: STT adapters, fallback, pyannote diarization mapping, and IndicTrans2 translation."""

from __future__ import annotations

import io
import wave
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.transcripts import get_translator_service
from app.database import session as db_session
from app.models.interview import ExitInterview
from app.services.diarization.speaker_mapper import (
    PyannoteDiarizer,
    SpeakerTurn,
    assign_speakers_from_turns,
    format_transcript_text,
)
from app.services.recording.audio_processor import AudioChunk, AudioMetadata, FFmpegAudioProcessor
from app.services.speech_to_text.base import (
    STTAdapterCapabilities,
    STTService,
    TranscriptSegmentDTO,
    TranscriptionResult,
)
from app.services.speech_to_text.factory import ADAPTER_BUILDERS, select_stt_service
from app.services.translation.indictrans2_service import IndicTrans2Service, TranslationError
from app.workers.tasks import run_interview_ai_pipeline


def _login(client: TestClient, email: str, password: str) -> str:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _create_dummy_wav(path: Path, duration_sec: float = 0.5) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * int(16000 * duration_sec))


def _make_wav_bytes() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 8000)
    return buf.getvalue()


def test_stt_capabilities_and_fallback_selection(client: TestClient, monkeypatch) -> None:
    hr_token = _login(client, "hr@company.com", "HrPass!12345")
    resp = client.get("/api/stt/capabilities", headers=_headers(hr_token))
    assert resp.status_code == 200
    caps = {item["provider"]: item for item in resp.json()}
    assert set(caps.keys()) == {"faster_whisper", "indic_conformer", "sravaani"}
    assert "te" in caps["indic_conformer"]["supported_languages"]
    assert "en" not in caps["indic_conformer"]["supported_languages"]
    assert caps["sravaani"]["requires_hf_token"] is True

    class FakeOperationalWhisper(STTService):
        provider_name = "faster_whisper"

        def capabilities(self) -> STTAdapterCapabilities:
            return STTAdapterCapabilities(
                provider="faster_whisper",
                model_name="large-v3-turbo",
                operational=True,
                license="MIT",
                requires_hf_token=False,
                supported_languages=["en", "hi", "te"],
                notes="ok",
            )

        def get_supported_languages(self) -> list[str]:
            return ["en", "hi", "te"]

        def load(self) -> None:
            pass

        def unload(self) -> None:
            pass

        def detect_language(self, audio_path: Path) -> tuple[str, float]:
            return ("te", 0.98)

        def transcribe(self, audio_path: Path, *, language: str | None = None) -> TranscriptionResult:
            return TranscriptionResult("te", 0.98, [], "faster_whisper", "large-v3-turbo")

    from app.services.speech_to_text.indic_conformer_adapter import IndicConformerSTTService

    monkeypatch.setitem(ADAPTER_BUILDERS, "faster_whisper", FakeOperationalWhisper)
    # Fallback when IndicConformer does not support English
    selected_en, fb_en, warn_en = select_stt_service(
        preferred_provider="indic_conformer",
        requested_language="en",
    )
    assert selected_en.provider_name == "faster_whisper"
    assert fb_en is True
    assert warn_en

    # Fallback when IndicConformer lacks token/weights
    monkeypatch.setattr(IndicConformerSTTService, "_has_weights_or_token", lambda self: False)
    selected, fallback_used, warnings = select_stt_service(
        preferred_provider="indic_conformer",
        requested_language="te",
    )
    assert selected.provider_name == "faster_whisper"
    assert fallback_used is True
    assert warnings


def test_pyannote_overlap_mapping_never_fabricates_speakers() -> None:
    segs = [
        TranscriptSegmentDTO(1.0, 4.0, "Hello", "en", 0.95),
        TranscriptSegmentDTO(5.0, 9.0, "Leaving for growth", "en", 0.92),
        TranscriptSegmentDTO(15.0, 18.0, "Uncovered", "en", 0.8),
    ]
    turns = [
        SpeakerTurn(0.5, 4.5, "SPEAKER_00"),
        SpeakerTurn(4.8, 9.5, "SPEAKER_01"),
    ]
    mapped = assign_speakers_from_turns(segs, turns)
    assert [m.speaker_label for m in mapped] == ["SPEAKER_00", "SPEAKER_01", "UNKNOWN"]
    assert assign_speakers_from_turns(segs, [])[0].speaker_label == "UNKNOWN"

    formatted = format_transcript_text(
        [TranscriptSegmentDTO(12.0, 18.0, "What is the reason?", "en", 0.99, "HR")]
    )
    assert formatted == "[00:00:12] HR:\nWhat is the reason?"


def test_chunked_stt_diarization_translation_and_editing(client: TestClient, monkeypatch) -> None:
    hr_token = _login(client, "hr@company.com", "HrPass!12345")
    hr_headers = _headers(hr_token)

    monkeypatch.setattr(
        "app.api.intake.process_interview_recording_task.delay",
        lambda interview_id: SimpleNamespace(id="task-stt-1"),
    )
    upload = client.post(
        "/api/intake/audio",
        headers=hr_headers,
        files={"audio_file": ("telugu_interview.wav", _make_wav_bytes(), "audio/wav")},
        data={
            "employee_code": "EMP-5001",
            "employee_name": "Srinivas Rao",
            "employee_email": "srinivas.rao@company.com",
            "language": "te",
            "translate_to_english": "true",
            "async_mode": "true",
        },
    )
    assert upload.status_code == 202
    code = upload.json()["interview_code"]

    try:
        with db_session.SessionLocal() as db:
            iv_row = db.query(ExitInterview).filter(ExitInterview.interview_code == code).one()

            class StubProcessor(FFmpegAudioProcessor):
                def probe_audio(self, source_path: Path) -> AudioMetadata:
                    return AudioMetadata(350.0, 16000, 1, "pcm_s16le", source_path.stat().st_size)

                def normalize_to_wav(self, source_path: Path, target_wav_path: Path, **kwargs) -> Path:
                    _create_dummy_wav(target_wav_path)
                    return target_wav_path

                def split_audio_chunks(self, wav_path: Path, chunks_dir: Path, *, duration_seconds: float, chunk_seconds: int = 300):
                    c0 = chunks_dir / f"{wav_path.stem}_0.wav"
                    c1 = chunks_dir / f"{wav_path.stem}_1.wav"
                    _create_dummy_wav(c0)
                    _create_dummy_wav(c1)
                    return [
                        AudioChunk(0, c0, 0.0, 300.0, 300.0),
                        AudioChunk(1, c1, 300.0, 350.0, 50.0),
                    ]

            lifecycle_events: list[str] = []

            class StubSTT(STTService):
                provider_name = "faster_whisper"
                model_name = "large-v3-turbo"

                def capabilities(self) -> STTAdapterCapabilities:
                    return STTAdapterCapabilities("faster_whisper", "large-v3-turbo", True, "MIT", False, ["te", "en"], "ok")

                def get_supported_languages(self) -> list[str]:
                    return ["te", "en"]

                def load(self) -> None:
                    lifecycle_events.append("stt_load")

                def unload(self) -> None:
                    lifecycle_events.append("stt_unload")

                def detect_language(self, audio_path: Path) -> tuple[str, float]:
                    return ("te", 0.97)

                def transcribe(self, audio_path: Path, *, language: str | None = None) -> TranscriptionResult:
                    if audio_path.name.endswith("_0.wav"):
                        segs = [
                            TranscriptSegmentDTO(12.0, 17.0, "మీరు ఎందుకు రాజీనామా చేస్తున్నారు?", "te", 0.94),
                            TranscriptSegmentDTO(19.0, 26.0, "మెరుగైన కెరీర్ అవకాశాల కోసం.", "te", 0.95),
                        ]
                    else:
                        segs = [TranscriptSegmentDTO(5.0, 9.0, "ధన్యవాదాలు.", "te", 0.96)]
                    return TranscriptionResult("te", 0.95, segs, "faster_whisper", "large-v3-turbo")

            class StubDiarizer(PyannoteDiarizer):
                def diarize(self, wav_path: Path, **kwargs) -> list[SpeakerTurn]:
                    lifecycle_events.append("diarize")
                    return [
                        SpeakerTurn(10.0, 18.0, "HR"),
                        SpeakerTurn(18.5, 28.0, "EMPLOYEE"),
                        SpeakerTurn(304.0, 310.0, "HR"),
                    ]

            class StubIndicTrans2(IndicTrans2Service):
                model_name = "ai4bharat/indictrans2-indic-en-1B"

                def translate_batch(self, texts, *, source_language: str, target_language: str = "en", batch_size: int = 8):
                    lifecycle_events.append(f"translate:{source_language}")
                    mapping = {
                        "మీరు ఎందుకు రాజీనామా చేస్తున్నారు?": "Why are you resigning?",
                        "మెరుగైన కెరీర్ అవకాశాల కోసం.": "For better career opportunities.",
                        "ధన్యవాదాలు.": "Thank you.",
                    }
                    return [mapping.get(t, t) for t in texts]

            res = run_interview_ai_pipeline(
                db,
                iv_row.id,
                audio_processor=StubProcessor(),
                stt_service=StubSTT(),
                diarizer=StubDiarizer(),
                translator=StubIndicTrans2(),
            )
            assert res["status"] == "Processed"
            assert res["segment_count"] == 3
            assert lifecycle_events == ["stt_load", "stt_unload", "diarize", "translate:te"]

        tr = client.get(f"/api/interviews/{code}/transcript", headers=hr_headers)
        assert tr.status_code == 200, tr.text
        segs = tr.json()["segments"]
        assert [(s["speaker_label"], s["start_time_sec"]) for s in segs] == [
            ("HR", 12.0),
            ("EMPLOYEE", 19.0),
            ("HR", 305.0),
        ]
        assert segs[1]["original_text"] == "మెరుగైన కెరీర్ అవకాశాల కోసం."
        assert segs[1]["translated_text"] == "For better career opportunities."

        emp_only = client.get(f"/api/interviews/{code}/transcript?speaker=EMPLOYEE", headers=hr_headers)
        assert len(emp_only.json()["segments"]) == 1

        seg_id = segs[1]["id"]
        edited = client.put(
            f"/api/transcripts/{seg_id}",
            json={"edited_text": "మెరుగైన కెరీర్ అవకాశాల కోసం వెళ్తున్నాను."},
            headers=hr_headers,
        )
        assert edited.status_code == 200
        assert edited.json()["original_text"] == "మెరుగైన కెరీర్ అవకాశాల కోసం."
        assert edited.json()["display_text"] == "మెరుగైన కెరీర్ అవకాశాల కోసం వెళ్తున్నాను."
        assert edited.json()["is_edited"] is True

        trans_resp = client.get(f"/api/interviews/{code}/translation", headers=hr_headers)
        assert trans_resp.status_code == 200
        assert len(trans_resp.json()["items"]) == 3

        class FailingTranslator(IndicTrans2Service):
            def translate_batch(self, *args, **kwargs):
                raise TranslationError("IndicTrans2 model weights unavailable")

        client.app.dependency_overrides[get_translator_service] = lambda: FailingTranslator()
        failed_trans = client.post(f"/api/interviews/{code}/translate", json={}, headers=hr_headers)
        assert failed_trans.status_code == 502
        after_fail = client.get(f"/api/interviews/{code}/transcript", headers=hr_headers)
        assert len(after_fail.json()["segments"]) == 3
    finally:
        client.app.dependency_overrides.pop(get_translator_service, None)


def test_faster_whisper_cuda_missing_cublas_falls_back_to_cpu(tmp_path: Path, monkeypatch) -> None:
    import sys
    from types import ModuleType

    from app.services.speech_to_text.faster_whisper_adapter import FasterWhisperSTTService

    calls: list[tuple[str, str]] = []

    class FakeWhisperModel:
        def __init__(self, model_name: str, *, device: str, compute_type: str) -> None:
            self.device = device
            self.compute_type = compute_type
            calls.append((device, compute_type))

        def transcribe(self, audio_path: str, **kwargs):
            if self.device == "cuda":
                def _bad_gen():
                    raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
                    yield  # pragma: no cover

                return _bad_gen(), SimpleNamespace(language="en", language_probability=0.99)
            seg = SimpleNamespace(start=0.0, end=1.2, text="Hello from CPU fallback.", avg_logprob=-0.1)
            return iter([seg]), SimpleNamespace(language="en", language_probability=0.99)

    fake_mod = ModuleType("faster_whisper")
    fake_mod.__spec__ = SimpleNamespace()
    fake_mod.WhisperModel = FakeWhisperModel
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_mod)

    svc = FasterWhisperSTTService(model_name="large-v3-turbo", device="cuda", compute_type="float16")
    # Force cuda attribute explicitly for test isolation regardless of host GPU DLLs
    svc.device = "cuda"
    svc.compute_type = "float16"

    wav = tmp_path / "sample.wav"
    _create_dummy_wav(wav, duration_sec=0.5)
    result = svc.transcribe(wav)

    assert calls == [("cuda", "float16"), ("cpu", "int8")]
    assert svc.device == "cpu"
    assert result.segments[0].text == "Hello from CPU fallback."


def test_indic_conformer_and_sravaani_transformers_adapters(tmp_path: Path, monkeypatch) -> None:
    import sys
    from types import ModuleType

    from app.services.speech_to_text.indic_conformer_adapter import IndicConformerSTTService
    from app.services.speech_to_text.sravaani_adapter import SraVaaniSTTService

    monkeypatch.setenv("HF_TOKEN", "")
    # Without HF_TOKEN or cached weights, gated repos remain non-operational with clear guidance
    ic_no_tok = IndicConformerSTTService(hf_token="")
    sr_no_tok = SraVaaniSTTService(hf_token="")
    ic_no_tok.hf_token = None
    sr_no_tok.hf_token = None
    monkeypatch.setattr(ic_no_tok, "_has_weights_or_token", lambda: False)
    monkeypatch.setattr(sr_no_tok, "_has_hf_weights_or_token", lambda: False)
    assert ic_no_tok.capabilities().operational is False
    assert ic_no_tok.capabilities().requires_hf_token is True
    assert sr_no_tok.capabilities().operational is False

    # Fake transformers.AutoModel supporting SraVaani's transcribe(..., return_hypotheses=True)
    captured_calls: list[dict] = []

    class FakeSraVaaniModel:
        def to(self, device: str):
            return self

        def eval(self):
            return self

        def transcribe(self, path: str, return_hypotheses: bool = True):
            captured_calls.append({"path": path, "return_hypotheses": return_hypotheses})
            return [SimpleNamespace(text="நன்றி, புதிய வாய்ப்புக்காக விலகுகிறேன்.")]

    class FakeAutoModel:
        @staticmethod
        def from_pretrained(model_name: str, *, trust_remote_code: bool = False, token: str | None = None):
            captured_calls.append({"model_name": model_name, "trust_remote_code": trust_remote_code, "token": token})
            return FakeSraVaaniModel()

    fake_tf = ModuleType("transformers")
    fake_tf.__spec__ = SimpleNamespace()
    fake_tf.AutoModel = FakeAutoModel
    monkeypatch.setitem(sys.modules, "transformers", fake_tf)

    for mod_name in ("torch", "soundfile", "sentencepiece"):
        if mod_name not in sys.modules:
            stub = ModuleType(mod_name)
            stub.__spec__ = SimpleNamespace()
            monkeypatch.setitem(sys.modules, mod_name, stub)

    sr = SraVaaniSTTService(hf_token="hf_test_token_123", device="cpu")
    assert sr.capabilities().operational is True

    wav = tmp_path / "sravaani.wav"
    _create_dummy_wav(wav, duration_sec=1.0)
    res = sr.transcribe(wav, language="ta")
    assert res.provider == "sravaani"
    assert res.language == "ta"
    assert res.segments[0].text == "நன்றி, புதிய வாய்ப்புக்காக விலகுகிறேன்."
    assert captured_calls[0]["token"] == "hf_test_token_123"
    assert captured_calls[1]["return_hypotheses"] is True


def test_voice_embedding_diarizer_and_bulk_speaker_assign(client: TestClient, tmp_path: Path, monkeypatch) -> None:
    import numpy as np

    from app.services.diarization.speaker_mapper import (
        VoiceEmbeddingDiarizer,
        merge_consecutive_speaker_segments,
    )
    from app.services.speech_to_text.factory import _summarize_languages
    from app.services.speech_to_text.faster_whisper_adapter import FasterWhisperSTTService
    from app.services.speech_to_text.sravaani_adapter import detect_script_language

    assert detect_script_language("ఈ ఆర్గనైజేషన్కి specific reasons ఉన్నాయా") == "te"
    assert detect_script_language("मेरा अनुभव अच्छा था") == "hi"
    assert detect_script_language("Salary growth was slow.") == "en"
    # Rare 1-word noise blips should not pollute detected_language when meeting is en + te
    assert (
        _summarize_languages(
            [
                TranscriptSegmentDTO(0, 2, "This is a detailed English response about work culture.", "en", 0.9),
                TranscriptSegmentDTO(2, 4, "ఈ ఆర్గనైజేషన్లో పని చాలా బాగుంది అనిపించింది నాకు.", "te", 0.9),
                TranscriptSegmentDTO(4, 5, "ओके", "hi", 0.9),
            ]
        )
        == "en, te"
    )

    # Priority language detection rejects non-priority languages (fi, id, es)
    fw_svc = FasterWhisperSTTService(device="cpu")
    fw_svc._model = SimpleNamespace(
        detect_language=lambda _clip: (
            "fi",
            0.51,
            [("fi", 0.51), ("id", 0.25), ("en", 0.19), ("te", 0.04)],
        )
    )
    det_lang, _ = fw_svc._detect_priority_language(b"")
    assert det_lang == "en"

    # Verify speech block grouping preserves brief sentence breaks (<=0.35s) & merges same-speaker turns
    blocks = FasterWhisperSTTService._group_speech_blocks(
        [
            {"start": 0, "end": 32000},
            {"start": 36000, "end": 64000},
            {"start": 96000, "end": 128000},
        ]
    )
    assert blocks == [(0, 64000), (96000, 128000)]

    merged = merge_consecutive_speaker_segments(
        [
            TranscriptSegmentDTO(0.0, 2.0, "I worked here for three years.", "en", 0.94, "SPEAKER_00"),
            TranscriptSegmentDTO(2.8, 5.0, "But growth opportunities were limited.", "en", 0.92, "SPEAKER_00"),
            TranscriptSegmentDTO(6.0, 8.0, "What would you improve?", "en", 0.96, "SPEAKER_01"),
        ]
    )
    assert len(merged) == 2
    assert merged[0].speaker_label == "SPEAKER_00"
    assert merged[0].text == "I worked here for three years. But growth opportunities were limited."
    assert merged[1].speaker_label == "SPEAKER_01"

    # Build a 4-second WAV with non-zero waveforms so silence guard doesn't skip segments
    wav = tmp_path / "two_voices.wav"
    sr = 16000
    t = np.linspace(0, 4.0, 4 * sr, endpoint=False)
    samples = (0.3 * np.sin(2 * np.pi * np.where(t < 2.0, 120.0, 260.0) * t) * 32767).astype(np.int16)
    with wave.open(str(wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())

    diarizer = VoiceEmbeddingDiarizer(device="cpu")
    monkeypatch.setattr(diarizer, "_load", lambda: None)
    monkeypatch.setattr(diarizer, "_unload", lambda: None)
    monkeypatch.setattr(
        diarizer,
        "_extract_embeddings",
        lambda clips: [
            np.array([1.0, 0.0, 0.0], dtype=np.float32),
            np.array([0.0, 1.0, 0.0], dtype=np.float32),
            np.array([0.98, 0.02, 0.0], dtype=np.float32),
        ],
    )
    segs = [
        TranscriptSegmentDTO(0.0, 1.0, "Question one", "en", 0.9),
        TranscriptSegmentDTO(2.0, 3.0, "Answer one", "en", 0.9),
        TranscriptSegmentDTO(3.1, 4.0, "Follow up", "en", 0.9),
    ]
    diarized = diarizer.diarize_segments(wav, segs)
    assert [s.speaker_label for s in diarized] == ["SPEAKER_00", "SPEAKER_01", "SPEAKER_00"]

    # Now test bulk speaker assignment endpoint (/speakers/assign)
    hr_token = _login(client, "hr@company.com", "HrPass!12345")
    hr_headers = _headers(hr_token)

    monkeypatch.setattr(
        "app.api.intake.process_interview_recording_task.delay",
        lambda interview_id: SimpleNamespace(id="task-spk-1"),
    )
    upload = client.post(
        "/api/intake/audio",
        headers=hr_headers,
        files={"audio_file": ("spk.wav", _make_wav_bytes(), "audio/wav")},
        data={
            "employee_code": "EMP-SPK-1",
            "employee_name": "Speaker Test",
            "employee_email": "spk.test@company.com",
            "language": "en",
            "async_mode": "true",
        },
    )
    assert upload.status_code == 202
    code = upload.json()["interview_code"]

    with db_session.SessionLocal() as db:
        from app.models.nlp import TranscriptSegment

        iv_row = db.query(ExitInterview).filter(ExitInterview.interview_code == code).one()
        for idx, lbl in enumerate(("SPEAKER_00", "SPEAKER_01")):
            db.add(
                TranscriptSegment(
                    interview_id=iv_row.id,
                    segment_index=idx,
                    speaker_label=lbl,
                    start_time_sec=float(idx * 2),
                    end_time_sec=float(idx * 2 + 1.5),
                    original_language="en",
                    original_text=f"Utterance {idx}",
                    confidence=0.95,
                )
            )
        db.commit()

    assign_resp = client.post(
        f"/api/interviews/{code}/speakers/assign",
        json={"mapping": {"SPEAKER_00": "HR", "SPEAKER_01": "EMPLOYEE"}},
        headers=hr_headers,
    )
    assert assign_resp.status_code == 200, assign_resp.text
    assert assign_resp.json()["updated_count"] == 2

    tr = client.get(f"/api/interviews/{code}/transcript", headers=hr_headers)
    assert [s["speaker_label"] for s in tr.json()["segments"]] == ["HR", "EMPLOYEE"]


def test_indictrans2_transformers5_compat_and_nonfatal_translation_failure(
    client: TestClient, monkeypatch
) -> None:
    import json

    import httpx
    import transformers.tokenization_utils as tu
    from app.services.summarization.ollama_summarizer import OllamaSummarizer
    from app.services.translation.indictrans2_service import _ensure_transformers_compat

    # 1. Compat shim must restore PreTrainedTokenizerBase onto transformers.tokenization_utils
    had_attr = hasattr(tu, "PreTrainedTokenizerBase")
    orig_attr = getattr(tu, "PreTrainedTokenizerBase", None)
    if had_attr:
        monkeypatch.delattr(tu, "PreTrainedTokenizerBase")
    _ensure_transformers_compat()
    assert hasattr(tu, "PreTrainedTokenizerBase")
    if had_attr:
        setattr(tu, "PreTrainedTokenizerBase", orig_attr)

    # 2. If translation still raises ImportError/RuntimeError, transcript + Qwen summary must still finish
    hr_token = _login(client, "hr@company.com", "HrPass!12345")
    hr_headers = _headers(hr_token)
    monkeypatch.setattr(
        "app.api.intake.process_interview_recording_task.delay",
        lambda interview_id: SimpleNamespace(id="task-trans-fallback"),
    )
    upload = client.post(
        "/api/intake/audio",
        headers=hr_headers,
        files={"audio_file": ("te_fallback.wav", _make_wav_bytes(), "audio/wav")},
        data={"employee_code": "EMP-TF5", "language": "te", "translate_to_english": "true"},
    )
    assert upload.status_code == 202
    code = upload.json()["interview_code"]

    summary_json = json.dumps(
        {
            "executive_summary": "Employee discussed compensation.",
            "resignation_reasons": ["Better compensation"],
            "salary_feedback": "Requested hike.",
            "career_growth_feedback": "Not Discussed",
            "work_environment": "Not Discussed",
            "management_feedback": "Not Discussed",
            "team_feedback": "Not Discussed",
            "work_life_balance": "Not Discussed",
            "training_development_feedback": "Not Discussed",
            "employee_suggestions": [],
            "positive_feedback": [],
            "negative_feedback": ["Compensation lag"],
            "areas_requiring_hr_attention": ["Salary review"],
            "key_discussion_points": ["Compensation"],
            "hr_action_items": ["Benchmark salary"],
            "important_quotes": [],
            "conflicting_or_unclear_statements": [],
            "not_discussed": ["Team", "Management"],
        }
    )

    class StubProc(FFmpegAudioProcessor):
        def probe_audio(self, source_path: Path) -> AudioMetadata:
            return AudioMetadata(2.0, 16000, 1, "pcm_s16le", source_path.stat().st_size)

        def normalize_to_wav(self, source_path: Path, target_wav_path: Path, **kwargs) -> Path:
            target_wav_path.parent.mkdir(parents=True, exist_ok=True)
            target_wav_path.write_bytes(_make_wav_bytes())
            return target_wav_path

    class StubTeluguSTT(STTService):
        provider_name = "faster_whisper"
        model_name = "large-v3-turbo"

        def capabilities(self) -> STTAdapterCapabilities:
            return STTAdapterCapabilities("faster_whisper", "large-v3-turbo", True, "MIT", False, ["te"], "ok")

        def get_supported_languages(self) -> list[str]:
            return ["te"]

        def load(self) -> None:
            pass

        def unload(self) -> None:
            pass

        def detect_language(self, audio_path: Path) -> tuple[str, float]:
            return ("te", 0.95)

        def transcribe(self, audio_path: Path, *, language: str | None = None) -> TranscriptionResult:
            return TranscriptionResult(
                "te",
                0.95,
                [TranscriptSegmentDTO(0.0, 2.0, "మెరుగైన జీతం కావాలి.", "te", 0.94)],
                "faster_whisper",
                "large-v3-turbo",
            )

    class BrokenImportTranslator(IndicTrans2Service):
        model_name = "ai4bharat/indictrans2-indic-en-1B"

        def translate_batch(self, texts, *, source_language: str, target_language: str = "en", batch_size: int = 8):
            raise ImportError("cannot import name 'PreTrainedTokenizerBase' from 'transformers.tokenization_utils'")

    stub_sum = OllamaSummarizer(
        base_url="http://127.0.0.1:11434",
        model_name="qwen3:14b",
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"message": {"content": summary_json}})),
    )

    with db_session.SessionLocal() as db:
        iv_row = db.query(ExitInterview).filter(ExitInterview.interview_code == code).one()
        res = run_interview_ai_pipeline(
            db,
            iv_row.id,
            audio_processor=StubProc(),
            stt_service=StubTeluguSTT(),
            diarizer=PyannoteDiarizer(hf_token=None),
            translator=BrokenImportTranslator(),
            summarizer=stub_sum,
            enable_summarization=True,
        )
        assert res["status"] == "Processed"
        assert res["translation"]["status"] == "Failed"
        assert res["summary_status"] == "Completed"
        tr_segs = client.get(f"/api/interviews/{code}/transcript", headers=hr_headers).json()["segments"]
        assert len(tr_segs) == 1
        assert tr_segs[0]["original_text"] == "మెరుగైన జీతం కావాలి."



