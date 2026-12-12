"""Retrieval-augmented generation over the user's authorized documents.

    question ──► intent detection (question / summary / comparison)
             ──► query condensation (follow-ups → standalone query, via the LLM)
             ──► hybrid retrieval (Chroma vectors + BM25) → relevance gate → rerank
             ──► numbered sources (adjacent chunks merged)
             ──► grounded generation with [n] citations
             ──► citation resolution + confidence
"""
from __future__ import annotations

from dataclasses import dataclass, field
import logging
import re
import time

from collections.abc import Iterator

from app.ai.llm_provider import is_rate_limited, provider_error_detail
from app.ai.rag.citation_service import CitationService, Source
from app.ai.rag.prompt_templates import (
    ANSWER_SYSTEM_PROMPT,
    CONDENSE_SYSTEM_PROMPT,
    FOLLOW_UPS_MARKER,
    INSUFFICIENT_EVIDENCE,
    PLAN_SYSTEM_PROMPT,
    TRANSLATE_SYSTEM_PROMPT,
    build_answer_prompt,
    build_condense_prompt,
)
from app.core.tracing import span
from app.ai.retrieval.relevance import content_terms, retrieve
from app.core.config import settings

logger = logging.getLogger(__name__)

SUMMARY_PHRASES = ("summarize", "summarise", "summary", "summaries", "brief overview", "overview of", "tl;dr", "tldr", "key points", "main points", "key takeaways")
COMPARISON_PHRASES = ("compare", "comparison", "difference between", "differences between", " vs ", " vs. ", "versus", "contrast")
# Words of a summary request that say *how* to summarize, not *what*.
SUMMARY_FILLER = frozenset(content_terms(
    "summarize summarise summary summaries brief briefly overview key main points point short quick "
    "uploaded upload content contents everything each entire whole concise bullet bullets all my "
    "highlights takeaways tldr"
))
REFERENTIAL = re.compile(
    r"\b(it|its|this|that|these|those|they|them|their|he|she|above|previous|same|more|else|also|again|"
    r"first|second|third|last|former|latter|one|ones|other|another)\b",
    re.IGNORECASE,
)


# Questions about the document collection itself ("what docs are uploaded?",
# "how many files do I have?") rather than about what the documents say.
INVENTORY_NOUNS = re.compile(r"\b(docs?|documents?|files?|uploads?|uploaded|pdfs?|library|knowledge\s*base)\b", re.IGNORECASE)
INVENTORY_FILLER = frozenset(content_terms(
    "uploaded upload many count number name names title titles available stored indexed exist existing kind kinds "
    "type types currently present library knowledge base have has all total recent recently latest newest added "
    "access accessible see search searchable pdfs"
))
MAX_INVENTORY_ROWS = 100
MAX_INVENTORY_SOURCES = 20
_STATUS_LABELS = {
    "completed": "Ready", "indexing": "Ready (still indexing)", "queued": "Processing", "processing": "Processing",
    "uploaded": "Processing", "failed": "Failed",
}


def is_inventory_question(question: str) -> bool:
    """True for questions about which documents exist, not about their content.

    "Which documents mention docker?" names a topic ("docker"), so it is a
    content question and goes to retrieval.
    """
    if not INVENTORY_NOUNS.search(question):
        return False
    return all(term in INVENTORY_FILLER for term in content_terms(question))


# Words of a request that say what to *do* with the documents, not what they
# are about: "find information across my knowledge base", "explain a complex
# document", "compare authorized documents". A request made only of these has no
# topic to search for, so it is about the documents as a whole.
GENERIC_REQUEST_TERMS = SUMMARY_FILLER | INVENTORY_FILLER | frozenset(content_terms(
    "find information info across knowledge base doc docs document documents file files explain explained "
    "complex complicated compare comparison authorized authorised show tell give about explore search look "
    "anything something stuff contain contains contained inside describe describing detail details detailed "
    "understand help simple simply plain language what whats please can could would me us "
    "select selected selection choose chosen pick picked current given provided attached attachment this"
))
# Untargeted overviews read a sample of each document; past this many documents
# the prompt would exceed the provider's per-minute token limit.
MAX_OVERVIEW_DOCUMENTS = 6


