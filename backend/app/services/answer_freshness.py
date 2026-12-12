"""Answers that may be out of date because a document they cite changed.

`stale_sources` is computed when messages are read: a cited document that got a
new version after the answer, or was deleted, makes the answer possibly stale.
`document_changed` (a post-processing hook) drops cached answers citing it.
"""
from __future__ import annotations

from datetime import datetime, timezone
import logging

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.document_version import DocumentVersion

logger = logging.getLogger(__name__)


def _naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


def _cited_documents(message) -> dict[int, str]:
    metadata = message.citation_metadata or {}
    sources = metadata.get("sources") or []
    cited = [item for item in sources if item.get("cited")] or sources
    found: dict[int, str] = {}
    for item in cited:
        document_id = item.get("document_id")
        if isinstance(document_id, int) and document_id > 0:
            found.setdefault(document_id, item.get("filename") or "document")
    return found


def stale_sources(db: Session, messages: list) -> dict[int, list[dict]]:
    """message id -> [{"document_id", "filename", "reason": "updated" | "deleted"}] for assistant messages."""
    cited = {message.id: _cited_documents(message) for message in messages if message.role == "assistant"}
    document_ids = {document_id for documents in cited.values() for document_id in documents}
    if not document_ids:
        return {}
    latest_version = dict(db.execute(
        select(DocumentVersion.document_id, func.max(DocumentVersion.created_at))
        .where(DocumentVersion.document_id.in_(document_ids), DocumentVersion.version_number > 1)
        .group_by(DocumentVersion.document_id)
    ).all())
    existing = {
        row.id: row.is_deleted
        for row in db.execute(select(Document.id, Document.is_deleted).where(Document.id.in_(document_ids))).all()
    }
    result: dict[int, list[dict]] = {}
    by_id = {message.id: message for message in messages}
    for message_id, documents in cited.items():
        answered = _naive(by_id[message_id].created_at)
        items = []
        for document_id, filename in documents.items():
            if existing.get(document_id, True):
                items.append({"document_id": document_id, "filename": filename, "reason": "deleted"})
                continue
            changed = _naive(latest_version.get(document_id))
            if changed is not None and answered is not None and changed > answered:
                items.append({"document_id": document_id, "filename": filename, "reason": "updated"})
        if items:
            result[message_id] = items
    return result


def document_changed(document_id: int) -> None:
    """Post-processing hook: cached answers citing a re-processed document are dropped."""
    from app.core.database import SessionLocal
    from app.services.answer_cache import forget_document

    with SessionLocal() as db:
        if forget_document(db, document_id):
            db.commit()
