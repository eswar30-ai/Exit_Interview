"""Speaker identification via pyannote.audio or local WavLM voice-embedding diarization."""

from __future__ import annotations

import importlib.util
import logging
import wave
from dataclasses import dataclass
from pathlib import Path

from app.core.config import get_settings
from app.services.gpu_manager import release_gpu_memory, resolve_compute_device
from app.services.speech_to_text.base import TranscriptSegmentDTO

logger = logging.getLogger(__name__)

DEFAULT_VOICE_EMBEDDING_MODEL = "microsoft/wavlm-base-plus-sv"


@dataclass(frozen=True)
class SpeakerTurn:
    start_sec: float
    end_sec: float
    speaker: str


def format_timestamp(seconds: float) -> str:
    """Format seconds as `HH:MM:SS`."""
    total = max(0, int(seconds))
    hrs = total // 3600
    mins = (total % 3600) // 60
    secs = total % 60
    return f"{hrs:02d}:{mins:02d}:{secs:02d}"


def format_transcript_text(segments: list[TranscriptSegmentDTO]) -> str:
    """Render segments in timestamped speaker-labeled format."""
    blocks: list[str] = []
    for seg in segments:
        blocks.append(f"[{format_timestamp(seg.start_sec)}] {seg.speaker_label}:\n{seg.text}")
    return "\n\n".join(blocks)


class PyannoteDiarizer:
    """Speaker diarization using `pyannote/speaker-diarization-3.1` on uploaded audio."""

    def __init__(self, *, model_name: str | None = None, hf_token: str | None = None) -> None:
        settings = get_settings()
        self.model_name = model_name or settings.PYANNOTE_MODEL
        self.hf_token = hf_token or settings.HF_TOKEN
        self.device = resolve_compute_device(settings.STT_DEVICE)
        self._pipeline = None

    def is_available(self) -> bool:
        try:
            has_pyannote = importlib.util.find_spec("pyannote.audio") is not None
        except ModuleNotFoundError:
            has_pyannote = False
        return bool(has_pyannote and self.hf_token)

    def diarize(self, wav_path: Path, *, min_speakers: int = 1, max_speakers: int = 2) -> list[SpeakerTurn]:
        """Run pyannote diarization on normalized audio and immediately unload GPU resources."""
        if not self.is_available():
            return []

        import torch
        from pyannote.audio import Pipeline

        try:
            self._pipeline = Pipeline.from_pretrained(self.model_name, use_auth_token=self.hf_token)
            self._pipeline.to(torch.device(self.device))
            result = self._pipeline(
                str(wav_path),
                min_speakers=min_speakers,
                max_speakers=max_speakers,
            )
            turns: list[SpeakerTurn] = []
            for turn, _, speaker in result.itertracks(yield_label=True):
                turns.append(
                    SpeakerTurn(
                        start_sec=round(float(turn.start), 3),
                        end_sec=round(float(turn.end), 3),
                        speaker=str(speaker),
                    )
                )
            return turns
        finally:
            if self._pipeline is not None:
                del self._pipeline
                self._pipeline = None
                release_gpu_memory("PyannoteDiarizer")


def assign_speakers_from_turns(
    segments: list[TranscriptSegmentDTO],
    turns: list[SpeakerTurn],
) -> list[TranscriptSegmentDTO]:
    """Assign diarized speaker labels to segments by maximum overlap (never fabricating missing speakers)."""
    if not turns:
        return segments

    attributed: list[TranscriptSegmentDTO] = []
    for seg in segments:
        best_speaker = "UNKNOWN"
        best_overlap = 0.0
        for turn in turns:
            overlap = min(seg.end_sec, turn.end_sec) - max(seg.start_sec, turn.start_sec)
            if overlap > best_overlap:
                best_overlap = overlap
                best_speaker = turn.speaker

        if best_overlap <= 0.0:
            midpoint = (seg.start_sec + seg.end_sec) / 2.0
            for turn in turns:
                if turn.start_sec <= midpoint <= turn.end_sec:
                    best_speaker = turn.speaker
                    break

        attributed.append(
            TranscriptSegmentDTO(
                start_sec=seg.start_sec,
                end_sec=seg.end_sec,
                text=seg.text,
                language=seg.language,
                confidence=seg.confidence,
                speaker_label=best_speaker,
            )
        )
    return attributed


def _load_mono_16k_waveform(wav_path: Path):
    """Load a normalized 16 kHz mono WAV into a float32 NumPy 1-D array in [-1, 1]."""
    import numpy as np

    if wav_path.suffix.lower() == ".wav":
        try:
            with wave.open(str(wav_path), "rb") as wf:
                sr = wf.getframerate()
                channels = wf.getnchannels()
                sampwidth = wf.getsampwidth()
                frames = wf.readframes(wf.getnframes())
            if sampwidth == 2 and sr == 16000:
                pcm = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
                if channels > 1:
                    pcm = pcm.reshape(-1, channels).mean(axis=1)
                return pcm, 16000
        except wave.Error:
            pass

    import torch
    import torchaudio

    wav, sr = torchaudio.load(str(wav_path))
    if wav.shape[0] > 1:
        wav = torch.mean(wav, dim=0, keepdim=True)
    if sr != 16000:
        wav = torchaudio.functional.resample(wav, orig_freq=sr, new_freq=16000)
    return wav.squeeze(0).cpu().numpy().astype("float32"), 16000