# Scripts whose questions are translated to English for retrieval (the
# embedding model and keyword search are English); the answer keeps the
# user's language. Latin-script languages are answered in their language by
# the prompt rule, without translation.
_SCRIPTS = (
    ("Devanagari", 0x0900, 0x097F), ("Bengali", 0x0980, 0x09FF), ("Gurmukhi", 0x0A00, 0x0A7F),
    ("Gujarati", 0x0A80, 0x0AFF), ("Odia", 0x0B00, 0x0B7F), ("Tamil", 0x0B80, 0x0BFF),
    ("Telugu", 0x0C00, 0x0C7F), ("Kannada", 0x0C80, 0x0CFF), ("Malayalam", 0x0D00, 0x0D7F),
    ("Arabic", 0x0600, 0x06FF), ("Cyrillic", 0x0400, 0x04FF), ("Greek", 0x0370, 0x03FF),
    ("Hebrew", 0x0590, 0x05FF), ("Thai", 0x0E00, 0x0E7F), ("Hangul", 0xAC00, 0xD7AF),
    ("Japanese", 0x3040, 0x30FF), ("Chinese", 0x4E00, 0x9FFF),
)


def detect_script(text: str) -> str | None:
    """The non-Latin script most of the question's letters are written in, if any."""
    counts: dict[str, int] = {}
    letters = 0
    for char in text:
        if not char.isalpha():
            continue
        letters += 1
        code = ord(char)
        for name, low, high in _SCRIPTS:
            if low <= code <= high:
                counts[name] = counts.get(name, 0) + 1
                break
    if not counts or not letters:
        return None
    name, count = max(counts.items(), key=lambda item: item[1])
    return name if count / letters >= 0.3 else None


def split_follow_ups(raw: str) -> tuple[str, list[str]]:
    """The answer without its follow-up block, and up to 3 follow-up questions."""
    marker = raw.find(FOLLOW_UPS_MARKER)
    if marker < 0:
        match = re.search(r"\n\s*(?:\*\*|#+\s*)?follow[- ]?up questions?:?\s*(?:\*\*)?:?\s*\n", raw, re.IGNORECASE)
        if not match:
            return raw, []
        answer, tail = raw[:match.start()], raw[match.end():]
    else:
        answer, tail = raw[:marker], raw[marker + len(FOLLOW_UPS_MARKER):]
    questions = []
    for line in tail.splitlines():
        line = re.sub(r"^\s*(?:[-*\u2022]|\d+[.)])\s*", "", line).strip().strip('"').strip()
        if 6 <= len(line) <= 200 and FOLLOW_UPS_MARKER not in line:
            questions.append(line)
    return answer.rstrip(), questions[:3]


def is_generic_request(question: str) -> bool:
    """True when the question names no topic ("Find information across my knowledge base")."""
    return all(term in GENERIC_REQUEST_TERMS for term in content_terms(question))


def detect_intent(question: str) -> str:
    normalized = f" {question.strip().lower()} "
    if any(phrase in normalized for phrase in SUMMARY_PHRASES):
        return "summary"
    if any(phrase in normalized for phrase in COMPARISON_PHRASES):
        return "comparison"
    if is_inventory_question(question):
        return "inventory"
    return "question"


def _size(size: int | None) -> str:
    size = size or 0
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return ""


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|").replace("[", "\\[").replace("]", "\\]")


