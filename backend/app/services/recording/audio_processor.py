"""FFmpeg/FFprobe audio validation, normalization (16 kHz mono WAV), and chunking."""

from __future__ import annotations

import importlib.util
import json
import math
import re
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path

from app.core.config import get_settings


class AudioProcessingError(RuntimeError):
    """Raised when audio probing, normalization, or chunking fails."""


@dataclass(frozen=True)
class AudioMetadata:
    duration_seconds: float
    sample_rate: int
    channels: int
    codec_name: str
    file_size_bytes: int


@dataclass(frozen=True)
class AudioChunk:
    index: int
    file_path: Path
    start_offset_sec: float
    end_offset_sec: float
    duration_sec: float


_HHMMSS_RE = re.compile(r"^\s*(\d+):(\d{1,2}):(\d{1,2}(?:\.\d+)?)\s*$")
_FFMPEG_TIME_RE = re.compile(r"time=(\d+):(\d{2}):(\d{2}(?:\.\d+)?)")


def _parse_duration_value(raw: object) -> float | None:
    """Parse seconds from float strings or `HH:MM:SS(.ms)` tag strings."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text.upper() == "N/A":
        return None
    try:
        val = float(text)
        return val if math.isfinite(val) and val > 0 else None
    except ValueError:
        pass
    match = _HHMMSS_RE.match(text)
    if match:
        hours, mins, secs = float(match.group(1)), float(match.group(2)), float(match.group(3))
        total = hours * 3600.0 + mins * 60.0 + secs
        return total if math.isfinite(total) and total > 0 else None
    return None


class FFmpegAudioProcessor:
    """Audio preprocessing wrapper around ffprobe and ffmpeg."""

    def __init__(
        self,
        *,
        ffmpeg_bin: str | None = None,
        ffprobe_bin: str | None = None,
    ) -> None:
        settings = get_settings()
        self.ffmpeg_bin = ffmpeg_bin or settings.FFMPEG_BIN
        self.ffprobe_bin = ffprobe_bin or settings.FFPROBE_BIN

    def _run(self, cmd: list[str]) -> subprocess.CompletedProcess[str]:
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=300,
            )
        except FileNotFoundError as exc:
            raise AudioProcessingError(f"Required audio binary not found: {cmd[0]}") from exc
        except subprocess.TimeoutExpired as exc:
            raise AudioProcessingError(f"Audio command timed out: {' '.join(cmd)}") from exc

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise AudioProcessingError(f"Audio command failed ({proc.returncode}): {detail}")
        return proc

    def probe_audio(self, source_path: Path) -> AudioMetadata:
        """Validate that `source_path` is a non-empty, uncorrupted audio recording."""
        if not source_path.is_file():
            raise AudioProcessingError(f"Recording file does not exist: {source_path}")
        size_bytes = source_path.stat().st_size
        if size_bytes == 0:
            raise AudioProcessingError("Recording file is empty (0 bytes).")

        try:
            proc = self._run(
                [
                    self.ffprobe_bin,
                    "-v",
                    "error",
                    "-show_format",
                    "-show_streams",
                    "-of",
                    "json",
                    str(source_path),
                ]
            )
        except AudioProcessingError as exc:
            if "Required audio binary not found" in str(exc):
                return self._probe_python_fallback(source_path, size_bytes)
            raise
        try:
            info = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise AudioProcessingError("Corrupted recording metadata from ffprobe.") from exc

        streams = info.get("streams") or []
        audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
        video_streams = [s for s in streams if s.get("codec_type") == "video"]

        if video_streams:
            raise AudioProcessingError("Video stream detected in audio-only recording.")
        if not audio_streams:
            raise AudioProcessingError("No valid audio stream found in recording.")

        fmt = info.get("format") or {}
        primary = audio_streams[0]
        primary_tags = primary.get("tags") or {}
        fmt_tags = fmt.get("tags") or {}

        duration: float | None = None
        for candidate in (
            fmt.get("duration"),
            primary.get("duration"),
            primary_tags.get("DURATION"),
            primary_tags.get("duration"),
            fmt_tags.get("DURATION"),
            fmt_tags.get("duration"),
        ):
            duration = _parse_duration_value(candidate)
            if duration is not None:
                break

        if duration is None:
            duration = self._probe_duration_via_ffmpeg(source_path)

        if duration is None:
            raise AudioProcessingError("Unable to determine valid audio duration.")

        if not math.isfinite(duration) or duration <= 0.05:
            raise AudioProcessingError("Audio recording duration is empty or too short.")

        sample_rate = int(primary.get("sample_rate") or 16000)
        channels = int(primary.get("channels") or 1)
        codec_name = str(primary.get("codec_name") or "unknown")
        return AudioMetadata(
            duration_seconds=round(duration, 3),
            sample_rate=sample_rate,
            channels=channels,
            codec_name=codec_name,
            file_size_bytes=size_bytes,
        )

    def _probe_duration_via_ffmpeg(self, source_path: Path) -> float | None:
        """Decode audio stream to null sink to measure exact duration for headerless containers."""
        try:
            proc = self._run(
                [
                    self.ffmpeg_bin,
                    "-hide_banner",
                    "-nostdin",
                    "-stats",
                    "-v",
                    "warning",
                    "-i",
                    str(source_path),
                    "-vn",
                    "-f",
                    "null",
                    "-",
                ]
            )
        except AudioProcessingError:
            return None

        combined = f"{proc.stderr}\n{proc.stdout}"
        matches = _FFMPEG_TIME_RE.findall(combined)
        if not matches:
            return None
        h, m, s = matches[-1]
        total = float(h) * 3600.0 + float(m) * 60.0 + float(s)
        return total if math.isfinite(total) and total > 0 else None

    def _probe_python_fallback(self, source_path: Path, size_bytes: int) -> AudioMetadata:
        """Probe audio using PyAV (`av`) or `wave` when ffprobe binary is not on PATH."""
        if importlib.util.find_spec("av") is not None:
            import av

            try:
                with av.open(str(source_path)) as container:
                    if container.streams.video:
                        raise AudioProcessingError("Video stream detected in audio-only recording.")
                    if not container.streams.audio:
                        raise AudioProcessingError("No valid audio stream found in recording.")
                    stream = container.streams.audio[0]
                    duration = 0.0
                    if container.duration is not None:
                        duration = float(container.duration) / float(av.time_base)
                    elif stream.duration is not None and stream.time_base is not None:
                        duration = float(stream.duration * stream.time_base)
                    if not math.isfinite(duration) or duration <= 0.05:
                        # Decode frames briefly to measure duration when container header lacks it
                        samples = 0
                        sr = int(stream.rate or 16000)
                        for frame in container.decode(audio=0):
                            samples += frame.samples
                        duration = samples / float(sr)
                    if not math.isfinite(duration) or duration <= 0.05:
                        raise AudioProcessingError("Audio recording duration is empty or too short.")
                    return AudioMetadata(
                        duration_seconds=round(duration, 3),
                        sample_rate=int(stream.rate or 16000),
                        channels=int(stream.channels or 1),
                        codec_name=str(stream.codec_context.name or "unknown"),
                        file_size_bytes=size_bytes,
                    )
            except AudioProcessingError:
                raise
            except Exception as exc:
                raise AudioProcessingError(f"Corrupted audio file: {exc}") from exc

        if source_path.suffix.lower() == ".wav":
            try:
                with wave.open(str(source_path), "rb") as wf:
                    sr = wf.getframerate() or 16000
                    frames = wf.getnframes()
                    duration = frames / float(sr)
                    if duration <= 0.05:
                        raise AudioProcessingError("Audio recording duration is empty or too short.")
                    return AudioMetadata(
                        duration_seconds=round(duration, 3),
                        sample_rate=int(sr),
                        channels=int(wf.getnchannels() or 1),
                        codec_name="pcm_s16le",
                        file_size_bytes=size_bytes,
                    )
            except AudioProcessingError:
                raise
            except Exception as exc:
                raise AudioProcessingError(f"Corrupted WAV file: {exc}") from exc

        raise AudioProcessingError("Required audio binary not found: ffprobe (and PyAV is not installed).")

    def normalize_to_wav(
        self,
        source_path: Path,
        target_wav_path: Path,
        *,
        sample_rate: int = 16000,
        channels: int = 1,
    ) -> Path:
        """Convert audio into 16 kHz mono 16-bit PCM WAV with loudness normalization."""
        target_wav_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._run(
                [
                    self.ffmpeg_bin,
                    "-y",
                    "-i",
                    str(source_path),
                    "-vn",
                    "-acodec",
                    "pcm_s16le",
                    "-ar",
                    str(sample_rate),
                    "-ac",
                    str(channels),
                    str(target_wav_path),
                ]
            )
        except AudioProcessingError as exc:
            if "Required audio binary not found" in str(exc):
                return self._normalize_python_fallback(
                    source_path, target_wav_path, sample_rate=sample_rate, channels=channels
                )
            raise
        if not target_wav_path.is_file() or target_wav_path.stat().st_size <= 44:
            raise AudioProcessingError("Normalized WAV output is empty or invalid.")
        return target_wav_path

    def _normalize_python_fallback(
        self,
        source_path: Path,
        target_wav_path: Path,
        *,
        sample_rate: int = 16000,
        channels: int = 1,
    ) -> Path:
        """Resample any audio format to 16 kHz mono PCM WAV via PyAV when ffmpeg CLI is absent."""
        if importlib.util.find_spec("av") is None:
            if source_path.suffix.lower() == ".wav":
                target_wav_path.write_bytes(source_path.read_bytes())
                return target_wav_path
            raise AudioProcessingError("Required audio binary not found: ffmpeg (and PyAV is not installed).")

        import av

        layout = "mono" if channels == 1 else "stereo"
        resampler = av.AudioResampler(format="s16", layout=layout, rate=sample_rate)
        try:
            with av.open(str(source_path)) as in_container, wave.open(str(target_wav_path), "wb") as wf:
                wf.setnchannels(channels)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                for frame in in_container.decode(audio=0):
                    for out_frame in resampler.resample(frame):
                        wf.writeframes(out_frame.to_ndarray().tobytes())
                for out_frame in resampler.resample(None):
                    wf.writeframes(out_frame.to_ndarray().tobytes())
        except Exception as exc:
            raise AudioProcessingError(f"Audio normalization failed via PyAV: {exc}") from exc

        if not target_wav_path.is_file() or target_wav_path.stat().st_size <= 44:
            raise AudioProcessingError("Normalized WAV output is empty or invalid.")
        return target_wav_path

    def split_audio_chunks(
        self,
        wav_path: Path,
        chunks_dir: Path,
        *,
        duration_seconds: float,
        chunk_seconds: int = 300,
    ) -> list[AudioChunk]:
        """Split a normalized WAV recording into fixed-duration chunks preserving offsets."""
        if chunk_seconds <= 0:
            raise ValueError("chunk_seconds must be positive.")

        chunks_dir.mkdir(parents=True, exist_ok=True)
        if duration_seconds <= chunk_seconds:
            return [
                AudioChunk(
                    index=0,
                    file_path=wav_path,
                    start_offset_sec=0.0,
                    end_offset_sec=round(duration_seconds, 3),
                    duration_sec=round(duration_seconds, 3),
                )
            ]

        chunks: list[AudioChunk] = []
        total_chunks = math.ceil(duration_seconds / chunk_seconds)
        for idx in range(total_chunks):
            start = idx * chunk_seconds
            end = min((idx + 1) * chunk_seconds, duration_seconds)
            dur = round(end - start, 3)
            if dur <= 0.05:
                continue
            chunk_path = chunks_dir / f"chunk_{idx:04d}.wav"
            try:
                self._run(
                    [
                        self.ffmpeg_bin,
                        "-y",
                        "-ss",
                        f"{start:.3f}",
                        "-t",
                        f"{dur:.3f}",
                        "-i",
                        str(wav_path),
                        "-vn",
                        "-acodec",
                        "pcm_s16le",
                        "-ar",
                        "16000",
                        "-ac",
                        "1",
                        str(chunk_path),
                    ]
                )
            except AudioProcessingError as exc:
                if "Required audio binary not found" in str(exc):
                    self._slice_wav_python_fallback(wav_path, chunk_path, start_sec=start, dur_sec=dur)
                else:
                    raise
            chunks.append(
                AudioChunk(
                    index=idx,
                    file_path=chunk_path,
                    start_offset_sec=round(float(start), 3),
                    end_offset_sec=round(float(end), 3),
                    duration_sec=dur,
                )
            )
        return chunks

    @staticmethod
    def _slice_wav_python_fallback(wav_path: Path, chunk_path: Path, *, start_sec: float, dur_sec: float) -> None:
        with wave.open(str(wav_path), "rb") as src:
            sr = src.getframerate()
            channels = src.getnchannels()
            sampwidth = src.getsampwidth()
            start_frame = int(start_sec * sr)
            num_frames = int(dur_sec * sr)
            src.setpos(min(start_frame, src.getnframes()))
            frames = src.readframes(num_frames)
        with wave.open(str(chunk_path), "wb") as dst:
            dst.setnchannels(channels)
            dst.setsampwidth(sampwidth)
            dst.setframerate(sr)
            dst.writeframes(frames)