class VoiceEmbeddingDiarizer:
    """Ungated local voice-embedding diarizer using WavLM X-Vectors + cosine clustering."""

    def __init__(
        self,
        *,
        model_name: str = DEFAULT_VOICE_EMBEDDING_MODEL,
        device: str | None = None,
        distance_threshold: float = 0.22,
    ) -> None:
        settings = get_settings()
        self.model_name = model_name
        self.device = resolve_compute_device(device or settings.STT_DEVICE)
        self.distance_threshold = distance_threshold
        self._feature_extractor = None
        self._model = None

    def is_available(self) -> bool:
        for mod in ("torch", "transformers", "numpy", "sklearn"):
            try:
                if importlib.util.find_spec(mod) is None:
                    return False
            except ModuleNotFoundError:
                return False
        return True

    def _load(self) -> None:
        if self._model is not None and self._feature_extractor is not None:
            return
        from transformers import AutoFeatureExtractor, WavLMForXVector

        self._feature_extractor = AutoFeatureExtractor.from_pretrained(self.model_name)
        self._model = WavLMForXVector.from_pretrained(self.model_name).to(self.device).eval()

    def _unload(self) -> None:
        if self._model is not None or self._feature_extractor is not None:
            del self._model
            del self._feature_extractor
            self._model = None
            self._feature_extractor = None
            release_gpu_memory("VoiceEmbeddingDiarizer")

    def _extract_embeddings(self, clips: list) -> "list":
        import numpy as np
        import torch

        assert self._feature_extractor is not None and self._model is not None
        batch_size = 8
        vectors: list[np.ndarray] = []
        with torch.no_grad():
            for i in range(0, len(clips), batch_size):
                batch = [c[: 16000 * 15] for c in clips[i : i + batch_size]]
                inputs = self._feature_extractor(
                    batch,
                    sampling_rate=16000,
                    return_tensors="pt",
                    padding=True,
                )
                inputs = {k: v.to(self.device) for k, v in inputs.items()}
                emb = self._model(**inputs).embeddings
                emb = torch.nn.functional.normalize(emb, dim=-1)
                vectors.extend(emb.detach().cpu().numpy())
        return vectors

    def _cluster_embeddings(
        self,
        embeddings: list,
        *,
        min_speakers: int = 1,
        max_speakers: int = 3,
    ) -> list[int]:
        import numpy as np
        from sklearn.cluster import AgglomerativeClustering

        n = len(embeddings)
        if n == 0:
            return []
        if n == 1:
            return [0]

        mat = np.vstack(embeddings)
        sim = np.clip(mat @ mat.T, -1.0, 1.0)
        dist = np.maximum(0.0, 1.0 - sim)
        np.fill_diagonal(dist, 0.0)

        max_dist = float(np.max(dist))
        if min_speakers <= 1 and max_dist <= self.distance_threshold:
            return [0] * n

        # Automatic clustering capped to max_speakers
        clustering = AgglomerativeClustering(
            n_clusters=None,
            metric="precomputed",
            linkage="average",
            distance_threshold=self.distance_threshold,
        )
        raw_labels = list(clustering.fit_predict(dist))
        unique_count = len(set(raw_labels))

        if unique_count > max_speakers:
            capped = AgglomerativeClustering(
                n_clusters=max(1, min(max_speakers, n)),
                metric="precomputed",
                linkage="average",
            )
            raw_labels = list(capped.fit_predict(dist))
        elif unique_count < min_speakers and n >= min_speakers:
            forced = AgglomerativeClustering(
                n_clusters=min_speakers,
                metric="precomputed",
                linkage="average",
            )
            raw_labels = list(forced.fit_predict(dist))

        # Order speaker IDs chronologically by first appearance
        remap: dict[int, int] = {}
        ordered: list[int] = []
        for lbl in raw_labels:
            if lbl not in remap:
                remap[lbl] = len(remap)
            ordered.append(remap[lbl])
        return ordered

    def diarize_segments(
        self,
        wav_path: Path,
        segments: list[TranscriptSegmentDTO],
        *,
        min_speakers: int = 1,
        max_speakers: int = 3,
    ) -> list[TranscriptSegmentDTO]:
        """Identify distinct speakers (`SPEAKER_00`, `SPEAKER_01`, ...) from voice characteristics."""
        if not segments or not self.is_available() or not wav_path.is_file():
            return segments

        try:
            pcm, sr = _load_mono_16k_waveform(wav_path)
            if len(pcm) < int(0.35 * sr):
                return segments

            voiced_indices: list[int] = []
            voiced_clips: list = []
            short_indices: list[int] = []

            import numpy as np

            for idx, seg in enumerate(segments):
                start_idx = max(0, int(seg.start_sec * sr))
                end_idx = min(len(pcm), int(seg.end_sec * sr))
                clip = pcm[start_idx:end_idx]
                if len(clip) >= int(0.35 * sr) and float(np.max(np.abs(clip))) >= 1e-4:
                    voiced_indices.append(idx)
                    voiced_clips.append(clip)
                elif len(clip) > 0 and float(np.max(np.abs(clip))) >= 1e-4:
                    short_indices.append(idx)

            if not voiced_clips:
                return segments

            self._load()
            embeddings = self._extract_embeddings(voiced_clips)
            cluster_ids = self._cluster_embeddings(
                embeddings,
                min_speakers=min_speakers,
                max_speakers=max_speakers,
            )

            assigned_labels: dict[int, str] = {
                seg_idx: f"SPEAKER_{cid:02d}"
                for seg_idx, cid in zip(voiced_indices, cluster_ids)
            }

            # Map very brief segments (<0.35s) to the nearest voiced segment speaker
            for s_idx in short_indices:
                s_mid = (segments[s_idx].start_sec + segments[s_idx].end_sec) / 2.0
                nearest_v = min(
                    voiced_indices,
                    key=lambda v_idx: abs(
                        ((segments[v_idx].start_sec + segments[v_idx].end_sec) / 2.0) - s_mid
                    ),
                )
                assigned_labels[s_idx] = assigned_labels[nearest_v]

            return [
                TranscriptSegmentDTO(
                    start_sec=seg.start_sec,
                    end_sec=seg.end_sec,
                    text=seg.text,
                    language=seg.language,
                    confidence=seg.confidence,
                    speaker_label=assigned_labels.get(idx, seg.speaker_label),
                )
                for idx, seg in enumerate(segments)
            ]
        except Exception as exc:
            logger.warning("VoiceEmbeddingDiarizer failed; keeping existing speaker labels: %s", exc)
            return segments
        finally:
            self._unload()

    def diarize(
        self,
        wav_path: Path,
        *,
        min_speakers: int = 1,
        max_speakers: int = 3,
    ) -> list[SpeakerTurn]:
        """Sliding-window voice diarization returning SpeakerTurn intervals."""
        if not self.is_available() or not wav_path.is_file():
            return []

        import numpy as np

        try:
            pcm, sr = _load_mono_16k_waveform(wav_path)
            win = int(2.0 * sr)
            step = int(1.0 * sr)
            windows: list[tuple[float, float, np.ndarray]] = []
            for start in range(0, max(1, len(pcm) - int(0.5 * sr)), step):
                clip = pcm[start : min(len(pcm), start + win)]
                if len(clip) < int(0.5 * sr):
                    continue
                rms = float(np.sqrt(np.mean(np.square(clip))))
                if rms < 0.003:
                    continue
                windows.append((round(start / sr, 3), round((start + len(clip)) / sr, 3), clip))

            if not windows:
                return []

            self._load()
            embeddings = self._extract_embeddings([w[2] for w in windows])
            cids = self._cluster_embeddings(
                embeddings,
                min_speakers=min_speakers,
                max_speakers=max_speakers,
            )
            turns: list[SpeakerTurn] = []
            for (st, en, _), cid in zip(windows, cids):
                lbl = f"SPEAKER_{cid:02d}"
                if turns and turns[-1].speaker == lbl and st <= turns[-1].end_sec + 0.05:
                    prev = turns.pop()
                    turns.append(SpeakerTurn(prev.start_sec, max(prev.end_sec, en), lbl))
                else:
                    turns.append(SpeakerTurn(st, en, lbl))
            return turns
        except Exception as exc:
            logger.warning("VoiceEmbeddingDiarizer sliding-window pass failed: %s", exc)
            return []
        finally:
            self._unload()


