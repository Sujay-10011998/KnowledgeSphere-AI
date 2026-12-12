"""Hybrid, relevance-gated retrieval shared by AI Search and AI Chat.

Pipeline for one query:

1. Candidate generation from two retrievers
   - dense: the query embedding is searched in the Chroma vector store, limited
     to the documents the user is authorized to read;
   - lexical: BM25 over the query's content words (stopwords removed, light
     stemming, filename included), which catches exact names, codes and terms.
2. Relevance gate. Nearest-neighbour search always has a "nearest" passage,
   however unrelated: with bge models even lorem ipsum scores ~0.45-0.55
   cosine similarity against an unrelated question, while relevant passages
   score ~0.62+. A candidate is kept only with real evidence of relevance (a
   strong semantic match, or a moderate one backed by the query's words), and
   candidates far below the best match are dropped.
3. Cross-encoder reranking of the survivors, which reads question and passage
   together, orders them and drops clear non-answers.

If the vector store is unavailable, dense scores are computed from the
embeddings stored in SQL; if embeddings are unavailable, retrieval is lexical.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
from math import log
import re
import time

import httpx
from sqlalchemy import select

from app.ai.retrieval import reranker
from app.ai.retrieval.vector_search import cosine_similarity
from app.core.config import settings

logger = logging.getLogger(__name__)

# Function words carry no topical signal: "where are the docker commands"
# must not match a passage merely because it contains "where" or "the".
STOPWORDS = frozenset("""
a about above after again against all also am an and any are as at be because been before being below
between both but by can could did do does doing down during each either else ever every few for from
further get gets got had has have having he her here hers herself him himself his how i if in into is it
its itself just let me might more most must my myself neither no nor not now of off on once only or other
our ours ourselves out over own please same shall she should so some such than that the their theirs them
themselves then there these they this those through to too under until up upon us very via was we were
what when where which while who whom whose why will with within without would yes yet you your yours
yourself yourselves
tell show give find list explain describe know need want like provide document documents doc docs file
files pdf say says said mention mentioned mentions regarding related information info detail details
""".split())

# Split on punctuation so "docker-compose" matches "docker compose"; keep
# "c++" / "c#" style suffixes.
TOKEN_PATTERN = re.compile(r"[a-z0-9]+[+#]*")


def _stem(token: str) -> str:
    # Light suffix folding so "commands" matches "command", "containers" matches
    # "container" and "running" matches "run". Deliberately conservative.
    if len(token) <= 3 or not token.isalpha():
        return token
    for suffix, replacement in (("ies", "y"), ("sses", "ss"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            if suffix == "es" and not token.endswith(("ches", "shes", "xes", "zes", "sses")):
                continue
            if suffix == "s" and token.endswith("ss"):
                continue
            stem = token[: -len(suffix)] + replacement
            if suffix == "ing" and len(stem) > 3 and stem[-1] == stem[-2]:
                stem = stem[:-1]  # running -> run
            return stem
    return token


def tokenize(text: str) -> list[str]:
    return [_stem(token) for token in TOKEN_PATTERN.findall(text.lower())]


def content_terms(text: str) -> list[str]:
    """Distinct meaningful query terms, in order, without stopwords."""
    seen: dict[str, None] = {}
    for raw in TOKEN_PATTERN.findall(text.lower()):
        if raw in STOPWORDS or (len(raw) < 2 and not raw.isdigit()):
            continue
        seen.setdefault(_stem(raw), None)
    return list(seen)


@dataclass(frozen=True)
class SemanticThresholds:
    strong: float  # alone enough to count as relevant
    weak: float  # minimum when backed by a keyword match


def semantic_thresholds(model_name: str | None) -> SemanticThresholds:
    name = (model_name or "").lower()
    if "bge" in name or "gte" in name or "e5-" in name:
        # Calibrated on bge-large-en-v1.5: relevant 0.62-0.77, unrelated 0.25-0.55
        # (but unrelated text shares no query words, so the keyword-backed
        # floor can sit below that band; the reranker screens what passes).
        return SemanticThresholds(strong=0.62, weak=0.45)
    if "ada-002" in name:
        return SemanticThresholds(strong=0.80, weak=0.74)
    if "text-embedding-3" in name:
        return SemanticThresholds(strong=0.40, weak=0.25)
    if "minilm" in name or "mpnet" in name:
        return SemanticThresholds(strong=0.45, weak=0.28)
    return SemanticThresholds(strong=0.55, weak=0.38)


@dataclass
class ScoredChunk:
    chunk: object
    score: float
    semantic: float | None
    keyword_coverage: float
    matched_terms: list[str] = field(default_factory=list)
    rerank: float | None = None
    relevance: str = "medium"  # "high" | "medium" | "low"


@dataclass
class RetrievalResult:
    chunks: list[ScoredChunk]
    mode: str  # "hybrid" | "keyword_fallback"
    embedding_error: str | None = None
    vector_backend: str | None = None  # "chroma" | "local" | None
    reranked: bool = False
    candidates: int = 0
    duration_ms: int = 0
    query: str = ""

    @property
    def document_ids(self) -> list[int]:
        ordered: dict[int, None] = {}
        for item in self.chunks:
            ordered.setdefault(item.chunk.document_id, None)
        return list(ordered)


# ------------------------------------------------------------- lexical scoring

@dataclass
class _KeywordScore:
    bm25: float
    coverage: float
    matched: list[str]


def keyword_scores(query: str, chunks: list[object], filenames: dict[int, str] | None = None) -> list[_KeywordScore]:
    """BM25 over the query's content terms, with each chunk's filename folded in."""
    terms = content_terms(query)
    term_set = set(terms)
    filenames = filenames or {}
    corpus = [
        tokenize(f"{filenames.get(chunk.document_id, '')} {chunk.chunk_text or ''}")
        for chunk in chunks
    ]
    if not corpus:
        return []
    average_length = (sum(len(tokens) for tokens in corpus) / len(corpus)) or 1.0
    document_frequency = {term: sum(1 for tokens in corpus if term in tokens) for term in term_set}
    results = []
    for tokens in corpus:
        score = 0.0
        matched = []
        if term_set:
            counts: dict[str, int] = {}
            for token in tokens:
                if token in term_set:
                    counts[token] = counts.get(token, 0) + 1
            for term in terms:
                frequency = counts.get(term, 0)
                if not frequency:
                    continue
                matched.append(term)
                df = document_frequency[term]
                idf = log((len(corpus) - df + 0.5) / (df + 0.5) + 1.0)
                denominator = frequency + 1.5 * (0.25 + 0.75 * len(tokens) / average_length)
                score += idf * frequency * 2.5 / denominator
        results.append(_KeywordScore(score, len(matched) / len(terms) if terms else 0.0, matched))
    return results


# --------------------------------------------------------------- relevance gate

def rank_relevant_chunks(
    query: str,
    chunks: list[object],
    *,
    query_vector: list[float] | None = None,
    model_name: str | None = None,
    filenames: dict[int, str] | None = None,
    limit: int = 5,
    relative_cutoff: float = 0.5,
    semantic_scores: dict | None = None,
    keyword: list[_KeywordScore] | None = None,
) -> list[ScoredChunk]:
    """Score chunks and keep only the ones that are actually relevant.

    Semantic similarity comes from `semantic_scores` (chunk id -> cosine, as
    returned by the vector store) or, when absent, from `query_vector` and the
    chunks' stored embeddings. Chunks with neither a semantic score nor a
    keyword match are not candidates.
    """
    if not chunks:
        return []
    terms = content_terms(query)
    thresholds = semantic_thresholds(model_name)
    keyword = keyword if keyword is not None else keyword_scores(query, chunks, filenames)
    best_bm25 = max((item.bm25 for item in keyword), default=0.0) or 1.0
    semantic_mode = semantic_scores is not None or query_vector is not None

    scored: list[ScoredChunk] = []
    for chunk, lexical in zip(chunks, keyword):
        semantic = None
        if semantic_scores is not None:
            semantic = semantic_scores.get(chunk.id)
        elif query_vector is not None and getattr(chunk, "embedding_model", None) == model_name:
            raw = getattr(chunk, "embedding_json", None)
            if raw:
                try:
                    semantic = cosine_similarity(query_vector, json.loads(raw))
                except (TypeError, ValueError):
                    semantic = None
        coverage = lexical.coverage

        if semantic is not None:
            relevant = (
                semantic >= thresholds.strong
                or (coverage >= 0.5 and semantic >= thresholds.weak)
                # A paraphrase sharing at least one topical word ("sick" in
                # "what if I am sick for a week" vs. a sick-leave passage).
                or (coverage > 0 and semantic >= (thresholds.strong + thresholds.weak) / 2)
                # Every query term present (e.g. an error code or product
                # name): exact matches are trustworthy even when the
                # embedding is unsure.
                or (coverage >= 0.999 and len(terms) >= 1)
            )
            semantic_part = max(0.0, (semantic - thresholds.weak) / (1.0 - thresholds.weak))
            keyword_part = coverage * (lexical.bm25 / best_bm25)
            score = 0.65 * semantic_part + 0.35 * keyword_part
        elif semantic_mode:
            # Not among the dense candidates: only an exact, complete keyword
            # match can still qualify it.
            relevant = coverage >= 0.999 and len(terms) >= 1
            score = 0.35 * coverage * (lexical.bm25 / best_bm25)
        else:
            # Keyword-only mode (no embeddings): require real term overlap,
            # and most of the terms when the query has several.
            relevant = coverage > 0 and (len(terms) <= 2 or coverage >= 0.5)
            score = coverage * (lexical.bm25 / best_bm25)
        if relevant and score > 0:
            scored.append(ScoredChunk(chunk, score, semantic, coverage, lexical.matched))

    if not scored:
        return []
    scored.sort(key=lambda item: item.score, reverse=True)
    best = scored[0].score
    kept = [item for item in scored if item.score >= best * relative_cutoff]
    semantic_values = [item.semantic for item in kept if item.semantic is not None]
    if semantic_values:
        # A passage semantically far behind the top match, and without keyword
        # support, is about a different topic.
        top_semantic = max(semantic_values)
        kept = [
            item for item in kept
            if item.semantic is None
            or item.keyword_coverage >= 0.5
            or item.semantic >= top_semantic - 0.08
        ]
    for item in kept:
        item.relevance = _relevance_label(item, thresholds)
    return kept[:limit]


def _relevance_label(item: ScoredChunk, thresholds: SemanticThresholds) -> str:
    if item.semantic is not None:
        if item.semantic >= thresholds.strong + 0.04 or (item.semantic >= thresholds.strong and item.keyword_coverage >= 0.5):
            return "high"
        return "medium" if item.semantic >= thresholds.weak else "low"
    return "high" if item.keyword_coverage >= 0.999 else "medium"


def _is_ms_marco() -> bool:
    return "ms-marco" in settings.reranker_model.lower()


# ------------------------------------------------------------------ reranking

def apply_reranking(query: str, items: list[ScoredChunk], limit: int) -> tuple[list[ScoredChunk], bool]:
    """Order relevance-gated candidates with the cross-encoder."""
    if len(items) <= 1 or not reranker.reranker_available():
        return items[:limit], False
    scores = reranker.rerank_scores(query, [item.chunk.chunk_text or "" for item in items])
    if scores is None:
        return items[:limit], False
    for item, value in zip(items, scores):
        item.rerank = value
    ordered = sorted(items, key=lambda item: (item.rerank, item.score), reverse=True)
    if _is_ms_marco():
        # ms-marco logits: answers score above ~-9, unrelated text ~-11. Keep
        # the best candidate (it already passed the relevance gate); drop
        # clear non-answers, and weak ones far behind a strong best match.
        best = ordered[0].rerank
        ordered = [ordered[0]] + [
            item for item in ordered[1:]
            if item.rerank >= -10 and not (item.rerank < best - 8 and item.rerank < -6)
        ]
        for item in ordered:
            item.relevance = "high" if item.rerank >= -2 else "medium" if item.rerank >= -8 else "low"
    return ordered[:limit], True


# ------------------------------------------------------------ semantic scores

def _is_db_chunk(chunk: object) -> bool:
    return isinstance(getattr(chunk, "id", None), int)


def _stored_vectors(db, chunk_ids: list[int], model_name: str) -> dict[int, list[float]]:
    """Batch-load stored embeddings (one query instead of one per chunk)."""
    from app.models.document_chunk import DocumentChunk

    vectors: dict[int, list[float]] = {}
    for start in range(0, len(chunk_ids), 500):
        rows = db.execute(
            select(DocumentChunk.id, DocumentChunk.embedding_json)
            .where(DocumentChunk.id.in_(chunk_ids[start:start + 500]))
            .where(DocumentChunk.embedding_model == model_name)
        ).all()
        for chunk_id, raw in rows:
            if raw:
                try:
                    vectors[chunk_id] = json.loads(raw)
                except (TypeError, ValueError):
                    continue
    return vectors


def _local_semantic_scores(db, chunks, query_vector, embedding_service) -> dict:
    """Cosine similarity for every chunk without a vector store."""
    model_name = embedding_service.model_name
    db_chunks = [chunk for chunk in chunks if _is_db_chunk(chunk)]
    stored = _stored_vectors(db, [chunk.id for chunk in db_chunks], model_name) if db_chunks else {}
    missing = [chunk for chunk in chunks if chunk.id not in stored]
    if missing:
        vectors = embedding_service.embed([chunk.chunk_text for chunk in missing])
        for chunk, vector in zip(missing, vectors):
            stored[chunk.id] = vector
            if _is_db_chunk(chunk):
                chunk.embedding_json = json.dumps(vector, separators=(",", ":"))
                chunk.embedding_model = model_name
        db.flush()
    return {chunk.id: cosine_similarity(query_vector, stored[chunk.id]) for chunk in chunks if chunk.id in stored}


def _vector_store_scores(db, chunks, query_vector, embedding_service, keyword_candidate_ids) -> dict:
    """Dense candidates from Chroma, plus exact scores for keyword candidates."""
    from app.ai.vector_store.index_manager import get_index_manager

    manager = get_index_manager()
    model_name = embedding_service.model_name
    document_ids = sorted({chunk.document_id for chunk in chunks})
    manager.ensure_indexed(db, document_ids, embedding_service)
    allowed = {chunk.id for chunk in chunks}
    scores = {
        chunk_id: similarity
        for chunk_id, similarity in manager.client.query(
            model_name, query_vector, document_ids, max(settings.retrieval_candidates, 10)
        )
        if chunk_id in allowed
    }
    extra = [chunk_id for chunk_id in keyword_candidate_ids if chunk_id not in scores]
    if extra:
        for chunk_id, vector in _stored_vectors(db, extra, model_name).items():
            scores[chunk_id] = cosine_similarity(query_vector, vector)
    return scores


# ------------------------------------------------------------------- retrieve

class _NothingToEmbed(Exception):
    """Every candidate belongs to a document still being indexed."""


def _documents_being_indexed(db, chunks: list[object]) -> set[int]:
    document_ids = {getattr(chunk, "document_id", None) for chunk in chunks if _is_db_chunk(chunk)}
    document_ids.discard(None)
    if db is None or not document_ids:
        return set()
    from app.models.document import Document

    try:
        return set(db.scalars(
            select(Document.id).where(Document.id.in_(document_ids), Document.status == "indexing")
        ).all())
    except Exception:
        logger.warning("Could not check which documents are still indexing", exc_info=True)
        return set()


def retrieve(
    db,
    query: str,
    chunks: list[object],
    *,
    filenames: dict[int, str] | None = None,
    limit: int = 5,
    embedding_service_factory=None,
    rerank: bool = True,
) -> RetrievalResult:
    """Run the full retrieval pipeline over the authorized candidate chunks."""
    started = time.perf_counter()
    if not chunks:
        return RetrievalResult(chunks=[], mode="hybrid", query=query)
    keyword = keyword_scores(query, chunks, filenames)
    keyword_ranked = sorted(
        (index for index, item in enumerate(keyword) if item.coverage > 0),
        key=lambda index: keyword[index].bm25,
        reverse=True,
    )[: max(settings.retrieval_candidates, 10)]
    keyword_candidate_ids = [chunks[index].id for index in keyword_ranked if _is_db_chunk(chunks[index])]

    semantic_scores = None
    model_name = None
    embedding_error = None
    vector_backend = None
    # Documents whose vectors are still being computed in the background are
    # matched by keyword only for now; scoring them semantically here would
    # embed their chunks a second time inside this request.
    deferred = _documents_being_indexed(db, chunks)
    semantic_chunks = [chunk for chunk in chunks if getattr(chunk, "document_id", None) not in deferred] if deferred else chunks
    try:
        if not semantic_chunks:
            raise _NothingToEmbed
        if embedding_service_factory is None:
            from app.ai.embeddings.embedding_service import EmbeddingService
            embedding_service_factory = EmbeddingService
        embedding_service = embedding_service_factory()
        model_name = embedding_service.model_name
        query_vector = embedding_service.embed([query])[0]
        semantic_scores = None
        from app.ai.vector_store.index_manager import vector_store_enabled

        if vector_store_enabled() and all(_is_db_chunk(chunk) for chunk in semantic_chunks):
            semantic_ids = {chunk.id for chunk in semantic_chunks}
            try:
                semantic_scores = _vector_store_scores(
                    db, semantic_chunks, query_vector, embedding_service,
                    [chunk_id for chunk_id in keyword_candidate_ids if chunk_id in semantic_ids],
                )
                vector_backend = "chroma"
            except Exception:
                logger.warning("Vector store query failed; scoring stored embeddings instead", exc_info=True)
                semantic_scores = None
        if semantic_scores is None:
            semantic_scores = _local_semantic_scores(db, semantic_chunks, query_vector, embedding_service)
            vector_backend = "local"
    except _NothingToEmbed:
        semantic_scores = None
    except (RuntimeError, ValueError, OSError, ImportError, httpx.HTTPError) as exc:
        embedding_error = str(exc)
        semantic_scores = None
        vector_backend = None

    gated = rank_relevant_chunks(
        query,
        chunks,
        model_name=model_name,
        filenames=filenames,
        limit=max(limit * 3, 15),
        semantic_scores=semantic_scores,
        keyword=keyword,
    )
    reranked = False
    if rerank:
        gated, reranked = apply_reranking(query, gated, limit)
    else:
        gated = gated[:limit]
    return RetrievalResult(
        chunks=gated,
        mode="hybrid" if semantic_scores is not None else "keyword_fallback",
        embedding_error=embedding_error,
        vector_backend=vector_backend,
        reranked=reranked,
        candidates=len(set(keyword_candidate_ids) | set(semantic_scores or {})) or len(keyword_ranked),
        duration_ms=int((time.perf_counter() - started) * 1000),
        query=query,
    )
