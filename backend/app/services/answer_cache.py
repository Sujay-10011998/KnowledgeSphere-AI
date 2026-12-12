"""Reuse a finished answer for the same question over the same, unchanged documents.

The key covers the user, the normalized question, the scope (workspace,
knowledge base, attached documents, deep research) and a fingerprint of every
document in scope (id + checksum). Any upload, new version or deletion in scope
changes the fingerprint, so a stale answer is never served; old rows are
removed by `forget_document` and by age (ANSWER_CACHE_TTL_SECONDS).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.ai.rag.citation_service import Source
from app.ai.rag.rag_service import RAGAnswer
from app.core.config import settings
from app.models.platform import AnswerCache

logger = logging.getLogger(__name__)


def cache_key(user_id: int, question: str, *, workspace_id, knowledge_base_id, attached_ids, deep: bool, documents) -> str:
    fingerprint = sorted((document.id, document.checksum or "") for document in documents)
    material = json.dumps([
        user_id, " ".join(question.lower().split()), workspace_id, knowledge_base_id,
        sorted(attached_ids or []), bool(deep), fingerprint,
    ], default=str)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _naive(value: datetime) -> datetime:
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


def lookup(db: Session, key: str) -> RAGAnswer | None:
    if not settings.answer_cache_enabled:
        return None
    row = db.scalar(select(AnswerCache).where(AnswerCache.cache_key == key))
    if row is None:
        return None
    age = _naive(datetime.now(timezone.utc)) - _naive(row.created_at)
    if age > timedelta(seconds=settings.answer_cache_ttl_seconds):
        db.delete(row)
        return None
    row.hits += 1
    payload = row.payload or {}
    sources = [
        Source(
            index=item["index"], document_id=item["document_id"], filename=item["filename"],
            page_number=item.get("page_number"),
            chunk_indexes=[item["chunk_index"]] if item.get("chunk_index") is not None else [],
            text=item.get("excerpt") or "", relevance=item.get("relevance") or "medium",
            cited=bool(item.get("cited")), highlight=item.get("highlight"),
        )
        for item in payload.get("sources", [])
    ]
    retrieval = {**(payload.get("retrieval") or {}), "cached": True}
    extra = {key: value for key, value in (payload.get("extra") or {}).items()}
    return RAGAnswer(payload.get("answer", ""), sources, payload.get("confidence", "medium"),
                     list(payload.get("limitations") or []), retrieval, extra)


def store(db: Session, key: str, user_id: int, result: RAGAnswer) -> None:
    if not settings.answer_cache_enabled or result.confidence == "none" or result.extra.get("failed"):
        return
    payload = {
        "answer": result.answer,
        "sources": [source.to_dict() for source in result.sources],
        "confidence": result.confidence,
        "limitations": result.evidence_limitations,
        "retrieval": {key: value for key, value in result.retrieval.items() if key != "cached"},
        "extra": {key: value for key, value in result.extra.items() if key in {"follow_ups", "tabular"}},
    }
    document_ids = sorted({source.document_id for source in result.sources})
    existing = db.scalar(select(AnswerCache).where(AnswerCache.cache_key == key))
    if existing is not None:
        existing.payload, existing.document_ids, existing.created_at = payload, document_ids, datetime.now(timezone.utc)
    else:
        db.add(AnswerCache(cache_key=key, user_id=user_id, payload=payload, document_ids=document_ids))


def forget_document(db: Session, document_id: int) -> int:
    """Drop cached answers that cited this document."""
    rows = [row for row in db.scalars(select(AnswerCache)).all() if document_id in (row.document_ids or [])]
    for row in rows:
        db.delete(row)
    return len(rows)


def purge_expired(db: Session) -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=settings.answer_cache_ttl_seconds)
    db.execute(delete(AnswerCache).where(AnswerCache.created_at < cutoff))