def merge_consecutive_speaker_segments(
    segments: list[TranscriptSegmentDTO],
    *,
    max_gap_sec: float = 2.5,
) -> list[TranscriptSegmentDTO]:
    """Merge consecutive turns spoken by the same speaker within natural sentence breaks."""
    if len(segments) <= 1:
        return segments

    merged: list[TranscriptSegmentDTO] = [segments[0]]
    for seg in segments[1:]:
        prev = merged[-1]
        gap = seg.start_sec - prev.end_sec
        same_speaker = (
            prev.speaker_label == seg.speaker_label
            and prev.speaker_label != "UNKNOWN"
            and gap <= max_gap_sec
        )
        if not same_speaker:
            merged.append(seg)
            continue

        joined_text = f"{prev.text.rstrip()} {seg.text.lstrip()}".strip()
        confs = [c for c in (prev.confidence, seg.confidence) if c is not None]
        avg_conf = round(sum(confs) / len(confs), 4) if confs else None
        prev_dur = max(0.01, prev.end_sec - prev.start_sec)
        curr_dur = max(0.01, seg.end_sec - seg.start_sec)
        lang = prev.language if prev_dur >= curr_dur else seg.language
        merged[-1] = TranscriptSegmentDTO(
            start_sec=prev.start_sec,
            end_sec=max(prev.end_sec, seg.end_sec),
            text=joined_text,
            language=lang,
            confidence=avg_conf,
            speaker_label=prev.speaker_label,
        )
    return merged


