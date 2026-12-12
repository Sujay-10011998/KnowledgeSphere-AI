"""Reading, validating and storing uploaded files (new documents and new versions)."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import mimetypes
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile

from app.core.config import settings
from app.document_processing.extractors.media_extractor import MEDIA_TYPES
from app.document_processing.ingestion.file_registry import FILE_TYPES, MEDIA_EXTENSIONS, validate_content


@dataclass
class StoredUpload:
    filename: str
    suffix: str
    data: bytes
    checksum: str
    content_type: str


def size_limit_mb(suffix: str) -> int:
    """Audio and video have their own limit (MAX_MEDIA_SIZE_MB)."""
    return settings.max_media_size_mb if suffix in MEDIA_EXTENSIONS else settings.max_upload_size_mb


def content_type_for(filename: str, declared: str | None = None) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix in MEDIA_TYPES:
        # Browsers label some media vaguely (or not at all); players need the real type.
        return MEDIA_TYPES[suffix]
    if declared and declared != "application/octet-stream":
        return declared
    return mimetypes.guess_type(filename)[0] or "application/octet-stream"


def validated(filename: str, data: bytes, declared_type: str | None = None) -> StoredUpload:
    """Check bytes from any source (upload, URL, connector) like an upload."""
    filename = Path(filename or "").name.strip()
    suffix = Path(filename).suffix.lower()
    if suffix not in FILE_TYPES:
        allowed = ", ".join(sorted(FILE_TYPES))
        raise HTTPException(415, f"File type {suffix or '(none)'} is not supported. Supported: {allowed}")
    limit = size_limit_mb(suffix)
    if len(data) > limit * 1024 * 1024:
        raise HTTPException(413, f"Upload exceeds the {limit} MB limit")
    if not data:
        raise HTTPException(422, "The uploaded file is empty")
    problem = validate_content(data, suffix)
    if problem:
        raise HTTPException(415, problem)
    return StoredUpload(filename, suffix, data, sha256(data).hexdigest(), content_type_for(filename, declared_type))


def read_upload(file: UploadFile) -> StoredUpload:
    filename = Path(file.filename or "").name.strip()
    suffix = Path(filename).suffix.lower()
    if suffix not in FILE_TYPES:
        allowed = ", ".join(sorted(FILE_TYPES))
        raise HTTPException(415, f"File type {suffix or '(none)'} is not supported. Supported: {allowed}")
    limit = size_limit_mb(suffix)
    max_bytes = limit * 1024 * 1024
    data = file.file.read(max_bytes + 1)
    file.file.close()
    if len(data) > max_bytes:
        raise HTTPException(413, f"Upload exceeds the {limit} MB limit")
    return validated(filename, data, file.content_type)


def store(upload: StoredUpload) -> Path:
    directory = Path(settings.upload_dir)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{uuid4().hex}{upload.suffix}"
    target.write_bytes(upload.data)
    return target
