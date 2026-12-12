"""Converted files, kept for a short while so they can be downloaded or added
to the knowledge base without uploading them again.

Each result is two files in the conversions folder: <id>.bin and <id>.json
(owner, file name, type). Only the person who converted a file can read it,
and results older than the retention period are deleted.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import logging
from pathlib import Path
import re
import time
from uuid import uuid4

from app.core.config import settings

logger = logging.getLogger(__name__)
_ID = re.compile(r"^[0-9a-f]{32}$")


@dataclass
class StoredResult:
    id: str
    owner_id: int
    filename: str
    media_type: str
    target: str
    size_bytes: int
    source_filename: str
    engine: str
    note: str | None
    created_at: float

    @property
    def expires_at(self) -> float:
        return self.created_at + settings.conversion_result_ttl_minutes * 60


def directory() -> Path:
    path = Path(settings.conversion_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def save(owner_id: int, filename: str, data: bytes, media_type: str, target: str, source_filename: str, engine: str, note: str | None) -> StoredResult:
    cleanup()
    result = StoredResult(uuid4().hex, owner_id, filename, media_type, target, len(data), source_filename, engine, note, time.time())
    folder = directory()
    (folder / f"{result.id}.bin").write_bytes(data)
    (folder / f"{result.id}.json").write_text(json.dumps(asdict(result)), encoding="utf-8")
    return result


def load(result_id: str, owner_id: int) -> tuple[StoredResult, Path] | None:
    """The result and its data file, or None if it doesn't exist, expired or isn't theirs."""
    if not _ID.match(result_id or ""):
        return None
    folder = directory()
    meta_path, data_path = folder / f"{result_id}.json", folder / f"{result_id}.bin"
    try:
        result = StoredResult(**json.loads(meta_path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return None
    if result.owner_id != owner_id or not data_path.exists():
        return None
    if result.expires_at < time.time():
        delete(result_id)
        return None
    return result, data_path


def delete(result_id: str) -> None:
    if not _ID.match(result_id or ""):
        return
    for suffix in (".bin", ".json"):
        try:
            (directory() / f"{result_id}{suffix}").unlink(missing_ok=True)
        except OSError:
            pass


def cleanup() -> None:
    """Delete expired results (and any orphaned data files)."""
    cutoff = time.time() - settings.conversion_result_ttl_minutes * 60
    try:
        for path in directory().iterdir():
            if path.suffix in {".bin", ".json"} and path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Could not clean up converted files: %s", exc)
