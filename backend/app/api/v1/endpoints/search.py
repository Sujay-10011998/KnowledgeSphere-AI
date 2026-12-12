import json
import logging
import threading
import time as clock
from collections import OrderedDict
from datetime import date, datetime, time, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.embeddings.embedding_service import EmbeddingService
from app.ai.llm_provider import get_llm_provider, is_rate_limited, provider_error_detail
from app.ai.rag.rag_service import RAGService
from app.ai.retrieval.relevance import retrieve
from app.api.deps import current_user
from app.core.config import settings
from app.core.database import get_db
from app.document_processing.pipeline.processing_pipeline import DocumentProcessingPipeline  # noqa: F401  (patched in tests)
from app.models.audit_log import AuditLog
from app.models.knowledge_base import KnowledgeBase
from app.services.authorization_service import require_workspace_access
from app.models.document import Document
from app.services import usage_service
from app.services.knowledge_scope import authorized_documents_query, load_knowledge_scope

router = APIRouter(prefix="/search", tags=["Search"])
logger = logging.getLogger(__name__)


class SearchRequest(BaseModel):
    # Empty = browse: list the documents that pass the filters (at least one filter is then required).
    query: str = Field(default="", max_length=5000)
    # Optional filters; an empty list means "any".
    file_types: list[str] = Field(default_factory=list, max_length=30)  # extensions, e.g. ["pdf", ".docx"]
    categories: list[str] = Field(default_factory=list, max_length=50)
    tags: list[str] = Field(default_factory=list, max_length=50)  # AI-suggested or user tags; any of them
    document_ids: list[int] = Field(default_factory=list, max_length=500)
    uploaded_after: date | None = None
    uploaded_before: date | None = None
    limit: int = Field(default=0, ge=0, le=50)  # 0 = server default