def inventory_answer(documents: list, started: float) -> RAGAnswer:
    """List the documents the user can search, straight from their records (no AI)."""
    ordered = sorted(documents, key=lambda item: item.created_at or 0, reverse=True)
    retrieval = {
        "intent": "inventory", "query": "", "rewritten": False, "mode": "document_list", "vector_store": None,
        "reranked": False, "documents_searched": len(ordered), "candidates": len(ordered), "passages_used": 0,
        "duration_ms": int((time.perf_counter() - started) * 1000),
    }
    if not ordered:
        return RAGAnswer(
            "You don't have any documents yet. Upload files on the **Upload** page and they become searchable here.",
            [], "high", [], retrieval,
        )
    count = len(ordered)
    lines = [
        f"You can search **{count}** document{'s' if count != 1 else ''}, newest first:",
        "",
        "| # | Document | Type | Size | Uploaded | Status |",
        "|---|---|---|---|---|---|",
    ]
    for number, document in enumerate(ordered[:MAX_INVENTORY_ROWS], start=1):
        name = document.filename or "Untitled"
        suffix = name.rsplit(".", 1)[-1].upper() if "." in name else "—"
        uploaded = document.created_at.strftime("%Y-%m-%d") if getattr(document, "created_at", None) else "—"
        status = _STATUS_LABELS.get(document.status, document.status.capitalize() if document.status else "—")
        lines.append(f"| {number} | [{_cell(name)}](/documents/{document.id}) | {suffix} | {_size(document.size_bytes)} | {uploaded} | {status} |")
    if count > MAX_INVENTORY_ROWS:
        lines.append(f"\n…and {count - MAX_INVENTORY_ROWS} more. See the **Documents** page for the full list.")
    lines.append("\nAsk about any of them, for example *\"Summarize " + _cell(ordered[0].filename or "the first one") + "\"*.")
    limitations = []
    pending = [document.filename for document in ordered if document.status in {"queued", "processing", "uploaded"}]
    if pending:
        limitations.append("Still processing, not searchable yet: " + ", ".join(pending[:10]))

    # One source per document, so a follow-up ("summarize the second one") knows which documents were meant.
    sources = []
    for number, document in enumerate(ordered[:MAX_INVENTORY_SOURCES], start=1):
        text = re.sub(r"^\[(?:Page \d+|Sheet: [^\]]+)\]\s*$", "", document.extracted_text or "", flags=re.MULTILINE)
        excerpt = " ".join(text.split())[:300]
        sources.append(Source(
            index=number, document_id=document.id, filename=document.filename, page_number=None,
            chunk_indexes=[], text=excerpt, relevance="high", cited=True,
        ))
    return RAGAnswer("\n".join(lines), sources, "high", limitations, retrieval)


@dataclass
class Turn:
    role: str
    content: str


@dataclass
class RAGAnswer:
    answer: str
    sources: list[Source]
    confidence: str  # high | medium | low | none
    evidence_limitations: list[str] = field(default_factory=list)
    retrieval: dict = field(default_factory=dict)
    # Extra answer metadata: follow_ups, tabular result, faq id, cache info...
    extra: dict = field(default_factory=dict)

    @property
    def cited_sources(self) -> list[Source]:
        cited = [source for source in self.sources if source.cited]
        return cited or self.sources

    def to_metadata(self) -> dict:
        return {
            "citations": CitationService.document_citations(self.cited_sources),
            "sources": [source.to_dict() for source in self.sources],
            "confidence": self.confidence,
            "retrieval": self.retrieval,
            **self.extra,
        }


@dataclass
class PreparedAnswer:
    question: str
    intent: str
    sources: list[Source]
    retrieval: dict
    limitations: list[str]
    started: float
    prompt: str | None = None
    early: RAGAnswer | None = None  # set when no generation is needed
    follow_ups: bool = False  # the prompt asks for follow-up questions after the answer
    hidden_tail: str = ""  # streamed text after the follow-ups marker (not shown while streaming)


