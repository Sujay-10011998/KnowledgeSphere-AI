"""Page-aware, structure-preserving text chunking.

- Chunks never span a page (PDF "[Page N]" markers) or sheet ("[Sheet: X]"),
  so every chunk carries an exact page number / section for citations.
- Line breaks are kept: command lists, tables and bullet points stay readable
  for the LLM and in the UI.
- Chunk ends prefer a paragraph break, then a line break, then a sentence end,
  then a space; the next chunk overlaps the previous one by about `overlap`
  characters, starting on a word boundary.
"""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class TextChunk:
    text: str
    index: int
    page_number: int | None = None
    section: str | None = None


_MARKER = re.compile(r"^\[(?:Page (?P<page>\d+)|Sheet: (?P<sheet>[^\]]+))\]\s*$", re.MULTILINE)


def _normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [" ".join(line.split()) for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _segments(text: str) -> list[tuple[str, int | None, str | None]]:
    """Split text at page/sheet markers into (text, page_number, section)."""
    segments = []
    page: int | None = None
    section: str | None = None
    position = 0
    for match in _MARKER.finditer(text):
        if match.start() > position:
            segments.append((text[position:match.start()], page, section))
        if match.group("page"):
            page = int(match.group("page"))
        else:
            section = match.group("sheet").strip()
        position = match.end()
    segments.append((text[position:], page, section))
    return [(body.strip(), page, section) for body, page, section in segments if body.strip()]


def _find_end(text: str, start: int, chunk_size: int) -> int:
    hard_end = start + chunk_size
    if hard_end >= len(text):
        return len(text)
    floor = start + int(chunk_size * 0.6)
    for separator in ("\n\n", "\n", ". ", "? ", "! ", "; ", " "):
        boundary = text.rfind(separator, floor, hard_end)
        if boundary > start:
            return boundary + (1 if separator.strip() else 0)
    return hard_end


def _split_segment(text: str, chunk_size: int, overlap: int) -> list[str]:
    pieces = []
    start = 0
    while start < len(text):
        end = _find_end(text, start, chunk_size)
        piece = text[start:end].strip()
        if piece:
            pieces.append(piece)
        if end >= len(text):
            break
        next_start = max(start + 1, end - overlap)
        # Start the overlap on a word boundary, never mid-word.
        space = text.find(" ", next_start, end)
        newline = text.find("\n", next_start, end)
        candidates = [value for value in (space, newline) if value != -1]
        start = min(candidates) + 1 if candidates else end
    return pieces


def split_text(text: str, chunk_size: int = 1000, overlap: int = 200) -> list[TextChunk]:
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap must be non-negative and smaller than chunk_size")
    chunks: list[TextChunk] = []
    for body, page, section in _segments(_normalize(text)):
        for piece in _split_segment(body, chunk_size, overlap):
            chunks.append(TextChunk(text=piece, index=len(chunks), page_number=page, section=section))
    return chunks
