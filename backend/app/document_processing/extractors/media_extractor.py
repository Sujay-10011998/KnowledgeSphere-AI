"""Audio and video: a timestamped transcript from the Whisper API (Groq, or any OpenAI-compatible server).

The transcript is split into one "page" per minute of media, so the chunker
gives every passage a page number and citations point at a moment:

    [Page 1]
    [00:00:00] Welcome everyone, let's start with the budget.
    [00:00:07] ...
    [Page 4]
    [00:03:15] The deadline moves to March.

Page N always covers minute N-1 (00:0N-1:00 to 00:0N-1:59), so the player can
seek to (N - 1) * 60 seconds; minutes without speech have no page.

The API accepts files up to 25 MB. Larger WAV files are split here (pure
Python); other large files and formats the API doesn't read (MOV, MKV) are
converted with ffmpeg when it is installed, else the document fails with a
message saying what to do.
"""
from __future__ import annotations

from dataclasses import dataclass
import io
import logging
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import wave

import httpx

from app.core.config import settings
from app.document_processing.extractors.base import BaseExtractor

logger = logging.getLogger(__name__)

AUDIO_EXTENSIONS = frozenset({".mp3", ".wav", ".m4a", ".ogg", ".oga", ".opus", ".flac", ".aac", ".mpga"})
VIDEO_EXTENSIONS = frozenset({".mp4", ".webm", ".mov", ".mkv", ".mpeg", ".m4v"})
MEDIA_EXTENSIONS = AUDIO_EXTENSIONS | VIDEO_EXTENSIONS
# The API reads these containers directly; MOV is MP4-like and MKV is WebM-like,
# so they are sent under those names (the server sniffs the content).
API_NAMES = {".mov": ".mp4", ".m4v": ".mp4", ".mkv": ".webm", ".oga": ".ogg", ".opus": ".ogg", ".aac": ".m4a"}
API_LIMIT_BYTES = 24 * 1024 * 1024  # stay under the 25 MB request limit
SEGMENT_SECONDS = 600
PAGE_SECONDS = 60
RETRYABLE = {429, 500, 502, 503, 504}

MEDIA_TYPES = {
    ".mp3": "audio/mpeg", ".mpga": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".ogg": "audio/ogg",
    ".oga": "audio/ogg", ".opus": "audio/ogg", ".flac": "audio/flac", ".aac": "audio/aac",
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime",
    ".mkv": "video/x-matroska", ".mpeg": "video/mpeg",
}


class TranscriptionError(RuntimeError):
    """Shown to the user as the document's processing error."""


@dataclass
class Segment:
    start: float
    text: str


def media_kind(filename: str) -> str | None:
    suffix = Path(filename).suffix.lower()
    if suffix in AUDIO_EXTENSIONS:
        return "audio"
    if suffix in VIDEO_EXTENSIONS:
        return "video"
    return None


