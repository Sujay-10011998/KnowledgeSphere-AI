"""Keeps the Chroma index in step with the chunks stored in SQL."""
from __future__ import annotations

import json
import logging
import threading

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.vector_store.chroma_client import ChromaClient
from app.core.config import settings
from app.models.document import Document
from app.models.document_chunk import DocumentChunk

logger = logging.getLogger(__name__)


def vector_store_enabled() -> bool:
    return settings.vector_store.strip().lower() == "chroma"


class IndexManager:
    def __init__(self, client: ChromaClient | None = None) -> None:
        self.client = client or ChromaClient(
            persist_directory=settings.chroma_persist_directory,
            collection_name=settings.chroma_collection_name,
            mode=settings.chroma_mode,
            host=settings.chroma_host,
            port=settings.chroma_port,
            ssl=settings.chroma_ssl,
        )
        # (model, document_id) pairs known to be fully indexed in this process.
        self._indexed: set[tuple[str, int]] = set()
        self._lock = threading.Lock()

    # ------------------------------------------------------------ writes
    def index_chunks(self, model_name: str, document: Document, chunks: list[DocumentChunk], vectors: list[list[float]]) -> None:
        """Replace a document's vectors with the given chunks."""
        self.client.delete_documents(model_name, [document.id])
        if chunks:
            self.client.upsert(
                model_name,
                ids=[f"chunk-{chunk.id}" for chunk in chunks],
                embeddings=vectors,
                documents=[chunk.chunk_text for chunk in chunks],
                metadatas=[
                    {
                        "chunk_id": chunk.id,
                        "document_id": document.id,
                        "chunk_index": chunk.chunk_index,
                        "page_number": chunk.page_number,
                        "organization_id": document.organization_id,
                        "workspace_id": document.workspace_id,
                        "owner_id": document.owner_id,
                        "filename": document.filename,
                    }
                    for chunk in chunks
                ],
            )
        with self._lock:
            self._indexed.add((model_name, document.id))

    def delete_document(self, document_id: int) -> None:
        """Remove a document's vectors from every model's collection we know of."""
        with self._lock:
            models = {model for model, indexed_id in self._indexed if indexed_id == document_id}
            self._indexed = {item for item in self._indexed if item[1] != document_id}
        models.add(_current_model_name())
        for model_name in models:
            try:
                self.client.delete_documents(model_name, [document_id])
            except Exception:
                logger.warning("Could not delete vectors of document %s", document_id, exc_info=True)

    def forget(self, document_id: int) -> None:
        with self._lock:
            self._indexed = {item for item in self._indexed if item[1] != document_id}

    # ------------------------------------------------------------- sync
    def ensure_indexed(self, db: Session, document_ids: list[int], embedding_service) -> None:
        """Index any of these documents whose chunks are missing from Chroma.

        Uses the embeddings already stored in SQL when they were produced by
        the current model; embeds (and stores) the rest.
        """
        model_name = embedding_service.model_name
        with self._lock:
            unknown = [item for item in document_ids if (model_name, item) not in self._indexed]
        if not unknown:
            return
        sql_counts = dict(db.execute(
            select(DocumentChunk.document_id, func.count(DocumentChunk.id))
            .where(DocumentChunk.document_id.in_(unknown))
            .group_by(DocumentChunk.document_id)
        ).all())
        vector_counts = self.client.chunk_counts(model_name, unknown)
        stale = [item for item in unknown if sql_counts.get(item, 0) != vector_counts.get(item, 0)]
        with self._lock:
            self._indexed.update((model_name, item) for item in unknown if item not in stale)
        for document_id in stale:
            self._reindex_document(db, document_id, embedding_service)

    def _reindex_document(self, db: Session, document_id: int, embedding_service) -> None:
        model_name = embedding_service.model_name
        document = db.get(Document, document_id)
        if document is None:
            return
        chunks = db.scalars(
            select(DocumentChunk).where(DocumentChunk.document_id == document_id).order_by(DocumentChunk.chunk_index)
        ).all()
        missing = [chunk for chunk in chunks if chunk.embedding_model != model_name or not chunk.embedding_json]
        if missing:
            vectors = embedding_service.embed([chunk.chunk_text for chunk in missing])
            for chunk, vector in zip(missing, vectors):
                chunk.embedding_json = json.dumps(vector, separators=(",", ":"))
                chunk.embedding_model = model_name
            db.flush()
        self.index_chunks(model_name, document, list(chunks), [json.loads(chunk.embedding_json) for chunk in chunks])
        logger.info("Indexed %s chunks of document %s into the vector store", len(chunks), document_id)


def _current_model_name() -> str:
    provider = settings.embedding_provider.strip().lower()
    if provider == "ollama":
        return settings.ollama_embedding_model
    return settings.embedding_model


_manager: IndexManager | None = None
_manager_lock = threading.Lock()


def get_index_manager() -> IndexManager:
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = IndexManager()
        return _manager


def reset_index_manager(manager: IndexManager | None = None) -> None:
    """Swap the process-wide manager (tests use a temporary directory)."""
    global _manager
    with _manager_lock:
        _manager = manager
