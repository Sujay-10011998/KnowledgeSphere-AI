"""Everything about a comparison that needs no AI, in one result."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
import time

from app.services.comparison.blocks import split_blocks
from app.services.comparison.diff import diff_blocks
from app.services.comparison.facts import compare_facts, extract_facts
from app.services.comparison.sections import match_sections, split_sections
from app.services.comparison.similarity import vocabulary_overlap

# At or above this exact-text match, two documents are treated as versions of
# one document: the diff leads, and the AI explains the changes.
VERSIONS_THRESHOLD = 0.35
DIGEST_CHARS = 7000


@dataclass
class ComparedText:
    key: str  # "document:12" or "upload"
    document_id: int | None
    filename: str
    text: str
    checksum: str | None = None

    @property
    def normalized(self) -> str:
        return " ".join((self.text or "").split())


def same_content(a: ComparedText, b: ComparedText) -> bool:
    if a.checksum and a.checksum == b.checksum:
        return True
    return bool(a.normalized) and a.normalized == b.normalized


def _scores(text_match: float, meaning: float | None, vocabulary: float) -> dict:
    return {"text_match": round(text_match, 4), "meaning": meaning, "vocabulary": round(vocabulary, 4)}


def analyze_pair(left: ComparedText, right: ComparedText, meaning: float | None, mode: str = "auto") -> dict:
    started = time.perf_counter()
    left_blocks, left_cut = split_blocks(left.text)
    right_blocks, right_cut = split_blocks(right.text)
    diff = diff_blocks(left_blocks, right_blocks)
    left_sections, left_method = split_sections(left_blocks)
    right_sections, right_method = split_sections(right_blocks)
    sections = match_sections(left_sections, right_sections) if left_sections and right_sections else []
    facts = compare_facts([extract_facts(left_blocks), extract_facts(right_blocks)])
    detected = "versions" if diff.text_match >= VERSIONS_THRESHOLD else "topics"
    return {
        "mode": detected if mode == "auto" else mode,
        "detected_mode": detected,
        "scores": _scores(diff.text_match, meaning, vocabulary_overlap(left.text or "", right.text or "")),
        "diff": {**diff.to_dict(), "truncated": diff.truncated or left_cut or right_cut},
        "sections": {
            "items": sections,
            "method": [left_method, right_method],
            "stats": _section_stats(sections),
        },
        "facts": facts,
        "duration_ms": int((time.perf_counter() - started) * 1000),
    }


def analyze_many(texts: list[ComparedText], meaning: dict[tuple[int, int], float | None]) -> dict:
    """Three or more documents: pairwise scores and one shared facts table."""
    started = time.perf_counter()
    blocks = [split_blocks(item.text)[0] for item in texts]
    pairs = []
    for i, j in combinations(range(len(texts)), 2):
        diff = diff_blocks(blocks[i], blocks[j])
        pairs.append({
            "a": i,
            "b": j,
            "scores": _scores(diff.text_match, meaning.get((i, j)), vocabulary_overlap(texts[i].text or "", texts[j].text or "")),
            "stats": diff.to_dict()["stats"],
        })
    return {
        "mode": "topics",
        "detected_mode": "topics",
        "pairs": pairs,
        "facts": compare_facts([extract_facts(item) for item in blocks]),
        "duration_ms": int((time.perf_counter() - started) * 1000),
    }


def _section_stats(items: list[dict]) -> dict:
    stats = {"same": 0, "changed": 0, "only_left": 0, "only_right": 0, "moved": 0}
    for item in items:
        stats[item["status"]] += 1
        stats["moved"] += int(item["moved"])
    return stats


def _clip(text: str, limit: int = 280) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def changes_digest(analysis: dict, names: list[str]) -> str:
    """The exact differences, as text for the AI to explain (not a source to cite)."""
    lines: list[str] = []
    facts = [row for row in analysis.get("facts", []) if row["status"] != "same"]
    if facts:
        lines.append("Values that differ:")
        for row in facts[:40]:
            values = "; ".join(
                f"{name}: {cell['value'] if cell else '(not stated)'}" for name, cell in zip(names, row["values"])
            )
            lines.append(f"- {row['label']} ({row['kind_label'].lower()}): {values}")
    diff = analysis.get("diff")
    if diff:
        stats = diff["stats"]
        lines.append(
            f"\nExact text diff from {names[0]} to {names[1]}: {stats['changed']} paragraphs changed, "
            f"{stats['added']} added, {stats['removed']} removed, {stats['unchanged']} unchanged."
        )
        for row in diff["rows"]:
            if row["kind"] == "changed":
                removed = " / ".join(text.strip() for op, text in row["segments"] if op == "-" and text.strip())
                added = " / ".join(text.strip() for op, text in row["segments"] if op == "+" and text.strip())
                lines.append(f"- Changed: \"{_clip(row['left']['text'])}\" -> \"{_clip(row['right']['text'])}\""
                             + (f" (removed: \"{_clip(removed, 80)}\"; added: \"{_clip(added, 80)}\")" if removed or added else ""))
            elif row["kind"] == "added":
                lines.append(f"- Added: \"{_clip(row['right']['text'])}\"")
            elif row["kind"] == "removed":
                lines.append(f"- Removed: \"{_clip(row['left']['text'])}\"")
            if sum(len(line) for line in lines) > DIGEST_CHARS:
                lines.append("- … more changes not listed")
                break
    sections = analysis.get("sections", {}).get("items", [])
    only = [item for item in sections if item["status"] in ("only_left", "only_right")]
    if only:
        lines.append("\nSections in only one document:")
        for item in only[:20]:
            side = item["left"] or item["right"]
            owner = names[0] if item["left"] else names[1]
            lines.append(f"- \"{_clip(side['title'], 100)}\" (only in {owner})")
    return "\n".join(lines).strip()