def timestamp(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def format_transcript(segments: list[Segment], title: str = "", duration: float | None = None, language: str | None = None) -> str:
    """One `[Page N]` block per minute; every line starts with its `[hh:mm:ss]` time."""
    lines: list[str] = []
    current_page = None
    header_parts = [f"Transcript of {title}" if title else "Transcript"]
    if duration:
        header_parts.append(f"duration {timestamp(duration)}")
    if language:
        header_parts.append(f"language {language}")
    for segment in sorted(segments, key=lambda item: item.start):
        text = " ".join(segment.text.split())
        if not text:
            continue
        page = int(segment.start // PAGE_SECONDS) + 1
        if page != current_page:
            lines.append(f"[Page {page}]")
            if current_page is None:
                lines.append(" · ".join(header_parts))
            current_page = page
        lines.append(f"[{timestamp(segment.start)}] {text}")
    return "\n".join(lines)


def http_client() -> httpx.Client:
    """Module-level so tests can swap in a mock transport."""
    return httpx.Client(timeout=httpx.Timeout(600.0, connect=15.0))


def _transcribe_bytes(data: bytes, filename: str, offset: float = 0.0) -> tuple[list[Segment], float | None, str | None]:
    url = settings.openai_base_url.rstrip("/") + "/audio/transcriptions"
    suffix = Path(filename).suffix.lower()
    api_name = Path(filename).stem + API_NAMES.get(suffix, suffix)
    content_type = MEDIA_TYPES.get(Path(api_name).suffix, "application/octet-stream")
    last_error: Exception | None = None
    with http_client() as client:
        for attempt in range(3):
            try:
                response = client.post(
                    url,
                    headers={"Authorization": f"Bearer {settings.openai_api_key}"},
                    files={"file": (api_name, data, content_type)},
                    data={
                        "model": settings.transcription_model,
                        "response_format": "verbose_json",
                        "timestamp_granularities[]": "segment",
                    },
                )
            except httpx.HTTPError as exc:
                last_error = exc
                time.sleep(min(2 ** attempt, 8))
                continue
            if response.status_code in RETRYABLE and attempt < 2:
                retry_after = response.headers.get("retry-after", "")
                time.sleep(min(float(retry_after) if retry_after.replace(".", "", 1).isdigit() else 2 ** attempt, 30))
                continue
            if response.status_code >= 400:
                detail = ""
                try:
                    detail = response.json().get("error", {}).get("message", "")
                except Exception:
                    detail = response.text[:300]
                if response.status_code == 413:
                    raise TranscriptionError("The transcription service rejected the file as too large (25 MB limit).")
                raise TranscriptionError(f"Transcription failed (HTTP {response.status_code}){': ' + detail if detail else ''}")
            body = response.json()
            segments = [
                Segment(float(item.get("start") or 0) + offset, str(item.get("text") or ""))
                for item in body.get("segments") or []
            ]
            if not segments and body.get("text"):
                segments = [Segment(offset, str(body["text"]))]
            duration = body.get("duration")
            return segments, (float(duration) + offset if duration else None), body.get("language")
    raise TranscriptionError(f"The transcription service could not be reached: {last_error}")


def _wav_parts(data: bytes) -> list[tuple[bytes, float]]:
    """Split a WAV file into pieces under the API limit: [(wav bytes, start seconds)]."""
    with wave.open(io.BytesIO(data)) as source:
        params = source.getparams()
        frame_bytes = params.nchannels * params.sampwidth
        frames_per_part = max(1, (API_LIMIT_BYTES - 1024) // frame_bytes)
        parts = []
        position = 0
        while position < params.nframes:
            frames = source.readframes(frames_per_part)
            if not frames:
                break
            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as target:
                target.setparams(params)
                target.writeframes(frames)
            parts.append((buffer.getvalue(), position / params.framerate))
            position += len(frames) // frame_bytes
    return parts


def _ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


def _ffmpeg_parts(path: Path) -> list[tuple[bytes, float]]:
    """Mono 16 kHz MP3 in 10-minute pieces (about 2.4 MB each)."""
    with tempfile.TemporaryDirectory(prefix="ks-media-") as folder:
        pattern = str(Path(folder) / "part%04d.mp3")
        command = [
            _ffmpeg() or "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(path), "-vn",
            "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "32k",
            "-f", "segment", "-segment_time", str(SEGMENT_SECONDS), pattern,
        ]
        result = subprocess.run(command, capture_output=True, timeout=1800, check=False)
        if result.returncode != 0:
            message = result.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or ["unknown error"]
            raise TranscriptionError(f"The audio track could not be read: {message[0]}")
        files = sorted(Path(folder).glob("part*.mp3"))
        return [(item.read_bytes(), index * SEGMENT_SECONDS) for index, item in enumerate(files)]


def transcribe_file(path: Path, display_name: str | None = None) -> str:
    if not settings.transcription_enabled:
        raise TranscriptionError(
            "Audio and video transcription is turned off on this server (TRANSCRIPTION_ENABLED=false). "
            "Ask an administrator to enable it, then re-index this document."
        )
    if not settings.openai_api_key:
        raise TranscriptionError("Transcription needs an API key (OPENAI_API_KEY for the Whisper endpoint), which is not configured.")
    suffix = path.suffix.lower()
    size = path.stat().st_size
    needs_conversion = size > API_LIMIT_BYTES or suffix in {".mkv", ".mpeg"}
    if needs_conversion and suffix == ".wav" and size > API_LIMIT_BYTES:
        parts = [(data, start, "part.wav") for data, start in _wav_parts(path.read_bytes())]
    elif needs_conversion and _ffmpeg():
        parts = [(data, start, "part.mp3") for data, start in _ffmpeg_parts(path)]
    elif size > API_LIMIT_BYTES:
        raise TranscriptionError(
            f"This file is {size / (1024 * 1024):.0f} MB; the transcription service accepts up to 25 MB per file. "
            "Install ffmpeg on the server (it is then split automatically), or upload a shorter or compressed "
            "recording (e.g. MP3 or M4A of the audio only)."
        )
    else:
        parts = [(path.read_bytes(), 0.0, path.name)]
    segments: list[Segment] = []
    duration = None
    language = None
    for data, start, name in parts:
        part_segments, part_duration, part_language = _transcribe_bytes(data, name, start)
        segments.extend(part_segments)
        duration = part_duration or duration
        language = language or part_language
    return format_transcript(segments, display_name or "", duration, language)


class MediaExtractor(BaseExtractor):
    """Speech in audio and video files, transcribed with timestamps."""

    def extract(self, path: Path) -> str:
        return transcribe_file(path)
