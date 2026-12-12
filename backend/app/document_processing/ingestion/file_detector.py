from pathlib import Path

from app.document_processing.ingestion.file_registry import SUPPORTED_EXTENSIONS


def detect_extension(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported file type: {suffix or 'unknown'}")
    return suffix
