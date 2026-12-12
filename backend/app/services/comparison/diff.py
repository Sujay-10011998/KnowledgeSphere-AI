"""Exact paragraph-level diff of two documents, with word-level changes inside
changed paragraphs. Deterministic, covers the whole text, needs no AI."""
from __future__ import annotations

from dataclasses import dataclass, field
from difflib import SequenceMatcher
import re

from app.services.comparison.blocks import Block

# Unchanged paragraphs kept around each change, so it can be read in context.
CONTEXT = 1
MAX_ROWS = 2000
MAX_ROW_CHARS = 4000
# A changed paragraph must keep at least this share of its words; otherwise it
# is shown as one removed and one added paragraph.
PAIR_THRESHOLD = 0.4
# Pairing inside a large replaced region compares every pair; above this many
# comparisons it pairs paragraphs by position instead.
MAX_PAIRING_WORK = 4000

_TOKEN = re.compile(r"\w+|[^\w\s]+|\s+")


@dataclass
class DiffResult:
    rows: list[dict] = field(default_factory=list)
    added: int = 0
    removed: int = 0
    changed: int = 0
    unchanged: int = 0
    text_match: float = 1.0
    truncated: bool = False

    @property
    def identical(self) -> bool:
        return not (self.added or self.removed or self.changed)

    def to_dict(self) -> dict:
        return {
            "rows": self.rows,
            "stats": {"added": self.added, "removed": self.removed, "changed": self.changed, "unchanged": self.unchanged},
            "text_match": round(self.text_match, 4),
            "truncated": self.truncated,
        }


def _side(block: Block) -> dict:
    return {"text": block.text[:MAX_ROW_CHARS], "location": block.location}


def word_diff(left: str, right: str) -> tuple[list[list[str]], int]:
    """Segments [op, text] with op "=", "-" or "+", and how many characters match."""
    a, b = _TOKEN.findall(left), _TOKEN.findall(right)
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    segments: list[list[str]] = []
    matched = 0

    def add(op: str, text: str) -> None:
        if not text:
            return
        if segments and segments[-1][0] == op:
            segments[-1][1] += text
        else:
            segments.append([op, text])

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            text = "".join(a[i1:i2])
            matched += len(text.strip())
            add("=", text)
        else:
            add("-", "".join(a[i1:i2]))
            add("+", "".join(b[j1:j2]))
    return segments, matched


def _similarity(left: str, right: str) -> float:
    a, b = left.lower().split(), right.lower().split()
    if not a or not b:
        return 0.0
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    if matcher.real_quick_ratio() < PAIR_THRESHOLD or matcher.quick_ratio() < PAIR_THRESHOLD:
        return 0.0
    return matcher.ratio()


def _pair(left: list[Block], right: list[Block]) -> list[tuple[int | None, int | None]]:
    """Align the paragraphs of a replaced region: (i, j) changed, (i, None) removed, (None, j) added."""
    if len(left) * len(right) > MAX_PAIRING_WORK:
        candidates = [(i, i) for i in range(min(len(left), len(right)))]
        matches = [(i, j) for i, j in candidates if _similarity(left[i].key, right[j].key) >= PAIR_THRESHOLD]
    else:
        # In-order greedy alignment: each left paragraph takes the most similar
        # right paragraph after the last one taken.
        matches = []
        start = 0
        for i, block in enumerate(left):
            best, best_score = None, PAIR_THRESHOLD
            for j in range(start, len(right)):
                score = _similarity(block.key, right[j].key)
                if score >= best_score:
                    best, best_score = j, score
            if best is not None:
                matches.append((i, best))
                start = best + 1
    aligned: list[tuple[int | None, int | None]] = []
    i = j = 0
    for mi, mj in matches:
        aligned.extend((k, None) for k in range(i, mi))
        aligned.extend((None, k) for k in range(j, mj))
        aligned.append((mi, mj))
        i, j = mi + 1, mj + 1
    aligned.extend((k, None) for k in range(i, len(left)))
    aligned.extend((None, k) for k in range(j, len(right)))
    return aligned


def diff_blocks(left: list[Block], right: list[Block]) -> DiffResult:
    result = DiffResult()
    total = sum(len(block.key) for block in left) + sum(len(block.key) for block in right)
    matched = 0
    raw: list[dict] = []  # every row, before unchanged runs are folded

    matcher = SequenceMatcher(None, [block.key for block in left], [block.key for block in right], autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                a, b = left[i1 + offset], right[j1 + offset]
                matched += 2 * len(a.key)
                result.unchanged += 1
                raw.append({"kind": "same", "left": _side(a), "right": _side(b)})
            continue
        for i, j in _pair(left[i1:i2], right[j1:j2]):
            if i is not None and j is not None:
                a, b = left[i1 + i], right[j1 + j]
                segments, same_chars = word_diff(a.key, b.key)
                matched += 2 * same_chars
                result.changed += 1
                raw.append({"kind": "changed", "left": _side(a), "right": _side(b), "segments": segments})
            elif i is not None:
                result.removed += 1
                raw.append({"kind": "removed", "left": _side(left[i1 + i])})
            else:
                result.added += 1
                raw.append({"kind": "added", "right": _side(right[j1 + j])})

    result.text_match = 1.0 if total == 0 else min(1.0, matched / total)
    result.rows, result.truncated = _fold(raw)
    return result


def _fold(raw: list[dict]) -> tuple[list[dict], bool]:
    """Keep changes plus CONTEXT unchanged rows around each; fold the rest into "skip" rows."""
    keep = [False] * len(raw)
    for index, row in enumerate(raw):
        if row["kind"] != "same":
            for near in range(max(0, index - CONTEXT), min(len(raw), index + CONTEXT + 1)):
                keep[near] = True
    rows: list[dict] = []
    skipped = 0
    for index, row in enumerate(raw):
        if keep[index]:
            if skipped:
                rows.append({"kind": "skip", "count": skipped})
                skipped = 0
            rows.append(row)
        else:
            skipped += 1
        if len(rows) >= MAX_ROWS:
            return rows, True
    if skipped and rows:
        rows.append({"kind": "skip", "count": skipped})
    return rows, False
