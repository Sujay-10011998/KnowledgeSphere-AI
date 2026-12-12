"""Write a document (memo, summary, policy brief...) from the user's documents.

Passages are retrieved with the shared RAG retrieval, numbered with
CitationService, and one LLM call writes Markdown citing them as [n]. Drafts
export to DOCX and PDF with a Sources section, reusing the converters of the
file-conversion feature.
"""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.ai.rag.citation_service import CitationService, Source
from app.ai.rag.rag_service import RAGService
from app.ai.retrieval.relevance import retrieve
from app.models.ai_outputs import Draft
from app.services import usage_service

CONTEXT_BUDGET = 9_000
SOURCE_CHARS = 1_500
LENGTHS = {
    "short": ("about 250 words", 6),
    "medium": ("about 500 words", 9),
    "long": ("about 900 words", 12),
}
TONES = {"neutral", "formal", "friendly", "concise", "persuasive", "technical"}

SYSTEM_PROMPT = """You write business documents grounded only in the numbered sources provided.
Write Markdown: a title as "# ", sections as "## ", short paragraphs and bullet lists where useful.
After every factual statement cite its source as [n] (e.g. [1] or [2][3]). Use only facts from the sources; never invent names, numbers, dates or policies.
If the sources do not cover something the instructions ask for, say so briefly instead of guessing. Do not add a sources list at the end."""


class DraftError(Exception):
    pass


def select_sources(db: Session, query: str, chunks: list, filenames: dict[int, str], length: str,
                   focus_document_ids: list[int] | None, embedding_service_factory=None) -> list[Source]:
    """Numbered sources for the draft, within CONTEXT_BUDGET characters."""
    if not chunks:
        return []
    _, limit = LENGTHS.get(length, LENGTHS["medium"])
    total = sum(len(chunk.chunk_text or "") for chunk in chunks)
    relevance: dict = {}
    if total <= CONTEXT_BUDGET:
        selected = sorted(chunks, key=lambda chunk: (chunk.document_id, chunk.chunk_index))
        relevance = {chunk.id: "high" for chunk in selected}
    else:
        found = retrieve(db, query, chunks, filenames=filenames, limit=limit, embedding_service_factory=embedding_service_factory)
        selected = [item.chunk for item in found.chunks]
        relevance = {item.chunk.id: item.relevance for item in found.chunks}
        if focus_document_ids:
            # Documents chosen on purpose are always represented.
            for document_id in focus_document_ids:
                if sum(1 for chunk in selected if chunk.document_id == document_id) < 2:
                    chosen = {chunk.id for chunk in selected}
                    extra = RAGService._sample_document_chunks(chunks, [document_id], budget=3)
                    selected.extend(chunk for chunk in extra if chunk.id not in chosen)
        if not selected:
            selected = RAGService._sample_document_chunks(chunks, list(filenames)[:5], budget=limit)
    kept, size = [], 0
    for chunk in selected:
        length_chars = min(len(chunk.chunk_text or ""), SOURCE_CHARS)
        if size + length_chars > CONTEXT_BUDGET and kept:
            break
        kept.append(chunk)
        size += length_chars
    sources = CitationService().build_sources(kept, filenames, relevance)
    for source in sources:
        if len(source.text) > SOURCE_CHARS:
            source.text = source.text[:SOURCE_CHARS].rsplit(" ", 1)[0] + " …"
    return sources


def build_prompt(title: str, instructions: str, sources: list[Source], length: str, tone: str) -> str:
    words, _ = LENGTHS.get(length, LENGTHS["medium"])
    blocks = []
    for source in sources:
        page = f", page {source.page_number}" if source.page_number else ""
        blocks.append(f"[{source.index}] {source.filename}{page}\n{source.text}")
    return (
        f"Title: {title}\nInstructions: {instructions}\nLength: {words}. Tone: {tone}.\n\n"
        "Sources:\n" + "\n\n".join(blocks)
    )


def write(db: Session, user, provider, title: str, instructions: str, sources: list[Source], length: str, tone: str) -> tuple[str, list[Source]]:
    """One LLM call; returns (Markdown with resolved citations, sources with cited flags)."""
    try:
        raw = provider.generate(SYSTEM_PROMPT, build_prompt(title, instructions, sources, length, tone))
    finally:
        usage = getattr(provider, "last_usage", None)
        if usage:
            usage_service.record(db, user, "draft", usage)
            provider.last_usage = None
    raw = re.sub(r"^```(?:markdown|md)?\s*|\s*```$", "", (raw or "").strip())
    if not raw.strip():
        raise DraftError("The AI returned an empty draft. Try again.")
    return CitationService().resolve(raw.strip(), sources)


def default_title(instructions: str) -> str:
    text = re.sub(r"\s+", " ", instructions).strip().rstrip(".")
    text = re.sub(r"^(please\s+)?(draft|write|create|prepare|produce|compose)\s+(me\s+)?(an?\s+|the\s+)?", "", text, flags=re.IGNORECASE)
    text = text[:1].upper() + text[1:] if text else "Draft"
    return text if len(text) <= 80 else text[:80].rsplit(" ", 1)[0] + "…"


def mark_cited(content: str, sources: list[dict]) -> list[dict]:
    """Update each source's `cited` flag after the user edited the content."""
    used = {int(number) for number in re.findall(r"\[(\d{1,3})\]", content or "")}
    return [{**source, "cited": source.get("index") in used} for source in sources or []]


def to_dict(draft: Draft, *, full: bool = True) -> dict:
    data = {
        "id": draft.id,
        "title": draft.title,
        "instructions": draft.instructions,
        "document_ids": draft.document_ids or [],
        "created_at": draft.created_at.isoformat() if draft.created_at else None,
    }
    if full:
        data["content"] = draft.content or ""
        data["sources"] = draft.sources or []
    else:
        preview = re.sub(r"[#*_>`\[\]\d]+", "", (draft.content or "")).strip()
        data["preview"] = re.sub(r"\s+", " ", preview)[:160]
    return data


# ------------------------------------------------------------------ export

def _sources_markdown(sources: list[dict]) -> str:
    cited = [source for source in sources if source.get("cited")] or sources
    if not cited:
        return ""
    lines = ["", "## Sources", ""]
    for source in sorted(cited, key=lambda item: item.get("index") or 0):
        page = f", p. {source['page_number']}" if source.get("page_number") else ""
        lines.append(f"- [{source.get('index')}] {source.get('filename', 'document')}{page}")
    return "\n".join(lines)


def export_markdown(draft: Draft) -> str:
    content = (draft.content or "").strip()
    if not content.lstrip().startswith("# "):
        content = f"# {draft.title}\n\n{content}"
    return content + "\n" + _sources_markdown(draft.sources or [])


def export_html(draft: Draft) -> str:
    from app.services.conversion.documents import markdown_to_html

    return markdown_to_html(export_markdown(draft))


def export_docx(draft: Draft) -> bytes:
    from app.services.conversion.documents import html_to_docx

    return html_to_docx(export_html(draft))


def export_pdf(draft: Draft) -> bytes:
    from app.services.conversion.documents import html_to_pdf

    return html_to_pdf(export_html(draft))