class RAGService:
    def __init__(self, db, llm_provider_factory, embedding_service_factory=None) -> None:
        self.db = db
        self.llm_provider_factory = llm_provider_factory
        self.embedding_service_factory = embedding_service_factory
        self.citations = CitationService()
        self._llm = None
        # (operation, usage) of every LLM call this service made, for cost tracking.
        self.usage_calls: list[tuple[str, dict]] = []

    # ------------------------------------------------------------- helpers
    def _get_llm(self):
        if self._llm is None:
            self._llm = self.llm_provider_factory()
        return self._llm

    def _retrieve(self, query: str, chunks, filenames, limit: int):
        with span("rag.retrieve", query_chars=len(query), candidates=len(chunks), limit=limit):
            return self._retrieve_unwrapped(query, chunks, filenames, limit)

    def _retrieve_unwrapped(self, query: str, chunks, filenames, limit: int):
        return retrieve(
            self.db,
            query,
            chunks,
            filenames=filenames,
            limit=limit,
            embedding_service_factory=self.embedding_service_factory,
        )

    @staticmethod
    def _history_text(history: list[Turn], limit: int = 6) -> str:
        # Leave out questions that were refused, with their refusal: a refusal in
        # the history talks the model into refusing again, and a question left
        # without its reply gets answered in place of the new one.
        turns: list[Turn] = []
        for turn in history:
            if turn.role == "assistant" and turn.content.strip().startswith(INSUFFICIENT_EVIDENCE):
                if turns and turns[-1].role == "user":
                    turns.pop()
                continue
            turns.append(turn)
        lines = []
        for turn in turns[-limit:]:
            content = re.sub(r"\[\d{1,3}\]|\[document_id=\d+\]", "", turn.content).strip()
            if turn.role == "assistant" and len(content) > 600:
                content = content[:600].rsplit(" ", 1)[0] + " …"
            lines.append(f"{turn.role}: {content}")
        return "\n".join(lines)

    def condense_query(self, question: str, history: list[Turn]) -> str:
        """Rewrite a follow-up ("how do I stop it?") into a standalone query."""
        if not history or not settings.query_rewrite_enabled:
            return question
        words = question.split()
        if len(words) > 14 and not REFERENTIAL.search(question):
            return question
        try:
            rewritten = self._get_llm().generate(
                CONDENSE_SYSTEM_PROMPT,
                build_condense_prompt(question, self._history_text(history, limit=4)),
            ).strip().strip('"').strip()
        except Exception:
            logger.info("Query condensation unavailable; using the question as-is", exc_info=True)
            return question
        rewritten = rewritten.splitlines()[0].strip() if rewritten else ""
        if not rewritten or len(rewritten) > 500 or INSUFFICIENT_EVIDENCE.lower()[:20] in rewritten.lower():
            return question
        return rewritten

    def translate_query(self, question: str) -> str | None:
        """English version of a question asked in another script (for retrieval)."""
        try:
            text = self._get_llm().generate(TRANSLATE_SYSTEM_PROMPT, question).strip().strip('"').strip()
        except Exception:
            logger.info("Query translation unavailable; searching with the original question", exc_info=True)
            return None
        finally:
            self._record_usage("translate")
        text = text.splitlines()[0].strip() if text else ""
        return text if 0 < len(text) <= 500 else None

    def plan_sub_queries(self, question: str) -> list[str]:
        """Deep research: the question split into a few search queries (the question itself first)."""
        steps = max(1, settings.deep_research_max_steps)
        try:
            text = self._get_llm().generate(PLAN_SYSTEM_PROMPT.format(steps=steps), question)
        except Exception:
            logger.info("Research planning unavailable; using the question only", exc_info=True)
            return [question]
        finally:
            self._record_usage("deep_plan")
        queries = [question]
        for line in text.splitlines():
            line = re.sub(r"^\s*(?:[-*\u2022]|\d+[.)])\s*", "", line).strip().strip('"')
            if 3 <= len(line) <= 200 and line.lower() not in {item.lower() for item in queries}:
                queries.append(line)
        return queries[: steps + 1]

    def _deep_retrieve(self, queries: list[str], chunks, filenames):
        """One search per query, merged round-robin within the context budget."""
        budget = settings.attached_full_context_chars
        results = [self._retrieve(query, chunks, filenames, limit=settings.top_k) for query in queries]
        selected, relevance, chosen, used = [], {}, set(), 0
        for rank in range(settings.top_k):
            for result in results:
                if rank >= len(result.chunks):
                    continue
                item = result.chunks[rank]
                if item.chunk.id in chosen or item.relevance == "low":
                    continue
                size = len(item.chunk.chunk_text or "")
                if used + size > budget:
                    continue
                chosen.add(item.chunk.id)
                selected.append(item.chunk)
                relevance[item.chunk.id] = item.relevance
                used += size
        main = results[0] if results else None
        return selected, relevance, main

    def _with_conversation_documents(self, query, chunks, filenames, pinned, pinned_chunks, pinned_size):
        """Documents attached earlier in the chat, plus relevant passages from the rest.

        Both share one budget (ATTACHED_FULL_CONTEXT_CHARS) so the prompt stays
        within the provider's per-minute token limit.
        """
        budget = settings.attached_full_context_chars
        if pinned_size <= budget:
            selected = list(pinned_chunks)
            relevance = {chunk.id: "high" for chunk in selected}
            remaining = budget - pinned_size
        else:
            found = self._retrieve(query, pinned_chunks, filenames, limit=settings.top_k)
            selected = [item.chunk for item in found.chunks]
            relevance = {item.chunk.id: item.relevance for item in found.chunks}
            for document_id in pinned:
                if sum(1 for chunk in selected if chunk.document_id == document_id) < 2:
                    chosen = {chunk.id for chunk in selected}
                    extra = self._sample_document_chunks(pinned_chunks, [document_id], budget=2)
                    selected.extend(chunk for chunk in extra if chunk.id not in chosen)
            remaining = budget - sum(len(chunk.chunk_text or "") for chunk in selected)
        retrieval = None
        others = [chunk for chunk in chunks if chunk.document_id not in pinned]
        if others and remaining >= 800:
            retrieval = self._retrieve(query, others, filenames, limit=settings.top_k)
            used = 0
            for item in retrieval.chunks:
                if item.relevance == "low":
                    continue
                size = len(item.chunk.chunk_text or "")
                if used + size > remaining:
                    break
                selected.append(item.chunk)
                relevance[item.chunk.id] = item.relevance
                used += size
        return selected, relevance, retrieval

    @staticmethod
    def _sample_document_chunks(chunks, document_ids: list[int], budget: int) -> list:
        """Evenly spaced chunks of each document, so a summary covers all of it."""
        by_document: dict[int, list] = {}
        for chunk in chunks:
            if chunk.document_id in document_ids:
                by_document.setdefault(chunk.document_id, []).append(chunk)
        if not by_document:
            return []
        per_document = max(2, budget // len(by_document))
        selected = []
        for document_id in document_ids:
            items = sorted(by_document.get(document_id, []), key=lambda item: item.chunk_index)
            if len(items) <= per_document:
                selected.extend(items)
                continue
            step = (len(items) - 1) / (per_document - 1)
            selected.extend(items[round(position * step)] for position in range(per_document))
        return selected

    # ------------------------------------------------------------- pipeline
    def _record_usage(self, operation: str) -> None:
        llm = self._llm
        usage = getattr(llm, "last_usage", None) if llm is not None else None
        if isinstance(usage, dict) and usage:
            self.usage_calls.append((operation, dict(usage)))
            llm.last_usage = None

    def prepare(
        self,
        question: str,
        chunks: list,
        filenames: dict[int, str],
        history: list[Turn] | None = None,
        previous_document_ids: list[int] | None = None,
        *,
        intent: str | None = None,
        focus_document_ids: list[int] | None = None,
        instructions: str | None = None,
        extra_context: str = "",
        documents: list | None = None,
        attached_document_ids: list[int] | None = None,
        conversation_document_ids: list[int] | None = None,
        scope_name: str | None = None,
        read_small_scope: bool = True,
        deep: bool = False,
        follow_ups: bool | None = None,
    ) -> PreparedAnswer:
        """Everything before generation: intent, query, retrieval, sources, prompt.

        `focus_document_ids` pins a summary or comparison to those documents
        (each is sampled across its whole length) instead of letting retrieval
        choose them.

        `attached_document_ids` are documents the user attached to the question:
        the answer is about them. They are read in full when they fit
        ATTACHED_FULL_CONTEXT_CHARS; otherwise each is searched, and the question
        is never refused for lack of a match (they were chosen on purpose).

        `conversation_document_ids` were attached earlier in the conversation.
        Like files added to a ChatGPT/Claude chat they stay in context: they are
        always included (whole when small), and the rest of the knowledge base is
        still searched in case the question is about something else.
        """
        started = time.perf_counter()
        history = history or []
        previous_document_ids = [item for item in (previous_document_ids or []) if item in filenames]
        attached = [item for item in dict.fromkeys(attached_document_ids or []) if item in filenames]
        focus = [item for item in (focus_document_ids or attached) if item in filenames]
        pinned = [] if attached else [item for item in dict.fromkeys(conversation_document_ids or []) if item in filenames]
        # Questions in another script are searched in English and answered in their language.
        script = detect_script(question)
        language = f"the same language as the question ({script} script)" if script else None
        query_text = question
        if script and settings.multilingual_enabled:
            query_text = self.translate_query(question) or question
        intent = intent or detect_intent(query_text)
        if intent == "inventory":
            if documents is not None:
                # Answered from the document records: no search, no AI call.
                answer = inventory_answer(documents, started)
                return PreparedAnswer(
                    question=question, intent=intent, sources=answer.sources, retrieval=answer.retrieval,
                    limitations=answer.evidence_limitations, started=started, early=answer,
                )
            intent = "question"
        # No topic ("Find information across my knowledge base", "Explain a
        # complex document"): answer about the documents themselves instead of
        # searching for the request's own words and finding nothing.
        # A follow-up ("explain it") is left to query condensation instead.
        generic = (not attached and not pinned and not deep and is_generic_request(query_text)
                   and not (history and REFERENTIAL.search(query_text)))
        overview_limitation = None
        if generic and not (intent == "comparison" and len(focus) >= 2):
            candidates = previous_document_ids or sorted(filenames, reverse=True)  # newest uploads first
            if intent == "comparison" and len(candidates) >= 2:
                focus = candidates[:MAX_OVERVIEW_DOCUMENTS]
            else:
                intent = "summary"
                focus = focus or candidates[:MAX_OVERVIEW_DOCUMENTS]
            if len(candidates) > MAX_OVERVIEW_DOCUMENTS and not previous_document_ids:
                overview_limitation = (
                    f"Covered the {MAX_OVERVIEW_DOCUMENTS} most recent of your {len(candidates)} documents. "
                    "Name a topic or a document to go deeper."
                )
        search_query = self.condense_query(query_text, history)
        self._record_usage("condense")
        sub_queries: list[str] = []
        limitations: list[str] = [overview_limitation] if overview_limitation else []
        relevance: dict = {}
        retrieval = None

        in_context = attached or pinned
        attached_chunks = sorted(
            (chunk for chunk in chunks if chunk.document_id in in_context),
            key=lambda chunk: (in_context.index(chunk.document_id), chunk.chunk_index),
        )
        attached_size = sum(len(chunk.chunk_text or "") for chunk in attached_chunks)
        topic_terms = [] if generic else [term for term in content_terms(search_query) if term not in SUMMARY_FILLER]
        # A small enough scope is read whole, like an attachment. `scope_name` is
        # a knowledge base the user picked: its documents are what "this file" or
        # "the selected document" mean, whatever the wording. Without one, the
        # whole read is only the fallback when search matches nothing (below).
        scope_chunks = sorted(chunks, key=lambda chunk: (chunk.document_id, chunk.chunk_index))
        scope_fits = (read_small_scope and bool(chunks) and not in_context
                      and sum(len(chunk.chunk_text or "") for chunk in chunks) <= settings.attached_full_context_chars)
        scope_full = scope_fits and bool(scope_name)
        if scope_full:
            selected = scope_chunks
            relevance = {chunk.id: "high" for chunk in selected}
        elif deep and not in_context and chunks and intent != "comparison":
            sub_queries = self.plan_sub_queries(search_query)
            selected, relevance, retrieval = self._deep_retrieve(sub_queries, chunks, filenames)
        elif pinned and attached_chunks and not (intent == "summary" and topic_terms) and not (intent == "comparison" and len(focus) >= 2):
            selected, relevance, retrieval = self._with_conversation_documents(
                search_query, chunks, filenames, pinned, attached_chunks, attached_size,
            )
        elif attached and attached_chunks and attached_size <= settings.attached_full_context_chars:
            # Small enough to read whole: no passage can be missed.
            selected = attached_chunks
            relevance = {chunk.id: "high" for chunk in selected}
        elif attached and attached_chunks and not (intent == "summary" or (intent == "comparison" and len(attached) >= 2)):
            per_document = max(2, settings.top_k // len(attached))
            retrieval = self._retrieve(search_query, attached_chunks, filenames, limit=settings.top_k * 2)
            selected = [item.chunk for item in retrieval.chunks]
            relevance = {item.chunk.id: item.relevance for item in retrieval.chunks}
            for document_id in attached:
                if sum(1 for chunk in selected if chunk.document_id == document_id) < 2:
                    chosen = {chunk.id for chunk in selected}
                    extra = self._sample_document_chunks(attached_chunks, [document_id], budget=per_document)
                    selected.extend(chunk for chunk in extra if chunk.id not in chosen)
        elif intent == "summary":
            # Summarize only the document(s) the user means: "summarize the
            # docker commands" must not pull in every other upload, while
            # "summarize my documents" covers all of them.
            if focus:
                target_ids = focus
            elif topic_terms and chunks:
                retrieval = self._retrieve(search_query, chunks, filenames, limit=max(settings.top_k * 4, 20))
                target_ids = retrieval.document_ids or previous_document_ids
            else:
                target_ids = previous_document_ids or list(filenames)
            selected = self._sample_document_chunks(chunks, target_ids, budget=max(settings.top_k * 2, 12))
            if retrieval is not None:
                relevance = {item.chunk.id: item.relevance for item in retrieval.chunks}
        elif intent == "comparison" and len(focus) >= 2:
            # Retrieve what the question is about inside the compared documents,
            # then make sure every document is represented.
            focus_chunks = [chunk for chunk in chunks if chunk.document_id in focus]
            retrieval = self._retrieve(search_query, focus_chunks, filenames, limit=settings.top_k * 2)
            selected = [item.chunk for item in retrieval.chunks]
            relevance = {item.chunk.id: item.relevance for item in retrieval.chunks}
            per_document = max(3, settings.top_k)
            for document_id in focus:
                have = sum(1 for chunk in selected if chunk.document_id == document_id)
                if have < 2:
                    chosen = {chunk.id for chunk in selected}
                    extra = self._sample_document_chunks(chunks, [document_id], budget=per_document)
                    selected.extend(chunk for chunk in extra if chunk.id not in chosen)
        else:
            limit = settings.top_k + 2 if intent == "comparison" else settings.top_k
            retrieval = self._retrieve(search_query, chunks, filenames, limit=limit)
            if not retrieval.chunks and history and search_query == question:
                # No rewrite happened (or it failed): lean on the previous
                # question for the topic of a terse follow-up.
                previous_question = next((turn.content for turn in reversed(history) if turn.role == "user"), None)
                if previous_question:
                    retrieval = self._retrieve(f"{previous_question}\n{question}", chunks, filenames, limit=limit)
            selected = [item.chunk for item in retrieval.chunks]
            relevance = {item.chunk.id: item.relevance for item in retrieval.chunks}

        if not selected and scope_fits:
            # Search matched nothing, but everything searchable fits in the
            # prompt: let the model read it rather than refusing unseen.
            selected = scope_chunks
            relevance = {chunk.id: "high" for chunk in selected}
            scope_full = True

        if retrieval is not None and retrieval.embedding_error:
            limitations.append(f"Semantic search is unavailable, so keyword matching was used: {retrieval.embedding_error}")

        sources = self.citations.build_sources(selected, filenames, relevance)
        full_read = bool(attached_chunks) and attached_size <= settings.attached_full_context_chars and any(
            chunk.document_id in in_context for chunk in selected
        )
        retrieval_info = {
            "intent": intent,
            "query": search_query,
            "rewritten": search_query != question,
            "mode": "attached_full" if full_read else "scope_full" if scope_full else "deep_research" if sub_queries else (retrieval.mode if retrieval else "document_scan"),
            "sub_queries": sub_queries[1:] if sub_queries else None,
            "language": script,
            "knowledge_base": scope_name,
            "attached_documents": len(in_context),
            "attached_from": "question" if attached else "conversation" if pinned else None,
            "vector_store": retrieval.vector_backend if retrieval else None,
            "reranked": bool(retrieval and retrieval.reranked),
            "documents_searched": len(attached) or len(filenames),
            "candidates": retrieval.candidates if retrieval else len(chunks),
            "passages_used": len(selected),
        }
        prepared = PreparedAnswer(
            question=question,
            intent=intent,
            sources=sources,
            retrieval=retrieval_info,
            limitations=limitations,
            started=started,
            follow_ups=settings.follow_up_suggestions_enabled if follow_ups is None else follow_ups,
        )
        if not sources:
            limitations.insert(0, (
                "No passage in your authorized documents is relevant to this question."
                if chunks else "No authorized document text is available to search."
            ))
            prepared.early = RAGAnswer(INSUFFICIENT_EVIDENCE, [], "none", limitations, self._timed(prepared))
            return prepared
        prepared.prompt = build_answer_prompt(
            question, sources, self._history_text(history), intent,
            instructions=instructions, extra_context=extra_context,
            attached=[filenames[item] for item in in_context],
            attached_in_full=full_read,
            attached_earlier=bool(pinned),
            scope=sorted({filenames[chunk.document_id] for chunk in selected}) if scope_full else None,
            scope_name=scope_name,
            follow_ups=prepared.follow_ups,
            language=language,
            aspects=sub_queries[1:] if sub_queries else None,
        )
        return prepared

    @staticmethod
    def _timed(prepared: PreparedAnswer) -> dict:
        prepared.retrieval["duration_ms"] = int((time.perf_counter() - prepared.started) * 1000)
        return prepared.retrieval

    def generate(self, prepared: PreparedAnswer) -> str:
        try:
            with span("rag.generate", intent=prepared.intent, prompt_chars=len(prepared.prompt or "")):
                return self._get_llm().generate(ANSWER_SYSTEM_PROMPT, prepared.prompt)
        finally:
            self._record_usage(prepared.intent)

    def stream(self, prepared: PreparedAnswer) -> Iterator[str]:
        """Yield the answer as the LLM writes it (citations still unresolved).

        The follow-up block after FOLLOW_UPS_MARKER is held back (kept in
        `prepared.hidden_tail` for finalize) so it never flashes on screen.
        """
        llm = self._get_llm()
        buffer = ""
        hidden = False
        try:
            with span("rag.stream", intent=prepared.intent, prompt_chars=len(prepared.prompt or "")):
                pieces = llm.stream(ANSWER_SYSTEM_PROMPT, prepared.prompt) if callable(getattr(llm, "stream", None)) \
                    else iter([llm.generate(ANSWER_SYSTEM_PROMPT, prepared.prompt)])
                for piece in pieces:
                    if hidden:
                        prepared.hidden_tail += piece
                        continue
                    buffer += piece
                    marker = buffer.find(FOLLOW_UPS_MARKER)
                    if marker >= 0:
                        hidden = True
                        prepared.hidden_tail = buffer[marker:]
                        if buffer[:marker]:
                            yield buffer[:marker]
                        buffer = ""
                        continue
                    # Hold back an ending that could be the start of the marker.
                    keep = 0
                    for size in range(min(len(FOLLOW_UPS_MARKER) - 1, len(buffer)), 0, -1):
                        if FOLLOW_UPS_MARKER.startswith(buffer[-size:]):
                            keep = size
                            break
                    if len(buffer) > keep:
                        yield buffer[: len(buffer) - keep]
                        buffer = buffer[len(buffer) - keep:]
                if buffer:
                    yield buffer
        finally:
            self._record_usage(prepared.intent)

    def failure(self, prepared: PreparedAnswer, exc: Exception) -> RAGAnswer:
        logger.error("LLM generation failed: %s", exc, exc_info=exc)
        detail = provider_error_detail(exc)
        names = ", ".join(dict.fromkeys(source.filename for source in prepared.sources))
        what = {"summary": "summary", "comparison": "comparison"}.get(prepared.intent, "answer")
        if is_rate_limited(exc):
            answer = (
                "## AI usage limit reached\n\n"
                f"I found relevant passages in **{names}**, but the AI provider's per-minute limit was reached, "
                f"so I couldn't write the {what} yet. The matching passages are listed below. "
                "Use **Regenerate** in a minute to get the full answer."
            )
        else:
            answer = (
                f"## {what.capitalize()} temporarily unavailable\n\n"
                f"I found relevant passages in **{names}**, but couldn't create a reliable {what} right now. "
                "The matching passages are listed below. Please check the AI provider configuration and "
                "availability, then try again."
            )
        return RAGAnswer(answer, prepared.sources, "low", [detail] + prepared.limitations, self._timed(prepared), {"failed": True})

    def finalize(self, prepared: PreparedAnswer, raw_answer: str) -> RAGAnswer:
        limitations = prepared.limitations
        raw_answer, follow_ups = split_follow_ups(raw_answer + prepared.hidden_tail)
        answer, sources = self.citations.resolve(raw_answer.strip(), prepared.sources)
        retrieval_info = self._timed(prepared)
        if INSUFFICIENT_EVIDENCE.lower().rstrip(".") in answer.lower() and len(answer) < len(INSUFFICIENT_EVIDENCE) + 80:
            return RAGAnswer(INSUFFICIENT_EVIDENCE, [], "none", [
                "The retrieved passages did not contain an answer to this question."
            ] + limitations, retrieval_info)
        cited = [source for source in sources if source.cited] or sources
        if any(source.relevance == "high" for source in cited):
            confidence = "high"
        elif any(source.relevance == "medium" for source in cited):
            confidence = "medium"
        else:
            confidence = "low"
        if not any(source.cited for source in sources):
            limitations.append("The answer did not cite specific passages; verify it against the sources below.")
            confidence = "medium" if confidence == "high" else confidence
        self.citations.annotate_highlights(answer, sources)
        extra = {"follow_ups": follow_ups} if follow_ups else {}
        return RAGAnswer(answer, sources, confidence, limitations, retrieval_info, extra)

    def answer(
        self,
        question: str,
        chunks: list,
        filenames: dict[int, str],
        history: list[Turn] | None = None,
        previous_document_ids: list[int] | None = None,
        *,
        intent: str | None = None,
        focus_document_ids: list[int] | None = None,
        instructions: str | None = None,
        extra_context: str = "",
    ) -> RAGAnswer:
        prepared = self.prepare(
            question, chunks, filenames, history, previous_document_ids,
            intent=intent, focus_document_ids=focus_document_ids,
            instructions=instructions, extra_context=extra_context,
        )
        if prepared.early is not None:
            return prepared.early
        try:
            raw_answer = self.generate(prepared)
        except Exception as exc:
            return self.failure(prepared, exc)
        return self.finalize(prepared, raw_answer)
