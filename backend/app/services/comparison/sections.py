"""Find the sections of two documents and pair them up, so reordered or
renamed sections are compared with their counterpart instead of showing as
one deletion plus one addition."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
import math
import re

from app.ai.retrieval.relevance import STOPWORDS, TOKEN_PATTERN, _stem
from app.services.comparison.blocks import Block

MAX_SECTIONS = 300
MATCH_THRESHOLD = 0.35

_MARKDOWN = re.compile(r"^#{1,6}\s+\S")
_NUMBERED = re.compile(
    r"^(?:(?:section|article|chapter|part|clause|schedule|annex|appendix|exhibit)\s+[\w.-]+[.:]?"
    r"|§\s*\d[\w.]*|\d{1,2}(?:\.\d{1,2}){0,3}\.?|[IVXLC]{1,6}\.)\s+\S",
    re.IGNORECASE,
)
_NUMBER_PREFIX = re.compile(
    r"^(?:#{1,6}\s*|(?:section|article|chapter|part|clause|schedule|annex|appendix|exhibit)\s+[\w.-]+[.:]?\s*"
    r"|§\s*\d[\w.]*\s*|\d{1,2}(?:\.\d{1,2}){0,3}\.?\s*|[IVXLC]{1,6}\.\s*)",
    re.IGNORECASE,
)


@dataclass
class Section:
    title: str
    blocks: list[Block] = field(default_factory=list)
    index: int = 0

    @property
    def text(self) -> str:
        return "\n".join(block.key for block in self.blocks)

    @property
    def words(self) -> int:
        return sum(len(block.key.split()) for block in self.blocks)

    @property
    def location(self) -> str | None:
        return self.blocks[0].location if self.blocks else None


def is_heading(text: str, following: str | None) -> bool:
    words = text.split()
    if not words or len(text) > 120 or len(words) > 14:
        return False
    if _MARKDOWN.match(text):
        return True
    ends_like_sentence = text[-1] in ".;,!?"
    if _NUMBERED.match(text):
        # "1. Employees get 24 days of leave." is a list item, not a heading.
        return not (ends_like_sentence and len(words) > 6) and text[-1] not in ";,"
    letters = [char for char in text if char.isalpha()]
    if len(letters) >= 3 and text.upper() == text and len(words) <= 10 and not text.endswith((",", ";")):
        return True
    if len(words) <= 8 and not ends_like_sentence and not text.endswith(":") and following and len(following) >= 40:
        alpha = [word for word in words if word[:1].isalpha()]
        capitalized = [word for word in alpha if word[:1].isupper() or word.lower() in STOPWORDS]
        return bool(alpha) and len(capitalized) == len(alpha) and any(word[:1].isupper() for word in alpha)
    return False


def split_sections(blocks: list[Block]) -> tuple[list[Section], str]:
    """Sections and how they were found: "headings", "pages" or "none"."""
    headings = [
        index for index, block in enumerate(blocks)
        if is_heading(block.key, blocks[index + 1].key if index + 1 < len(blocks) else None)
    ]
    if len(headings) >= 2:
        sections: list[Section] = []
        if headings[0] > 0:
            sections.append(Section("Beginning", blocks[: headings[0]]))
        for position, start in enumerate(headings):
            end = headings[position + 1] if position + 1 < len(headings) else len(blocks)
            sections.append(Section(blocks[start].key, blocks[start + 1:end]))
        method = "headings"
    else:
        # No headings: fall back to pages (PDF, slides) or sheets.
        sections, method = [], "none"
        if blocks and all(block.location for block in blocks):
            by_location: dict[str, Section] = {}
            for block in blocks:
                label = block.location
                by_location.setdefault(label, Section(label[:1].upper() + label[1:])).blocks.append(block)
            if len(by_location) >= 2:
                sections, method = list(by_location.values()), "pages"
    sections = sections[:MAX_SECTIONS]
    for index, section in enumerate(sections):
        section.index = index
    return sections, method


def _terms(text: str) -> Counter:
    return Counter(_stem(token) for token in TOKEN_PATTERN.findall(text.lower()) if token not in STOPWORDS and len(token) > 1)


def title_key(title: str) -> str:
    return " ".join(_terms(_NUMBER_PREFIX.sub("", title, count=1)).elements())


def _cosine(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    dot = sum(count * b[term] for term, count in a.items() if term in b)
    norm = math.sqrt(sum(value * value for value in a.values())) * math.sqrt(sum(value * value for value in b.values()))
    return dot / norm if norm else 0.0


def _jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 0.0
    return len(a & b) / len(a | b)


def _text_match(left: str, right: str) -> float:
    a, b = left.lower().split()[:3000], right.lower().split()[:3000]
    if not a and not b:
        return 1.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def _longest_increasing(values: list[int]) -> set[int]:
    """Positions (in `values`) of one longest increasing subsequence."""
    import bisect

    tails: list[int] = []
    tail_positions: list[int] = []
    previous = [-1] * len(values)
    for position, value in enumerate(values):
        slot = bisect.bisect_left(tails, value)
        if slot == len(tails):
            tails.append(value)
            tail_positions.append(position)
        else:
            tails[slot] = value
            tail_positions[slot] = position
        previous[position] = tail_positions[slot - 1] if slot else -1
    chain: set[int] = set()
    position = tail_positions[-1] if tail_positions else -1
    while position != -1:
        chain.add(position)
        position = previous[position]
    return chain


def _summary(section: Section) -> dict:
    return {"title": section.title[:200], "index": section.index, "words": section.words, "location": section.location}


def match_sections(left: list[Section], right: list[Section]) -> list[dict]:
    """Pair sections by title and content; report each as same, changed, or in one document only."""
    left_terms = [_terms(section.text) for section in left]
    right_terms = [_terms(section.text) for section in right]
    left_titles = [title_key(section.title) for section in left]
    right_titles = [title_key(section.title) for section in right]

    candidates: list[tuple[float, int, int]] = []
    for i in range(len(left)):
        for j in range(len(right)):
            content = _cosine(left_terms[i], right_terms[j])
            if left_titles[i] and left_titles[i] == right_titles[j]:
                score = 0.5 + 0.5 * content
            else:
                score = 0.35 * _jaccard(set(left_titles[i].split()), set(right_titles[j].split())) + 0.65 * content
            if score >= MATCH_THRESHOLD:
                candidates.append((score, i, j))
    candidates.sort(key=lambda item: (-item[0], abs(item[1] - item[2])))
    left_pair: dict[int, int] = {}
    right_pair: dict[int, int] = {}
    scores: dict[int, float] = {}
    for score, i, j in candidates:
        if i not in left_pair and j not in right_pair:
            left_pair[i], right_pair[j], scores[i] = j, i, score

    ordered_left = sorted(left_pair)
    in_order = _longest_increasing([left_pair[i] for i in ordered_left])
    moved = {ordered_left[position] for position in range(len(ordered_left)) if position not in in_order}

    items: list[tuple[tuple, dict]] = []
    for i, section in enumerate(left):
        if i in left_pair:
            other = right[left_pair[i]]
            same = section.text == other.text
            item = {
                "status": "same" if same else "changed",
                "left": _summary(section),
                "right": _summary(other),
                "text_match": 1.0 if same else round(_text_match(section.text, other.text), 4),
                "moved": i in moved,
                "renamed": title_key(section.title) != title_key(other.title),
            }
        else:
            item = {"status": "only_left", "left": _summary(section), "right": None, "text_match": 0.0, "moved": False, "renamed": False}
        items.append(((i, 0, 0), item))
    for j, section in enumerate(right):
        if j in right_pair:
            continue
        # Place a section that exists only on the right after the left section
        # paired with its nearest earlier right-hand neighbour.
        anchor = -1
        for previous in range(j - 1, -1, -1):
            if previous in right_pair:
                anchor = right_pair[previous]
                break
        item = {"status": "only_right", "left": None, "right": _summary(section), "text_match": 0.0, "moved": False, "renamed": False}
        items.append(((anchor, 1, j), item))
    items.sort(key=lambda pair: pair[0])
    return [item for _, item in items]