def _extension(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _knowledge_base(db: Session, user, knowledge_base_id: int | None) -> KnowledgeBase | None:
    if knowledge_base_id is None:
        return None
    knowledge_base = db.scalar(select(KnowledgeBase).where(
        KnowledgeBase.id == knowledge_base_id,
        (KnowledgeBase.organization_id == user.organization_id)
        if user.organization_id is not None
        else (KnowledgeBase.created_by == user.id),
    ))
    if not knowledge_base:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    if knowledge_base.workspace_id is not None:
        require_workspace_access(db, user, knowledge_base.workspace_id)
    return knowledge_base


def _filtered_document_ids(db: Session, user, workspace_id, knowledge_base, payload: SearchRequest) -> list[int] | None:
    """Ids of the authorized documents that pass the filters, or None when no filter is set."""
    if not (payload.file_types or payload.categories or payload.document_ids or payload.tags
            or payload.uploaded_after or payload.uploaded_before):
        return None
    query = authorized_documents_query(user, workspace_id, knowledge_base)
    if payload.categories:
        query = query.where(func.lower(Document.category).in_([item.strip().lower() for item in payload.categories]))
    if payload.document_ids:
        query = query.where(Document.id.in_(payload.document_ids))
    if payload.uploaded_after:
        query = query.where(Document.created_at >= datetime.combine(payload.uploaded_after, time.min, timezone.utc))
    if payload.uploaded_before:
        query = query.where(Document.created_at <= datetime.combine(payload.uploaded_before, time.max, timezone.utc))
    rows = db.execute(query.with_only_columns(Document.id, Document.filename, Document.tags)).all()
    wanted_tags = {item.strip().lower() for item in payload.tags if item.strip()}
    if wanted_tags:
        rows = [row for row in rows if wanted_tags & {str(tag).lower() for tag in (row.tags or [])}]
    types = {item.strip().lower().lstrip(".") for item in payload.file_types if item.strip()}
    if types:
        # .htm/.html and .jpg/.jpeg are the same kind of file.
        aliases = {"htm": "html", "jpeg": "jpg", "tif": "tiff"}
        types = {aliases.get(item, item) for item in types}
        rows = [row for row in rows if aliases.get(_extension(row.filename), _extension(row.filename)) in types]
    return [row.id for row in rows]


def _search_scope(db: Session, user, workspace_id, knowledge_base_id, payload: SearchRequest):
    if workspace_id is not None:
        require_workspace_access(db, user, workspace_id)
    knowledge_base = _knowledge_base(db, user, knowledge_base_id)
    document_ids = _filtered_document_ids(db, user, workspace_id, knowledge_base, payload)
    return document_ids, load_knowledge_scope(db, user, workspace_id, knowledge_base, document_ids=document_ids)


def _browse(db: Session, user, payload: SearchRequest, workspace_id, document_ids, scope) -> dict:
    """No query, only filters: the matching documents, newest first, each with its opening passage."""
    started = clock.perf_counter()
    first_chunk: dict[int, object] = {}
    for chunk in scope.chunks:
        current = first_chunk.get(chunk.document_id)
        if current is None or chunk.chunk_index < current.chunk_index:
            first_chunk[chunk.document_id] = chunk
    documents = sorted(
        (document for document in scope.documents if document.id in first_chunk),
        key=lambda document: document.created_at or datetime.min,
        reverse=True,
    )[: payload.limit or 50]
    results = [{
        "document_id": document.id,
        "filename": document.filename,
        "score": 0,
        "semantic_score": None,
        "rerank_score": None,
        "relevance": None,
        "matched_terms": [],
        "excerpt": first_chunk[document.id].chunk_text,
        "page_number": first_chunk[document.id].page_number,
        "chunk_index": first_chunk[document.id].chunk_index,
    } for document in documents]
    db.add(AuditLog(user_id=user.id, action="search", details={
        "query": "", "workspace_id": workspace_id, "filtered": document_ids is not None, "browse": True,
    }))
    db.commit()
    warnings = []
    if scope.pending_documents:
        warnings.append("Still processing, not listed yet: " + ", ".join(scope.pending_documents))
    return {
        "query": "",
        "results": results,
        "retrieval": "browse",
        "warning": " ".join(warnings) or None,
        "filters_applied": True,
        "stats": {
            "documents_searched": len(scope.documents),
            "passages_searched": len(scope.chunks),
            "candidates": len(results),
            "vector_store": None,
            "reranked": False,
            "duration_ms": int((clock.perf_counter() - started) * 1000),
        },
    }


@router.get("/facets")
def search_facets(
    workspace_id: int | None = Query(default=None),
    knowledge_base_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """File types and categories present in the searchable documents, with counts (for filters)."""
    if workspace_id is not None:
        require_workspace_access(db, user, workspace_id)
    knowledge_base = _knowledge_base(db, user, knowledge_base_id)
    rows = db.execute(
        authorized_documents_query(user, workspace_id, knowledge_base).with_only_columns(Document.filename, Document.category, Document.tags)
    ).all()
    file_types: dict[str, int] = {}
    categories: dict[str, int] = {}
    tags: dict[str, int] = {}
    for row in rows:
        for tag in {str(item).strip().lower() for item in (row.tags or []) if str(item).strip()}:
            tags[tag] = tags.get(tag, 0) + 1
        extension = _extension(row.filename) or "other"
        file_types[extension] = file_types.get(extension, 0) + 1
        category = row.category or "uncategorized"
        categories[category] = categories.get(category, 0) + 1
    return {
        "documents": len(rows),
        "file_types": [{"value": key, "count": value} for key, value in sorted(file_types.items(), key=lambda item: (-item[1], item[0]))],
        "categories": [{"value": key, "count": value} for key, value in sorted(categories.items(), key=lambda item: (-item[1], item[0]))],
        "tags": [{"value": key, "count": value} for key, value in sorted(tags.items(), key=lambda item: (-item[1], item[0]))[:40]],
    }


@router.post("/")
def search(
    payload: SearchRequest,
    workspace_id: int | None = Query(default=None),
    knowledge_base_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    if not payload.query.strip() and not (payload.file_types or payload.categories or payload.document_ids or payload.tags
                                          or payload.uploaded_after or payload.uploaded_before
                                          or workspace_id is not None or knowledge_base_id is not None):
        raise HTTPException(status_code=422, detail="Type something to search for, or choose at least one filter.")
    document_ids, scope = _search_scope(db, user, workspace_id, knowledge_base_id, payload)
    if not payload.query.strip():
        return _browse(db, user, payload, workspace_id, document_ids, scope)
    filenames = scope.filenames
    retrieval = retrieve(
        db,
        payload.query,
        scope.chunks,
        filenames=filenames,
        # Search shows passages grouped by document; allow more than chat sends
        # to the LLM, but only ones that passed the relevance gate.
        limit=payload.limit or max(settings.top_k * 2, 10),
        embedding_service_factory=EmbeddingService,
    )
    results = []
    for item in retrieval.chunks:
        chunk = item.chunk
        results.append({
            "document_id": chunk.document_id,
            "filename": filenames.get(chunk.document_id, "document"),
            "score": round(item.score, 4),
            "semantic_score": round(item.semantic, 4) if item.semantic is not None else None,
            "rerank_score": round(item.rerank, 3) if item.rerank is not None else None,
            "relevance": item.relevance,
            "matched_terms": item.matched_terms,
            "excerpt": chunk.chunk_text,
            "page_number": chunk.page_number,
            "chunk_index": chunk.chunk_index,
        })

    db.add(AuditLog(
        user_id=user.id,
        action="search",
        details={"query": payload.query, "workspace_id": workspace_id, "filtered": document_ids is not None},
    ))
    db.commit()
    warnings = []
    if retrieval.embedding_error:
        warnings.append(f"Semantic search is unavailable, so keyword matching was used: {retrieval.embedding_error}")
    if scope.processing_errors:
        warnings.append("Some authorized documents could not be processed: " + ", ".join(scope.processing_errors))
    if scope.pending_documents:
        warnings.append("Still processing, not searched yet: " + ", ".join(scope.pending_documents))
    return {
        "query": payload.query,
        "results": results,
        "retrieval": retrieval.mode,
        "warning": " ".join(warnings) or None,
        "filters_applied": document_ids is not None,
        "stats": {
            "documents_searched": len(scope.documents),
            "passages_searched": len(scope.chunks),
            "candidates": retrieval.candidates,
            "vector_store": retrieval.vector_backend,
            "reranked": retrieval.reranked,
            "duration_ms": retrieval.duration_ms,
        },
    }


# --------------------------------------------------------------- AI overview
OVERVIEW_INSTRUCTIONS = (
    "This is a search, not a chat: the user typed the query below into a search box and will see the "
    "matching passages under your text. Write a short overview that directly answers the query, or, if it "
    "is a topic or keywords, says what the documents say about it: 2 to 4 sentences, at most about 90 words, "
    "plain prose, no headings, no lists, no preamble. Cite every fact with [n]."
)
_overview_cache: OrderedDict[str, tuple[float, dict]] = OrderedDict()
_overview_lock = threading.Lock()
_OVERVIEW_CACHE_SIZE = 256


def _overview_key(user, workspace_id, knowledge_base_id, payload: SearchRequest, scope) -> str:
    filters = payload.model_dump(mode="json", exclude={"query", "limit"})
    query = " ".join(payload.query.lower().split())
    # The passage count changes when documents are added or removed, so a stale overview is not reused.
    return json.dumps([user.id, workspace_id, knowledge_base_id, query, filters, len(scope.chunks)], sort_keys=True)


def _cached_overview(key: str) -> dict | None:
    with _overview_lock:
        entry = _overview_cache.get(key)
        if entry is None:
            return None
        if clock.monotonic() - entry[0] > settings.search_overview_cache_seconds:
            del _overview_cache[key]
            return None
        _overview_cache.move_to_end(key)
        return entry[1]


def _store_overview(key: str, body: dict) -> None:
    with _overview_lock:
        _overview_cache[key] = (clock.monotonic(), body)
        _overview_cache.move_to_end(key)
        while len(_overview_cache) > _OVERVIEW_CACHE_SIZE:
            _overview_cache.popitem(last=False)


def _unavailable(reason: str, *, rate_limited: bool = False) -> dict:
    return {"available": False, "overview": None, "sources": [], "confidence": "none",
            "reason": reason, "rate_limited": rate_limited, "cached": False}


@router.post("/overview")
def search_overview(
    payload: SearchRequest,
    workspace_id: int | None = Query(default=None),
    knowledge_base_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """A short AI-written, cited overview of what the documents say about the query.

    Optional and separate from POST /search/: results never wait for it, and when
    the AI provider is unavailable or rate-limited search still works.
    """
    if not settings.search_overview_enabled:
        return _unavailable("AI overviews are turned off.")
    if not payload.query.strip():
        return _unavailable("Type a question or keywords to get an AI overview.")
    document_ids, scope = _search_scope(db, user, workspace_id, knowledge_base_id, payload)
    key = _overview_key(user, workspace_id, knowledge_base_id, payload, scope)
    cached = _cached_overview(key)
    if cached is not None:
        return {**cached, "cached": True}

    # No retries: an overview is an extra, so a rate limit should fail fast.
    rag = RAGService(db, llm_provider_factory=lambda: get_llm_provider(max_retries=0),
                     embedding_service_factory=EmbeddingService)
    prepared = rag.prepare(payload.query, scope.chunks, scope.filenames, intent="question",
                           instructions=OVERVIEW_INSTRUCTIONS, read_small_scope=False)
    if prepared.early is not None:
        return _unavailable("Not enough relevant text in your documents for an overview.")
    try:
        result = rag.finalize(prepared, rag.generate(prepared))
    except Exception as exc:
        logger.warning("Search overview failed: %s", exc.__class__.__name__)
        return _unavailable(provider_error_detail(exc), rate_limited=is_rate_limited(exc))
    finally:
        usage = usage_service.record_all(db, user, [("search_overview", item) for _, item in rag.usage_calls])
        db.add(AuditLog(
            user_id=user.id,
            action="search_overview",
            details={"query": payload.query, "workspace_id": workspace_id, "filtered": document_ids is not None},
        ))
        db.commit()

    if result.confidence == "none":
        body = _unavailable("The matching passages don't answer this directly; see the results below.")
    else:
        body = {
            "available": True,
            "overview": result.answer,
            "sources": [source.to_dict() for source in result.sources],
            "confidence": result.confidence,
            "reason": None,
            "rate_limited": False,
            "cached": False,
            "usage": {
                "input_tokens": sum(item["input_tokens"] for item in usage),
                "output_tokens": sum(item["output_tokens"] for item in usage),
            } if usage else None,
        }
    _store_overview(key, body)
    return body
