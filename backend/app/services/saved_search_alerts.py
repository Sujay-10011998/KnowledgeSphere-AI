"""Saved-search alerts: tell people when a newly processed document matches a saved search."""
from __future__ import annotations

from datetime import date, datetime, timezone
import logging
import math

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.retrieval.relevance import content_terms, tokenize
from app.models.collaboration import SavedSearch
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.knowledge_base import KnowledgeBase
from app.models.notification import Notification
from app.models.user import User
from app.services import notification_service
from app.services.knowledge_scope import authorized_documents_query

logger = logging.getLogger(__name__)

EXTENSION_ALIASES = {"htm": "html", "jpeg": "jpg", "tif": "tiff"}
MAX_TEXT_CHARS = 2_000_000


def _extension(filename: str) -> str:
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return EXTENSION_ALIASES.get(extension, extension)


def _as_list(value) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _as_int(value) -> int | None:
    try:
        return int(value) if value not in (None, "", False) else None
    except (TypeError, ValueError):
        return None


def _as_date(value) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def passes_filters(db: Session, owner: User, document: Document, filters: dict | None) -> bool:
    """The saved filters (file types, categories, tags, knowledge base, workspace, upload dates),
    and the owner's right to read the document."""
    filters = filters if isinstance(filters, dict) else {}
    workspace_id = _as_int(filters.get("workspace_id"))
    if workspace_id is not None and document.workspace_id != workspace_id:
        return False
    knowledge_base = None
    knowledge_base_id = _as_int(filters.get("knowledge_base_id"))
    if knowledge_base_id is not None:
        knowledge_base = db.get(KnowledgeBase, knowledge_base_id)
        if knowledge_base is None:
            return False
    readable = db.scalar(
        authorized_documents_query(owner, None, knowledge_base).with_only_columns(Document.id).where(Document.id == document.id)
    )
    if readable is None:
        return False
    types = {EXTENSION_ALIASES.get(item.lower().lstrip("."), item.lower().lstrip(".")) for item in _as_list(filters.get("file_types"))}
    if types and _extension(document.filename) not in types:
        return False
    categories = {item.lower() for item in _as_list(filters.get("categories"))}
    if categories and (document.category or "").lower() not in categories:
        return False
    tags = {item.lower() for item in _as_list(filters.get("tags"))}
    if tags:
        document_tags = {str(item).strip().lower() for item in (document.tags or []) if str(item).strip()} if isinstance(document.tags, list) else set()
        if not tags & document_tags:
            return False
    created = (document.created_at or datetime.now(timezone.utc)).date()
    after, before = _as_date(filters.get("uploaded_after")), _as_date(filters.get("uploaded_before"))
    if after and created < after:
        return False
    if before and created > before:
        return False
    return True


def matches_query(query: str, tokens: set[str]) -> bool:
    """Keyword match of the query's content terms: all of them for short queries,
    three quarters for longer ones. A filter-only search (no terms) matches."""
    terms = content_terms(query or "")
    if not terms:
        return True
    found = sum(1 for term in terms if term in tokens)
    needed = len(terms) if len(terms) <= 3 else math.ceil(len(terms) * 0.75)
    return found >= needed


def _document_tokens(db: Session, document: Document) -> set[str]:
    chunks = db.scalars(select(DocumentChunk.chunk_text).where(DocumentChunk.document_id == document.id)).all()
    text = "\n".join(chunks) if chunks else (document.extracted_text or "")
    parts = [document.filename or "", text[:MAX_TEXT_CHARS], " ".join(document.tags or []) if isinstance(document.tags, list) else ""]
    return set(tokenize("\n".join(parts)))


def _already_alerted(db: Session, user_id: int, search_id: int, document_id: int) -> bool:
    for data in db.scalars(select(Notification.data).where(
        Notification.user_id == user_id,
        Notification.type == "saved_search_match",
        Notification.link == f"/documents/{document_id}",
    )).all():
        if isinstance(data, dict) and data.get("saved_search_id") == search_id:
            return True
    return False


def check_document(db: Session, document_id: int) -> int:
    """Create the alerts for one document in `db` (the caller commits); returns how many."""
    document = db.get(Document, document_id)
    if document is None or document.is_deleted or not str(document.status or "").startswith("completed"):
        return 0
    owners = select(User.id).where(User.is_active.is_(True), User.is_deleted.is_(False))
    if document.organization_id is not None:
        owners = owners.where(User.organization_id == document.organization_id)
    else:
        owners = owners.where(User.id == document.owner_id)
    searches = db.scalars(select(SavedSearch).where(
        SavedSearch.alert.is_(True),
        SavedSearch.user_id.in_(owners),
    ).order_by(SavedSearch.id)).all()
    if not searches:
        return 0
    tokens: set[str] | None = None
    created = 0
    for search in searches:
        owner = db.get(User, search.user_id)
        if owner is None or not passes_filters(db, owner, document, search.filters):
            continue
        if tokens is None:
            tokens = _document_tokens(db, document)
        if not matches_query(search.query, tokens):
            continue
        if _already_alerted(db, owner.id, search.id, document.id):
            continue
        label = f"“{search.query.strip()}”" if search.query.strip() else "its filters"
        notification = notification_service.notify(
            db, owner, "saved_search_match",
            f"New match for “{search.name}”: {document.filename}",
            f"{document.filename} matches your saved search {label}.",
            f"/documents/{document.id}",
            {"saved_search_id": search.id, "document_id": document.id},
        )
        search.last_alerted_at = datetime.now(timezone.utc)
        if notification is not None:
            created += 1
    return created


def check_new_document(document_id: int) -> None:
    """Post-processing hook: own database session, never raises."""
    try:
        from app.core import database

        with database.SessionLocal() as db:
            check_document(db, document_id)
            db.commit()
    except Exception:
        logger.warning("Saved-search alerts failed for document %s", document_id, exc_info=True)
