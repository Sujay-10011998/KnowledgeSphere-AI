"""Split extracted document text into paragraphs ("blocks") that know their page."""
from __future__ import annotations

from dataclasses import dataclass
import re

# Location markers written by the extractors: [Page 3], [Sheet: Q1].
_MARKER = re.compile(r"^\[(?:Page (?P<page>\d+)|Sheet: (?P<sheet>[^\]]+))\]$")
_SENTENCE_END = re.compile(r"[.!?:;\"')\]]$")
_LIST_START = re.compile(r"^(?:[-*•▪◦]|\(?[0-9a-zA-Z]{1,3}[.)])\s")

MAX_BLOCKS = 8000
MAX_BLOCK_CHARS = 6000


@dataclass
class Block:
    text: str
    page: int | None = None
    sheet: str | None = None

    @property
    def key(self) -> str:
        """Whitespace-insensitive form used to decide whether two blocks are equal."""
        return " ".join(self.text.split())

    @property
    def location(self) -> str | None:
        if self.page is not None:
            return f"page {self.page}"
        if self.sheet:
            return f"sheet {self.sheet}"
        return None


def split_blocks(text: str, limit: int = MAX_BLOCKS) -> tuple[list[Block], bool]:
    """Paragraphs of `text` in order, and whether `limit` cut the list short.

    Lines that a PDF wrapped mid-sentence are joined back together, so a
    re-flowed paragraph does not show up as a change.
    """
    blocks: list[Block] = []
    page: int | None = None
    sheet: str | None = None
    current: list[str] = []

    def flush() -> None:
        if current:
            joined = " ".join(current).strip()
            if joined:
                blocks.append(Block(joined[:MAX_BLOCK_CHARS], page, sheet))
            current.clear()

    truncated = False
    for raw in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if len(blocks) >= limit:
            truncated = True
            break
        line = " ".join(raw.split())
        marker = _MARKER.match(line)
        if marker:
            flush()
            if marker.group("page"):
                page, sheet = int(marker.group("page")), None
            else:
                sheet, page = marker.group("sheet"), None
            continue
        if not line:
            flush()
            continue
        if current and _continues(current[-1], line):
            current.append(line)
        else:
            flush()
            current.append(line)
    flush()
    return blocks[:limit], truncated or len(blocks) > limit


def _continues(previous: str, line: str) -> bool:
    """True when `line` looks like the wrapped continuation of `previous`."""
    if _SENTENCE_END.search(previous) or _LIST_START.match(line):
        return False
    return line[:1].islower()
