from pathlib import Path


def validate_filename(filename: str) -> str:
    name = Path(filename or "").name
    if not name or name in {".", ".."}:
        raise ValueError("A valid filename is required")
    return name