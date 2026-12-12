"""Turns retrieved chunks into numbered sources and resolves [n] citations."""
from __future__ import annotations

from dataclasses import dataclass
import re

_CITATION = re.compile(r"\[(\d{1,3})\]")
_MULTI_CITATION = re.compile(r"\[(\d{1,3}(?:\s*,\s*\d{1,3})+)\]")
# Some models (gpt-oss) cite as 【1】, 【1, 2】, 【1†L3-L5】 or ［1］: rewritten to [1].
_LENTICULAR_CITATION = re.compile(r"[【［]\s*(\d{1,3}(?:\s*[,，、]\s*\d{1,3})*)\s*(?:†[^】］]*)?[】］]")


def _normalize_citations(text: str) -> str:
    return _LENTICULAR_CITATION.sub(
        lambda match: "".join(f"[{number.strip()}]" for number in re.split(r"[,，、]", match.group(1))), text,
    )


_CODE = re.compile(r"(```[\s\S]*?```|`[^`\n]*`)")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?\u0964\u3002])\s+|\n+")
_RELEVANCE_ORDER = {"high": 0, "medium": 1, "low": 2}


@dataclass
class Source:
    index: int
    document_id: int
    filename: str
    page_number: int | None
    chunk_indexes: list[int]
    text: str
    relevance: str = "medium"
    cited: bool = False
    # The sentence of this passage that best supports the answer (highlighted in the viewer).
    highlight: str | None = None

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "document_id": self.document_id,
            "filename": self.filename,
            "page_number": self.page_number,
            "chunk_index": self.chunk_indexes[0] if self.chunk_indexes else None,
            "excerpt": self.text,
            "relevance": self.relevance,
            "cited": self.cited,
            "highlight": self.highlight,
        }


def _join_overlapping(left: str, right: str) -> str:
    """Join consecutive chunks, dropping the text they share (chunk overlap)."""
    limit = min(len(left), len(right), 400)
    for size in range(limit, 20, -1):
        if left.endswith(right[:size]):
            return left + right[size:]
    return f"{left}\n{right}"


class CitationService:
    def build_sources(self, items, filenames: dict[int, str], relevance: dict | None = None) -> list[Source]:
        """Number the retrieved chunks, merging adjacent chunks of one document.

        `items` is ordered by relevance; merged sources keep the position of
        their best chunk. `relevance` maps chunk id -> relevance label.
        """
        relevance = relevance or {}
        groups: list[list[object]] = []
        for chunk in items:
            for group in groups:
                if group[0].document_id == chunk.document_id and any(
                    abs(member.chunk_index - chunk.chunk_index) == 1 for member in group
                ) and (group[0].page_number == chunk.page_number):
                    group.append(chunk)
                    break
            else:
                groups.append([chunk])
        sources = []
        for number, group in enumerate(groups, start=1):
            ordered = sorted(group, key=lambda member: member.chunk_index)
            text = (ordered[0].chunk_text or "").strip()
            for member in ordered[1:]:
                text = _join_overlapping(text, (member.chunk_text or "").strip())
            labels = [relevance.get(member.id, "medium") for member in group]
            sources.append(Source(
                index=number,
                document_id=group[0].document_id,
                filename=filenames.get(group[0].document_id, "document"),
                page_number=ordered[0].page_number,
                chunk_indexes=[member.chunk_index for member in ordered],
                text=text,
                relevance=min(labels, key=lambda label: _RELEVANCE_ORDER.get(label, 1)),
            ))
        return sources

    def resolve(self, answer: str, sources: list[Source]) -> tuple[str, list[Source]]:
        """Mark cited sources and drop citation numbers that do not exist."""
        valid = {source.index for source in sources}
        used: set[int] = set()

        def keep(match: re.Match) -> str:
            number = int(match.group(1))
            if number in valid:
                used.add(number)
                return match.group(0)
            return ""

        # Leave code untouched: "${items[1]}" in a code block is not a citation.
        parts = _CODE.split(answer)
        cleaned = "".join(
            part if index % 2 else _CITATION.sub(keep, _MULTI_CITATION.sub(
                lambda match: "".join(f"[{number.strip()}]" for number in match.group(1).split(",")),
                _normalize_citations(part),
            ))
            for index, part in enumerate(parts)
        )
        for source in sources:
            source.cited = source.index in used
        return cleaned, sources

    @staticmethod
    def annotate_highlights(answer: str, sources: list[Source]) -> None:
        """For each cited source, find the sentence of its passage that best supports the
        answer sentences citing it, so the viewer can highlight that sentence."""
        from app.ai.retrieval.relevance import content_terms

        prose = _CODE.sub(" ", answer)
        claims: dict[int, set[str]] = {}
        for sentence in _SENTENCE_SPLIT.split(prose):
            numbers = {int(number) for number in _CITATION.findall(sentence)}
            if not numbers:
                continue
            terms = set(content_terms(_CITATION.sub(" ", sentence)))
            for number in numbers:
                claims.setdefault(number, set()).update(terms)
        for source in sources:
            claim_terms = claims.get(source.index)
            if not source.cited or not claim_terms or not source.text:
                continue
            best, best_score = None, 0.0
            for candidate in _SENTENCE_SPLIT.split(source.text):
                candidate = " ".join(candidate.split())
                if len(candidate) < 15:
                    continue
                terms = set(content_terms(candidate))
                if not terms:
                    continue
                score = len(terms & claim_terms) / ((len(terms) * len(claim_terms)) ** 0.5)
                if score > best_score:
                    best, best_score = candidate, score
            if best and best_score >= 0.2:
                source.highlight = best[:300]

    @staticmethod
    def document_citations(sources: list[Source]) -> list[dict]:
        """One entry per document, for clients that list documents only."""
        citations: list[dict] = []
        for source in sources:
            if all(item["document_id"] != source.document_id for item in citations):
                citations.append({
                    "document_id": source.document_id,
                    "filename": source.filename,
                    "page_number": source.page_number,
                })
        return citations
