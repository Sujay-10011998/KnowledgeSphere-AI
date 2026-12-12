import json
from pathlib import Path

from app.document_processing.extractors.base import BaseExtractor

MAX_LINES = 200_000


class JsonExtractor(BaseExtractor):
    """One `path: value` line per scalar, so keys stay searchable next to their values."""

    def extract(self, path: Path) -> str:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            # JSON Lines: one document per line.
            data = []
            for line in raw.splitlines():
                if line.strip():
                    try:
                        data.append(json.loads(line))
                    except json.JSONDecodeError as exc:
                        raise ValueError(f"Invalid JSON: {exc}") from exc
        lines: list[str] = []
        _flatten(data, "", lines)
        return "\n".join(lines[:MAX_LINES])


def _flatten(value, prefix: str, lines: list[str]) -> None:
    if len(lines) >= MAX_LINES:
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _flatten(item, f"{prefix}.{key}" if prefix else str(key), lines)
    elif isinstance(value, list):
        if value and all(not isinstance(item, (dict, list)) for item in value):
            lines.append(f"{prefix or 'items'}: {', '.join(_scalar(item) for item in value)}")
            return
        for index, item in enumerate(value):
            _flatten(item, f"{prefix}[{index}]", lines)
    else:
        lines.append(f"{prefix or 'value'}: {_scalar(value)}")


def _scalar(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)
