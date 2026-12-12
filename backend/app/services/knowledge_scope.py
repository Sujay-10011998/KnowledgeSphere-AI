"""The documents and chunks a user may retrieve from, for search and chat."""
from __future__ import annotations

from dataclasses import dataclass, field
import logging
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from app.document_processing.pipeline.processing_pipeline import DocumentProcessingPipeline
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.knowledge_base import KnowledgeBase, knowledge_base_documents
from app.models.workspace import WorkspaceMember
from app.workers.document_queue import SKIP_INLINE_PROCESSING

logger = logging.getLogger(__name__)


@dataclass
class KnowledgeScope:
    documents: list[Document]
    chunks: list[object]
    processing_errors: list[str] = field(default_factory=list)
    pending_documents: list[str] = field(default_factory=list)

    @property
    def filenames(self) -> dict[int, str]:
        return {document.id: document.filename for document in self.documents}


def authorized_documents_query(user, workspace_id: int | None, knowledge_base: KnowledgeBase | None):
    query = select(Document).where(Document.is_deleted.is_(False))
    if user.organization_id is not None:
        query = query.where(Document.organization_id == user.organization_id)
        if user.role != "ADMIN" and workspace_id is None:
            query = query.where(
                (Document.workspace_id.is_(None))
                | Document.workspace_id.in_(
                    select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user.id)
                )
            )
    else:
        query = query.where(Document.owner_id == user.id)
    if workspace_id is not None:
        query = query.where(Document.workspace_id == workspace_id)
    if knowledge_base is not None:
        query = query.join(
            knowledge_base_documents,
            knowledge_base_documents.c.document_id == Document.id,
        ).where(knowledge_base_documents.c.knowledge_base_id == knowledge_base.id)
    return query


def load_knowledge_scope(
    db: Session,
    user,
    workspace_id: int | None = None,
    knowledge_base: KnowledgeBase | None = None,
    document_ids: list[int] | None = None,
) -> KnowledgeScope:
    """The user's authorized documents (optionally only `document_ids`) and their chunks."""
    query = authorized_documents_query(user, workspace_id, knowledge_base)
    if document_ids is not None:
        query = query.where(Document.id.in_(document_ids))
    documents = list(db.scalars(query).all())
    processing_errors: list[str] = []
    pending = [document.filename for document in documents if document.status in {"queued", "processing"}]

    document_ids = [document.id for document in documents]
    has_chunks = set()
    if document_ids:
        has_chunks = set(db.scalars(
            select(DocumentChunk.document_id).where(DocumentChunk.document_id.in_(document_ids)).distinct()
        ).all())
    for document in documents:
        # Legacy recovery: documents stored before background processing
        # existed may have no text or chunks yet.
        if document.status in SKIP_INLINE_PROCESSING:
            continue
        if (document.extracted_text or "").strip() and document.id in has_chunks:
            continue
        try:
            DocumentProcessingPipeline(db=db).process(document.id)
            db.refresh(document)
        except Exception:
            logger.exception("Inline processing failed for document %s", document.id)
            processing_errors.append(document.filename)

    chunks: list[object] = []
    if document_ids:
        # Embeddings stay in SQL; retrieval reads vectors from the vector
        # store, so don't load ~10 KB of JSON per chunk here.
        chunk_query = select(DocumentChunk).options(load_only(
            DocumentChunk.id,
            DocumentChunk.document_id,
            DocumentChunk.workspace_id,
            DocumentChunk.organization_id,
            DocumentChunk.chunk_index,
            DocumentChunk.chunk_text,
            DocumentChunk.page_number,
            DocumentChunk.embedding_model,
        )).where(DocumentChunk.document_id.in_(document_ids))
        if workspace_id is not None:
            chunk_query = chunk_query.where(DocumentChunk.workspace_id == workspace_id)
        if user.organization_id is not None:
            chunk_query = chunk_query.where(DocumentChunk.organization_id == user.organization_id)
        chunks = list(db.scalars(chunk_query.order_by(DocumentChunk.document_id, DocumentChunk.chunk_index)).all())
    if not chunks:
        # Last resort for documents that have text but could not be chunked.
        for document in documents:
            text = document.extracted_text or ""
            for index, start in enumerate(range(0, len(text), 1000)):
                chunks.append(SimpleNamespace(
                    id=f"{document.id}:{index}",
                    document_id=document.id,
                    chunk_index=index,
                    chunk_text=text[start:start + 1200],
                    page_number=None,
                    embedding_json=None,
                    embedding_model=None,
                ))
    return KnowledgeScope(documents, chunks, processing_errors, pending)
