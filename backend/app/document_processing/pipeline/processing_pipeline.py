"""Extract, chunk, embed and store one document.

Processing has two stages so the queue can overlap them across documents:

* ``prepare``: read the file, extract text (OCR when needed), normalize and
  chunk it. Pure CPU/disk work with no transaction held open, so several
  documents can be prepared at once.
* ``index``: store text and chunks in one transaction, inserting all chunks in
  one batched statement. The document is searchable by keyword from this
  moment (status ``indexing``). Then embed the chunks and store the vectors in
  batched updates; the document finishes as ``completed``.

``process`` runs both, for callers that want the whole thing in one call.

Database round trips matter: the database may be a remote server, where each
statement costs network latency, so chunks are inserted in one batch and
their vectors written in batches (see ``executemany_mode`` in core.database),
never one row at a time.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
import logging
from types import SimpleNamespace

import httpx
from sqlalchemy import delete, insert, select, update
from sqlalchemy.orm import Session

from app.ai.embeddings.embedding_service import EmbeddingService
from app.ai.vector_store.index_manager import get_index_manager, vector_store_enabled
from app.core.database import SessionLocal
from app.document_processing.chunking.chunking_service import ChunkingService
from app.document_processing.ingestion.ingestion_service import IngestionService
from app.document_processing.normalization.text_normalizer import normalize_text
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.document_version import DocumentVersion
from app.models.processing_job import ProcessingJob

logger = logging.getLogger(__name__)

# Text and chunks are stored (keyword search works); vectors are being computed.
INDEXING_STATUS = "indexing"


def _drop_vectors(document_id: int) -> None:
    if not vector_store_enabled():
        return
    try:
        get_index_manager().delete_document(document_id)
    except Exception:
        logger.warning("Could not remove old vectors of document %s", document_id, exc_info=True)


def _index_vectors(document, chunks, vectors, model_name: str) -> bool:
    """Write the new chunk vectors to the vector store.

    Failure is not fatal: the embeddings are stored in SQL, and retrieval
    re-indexes documents missing from the vector store on first use.
    """
    if not vector_store_enabled():
        return False
    try:
        get_index_manager().index_chunks(model_name, document, chunks, vectors)
        return True
    except Exception:
        logger.warning("Vector indexing failed for document %s; it will be retried on first query", document.id, exc_info=True)
        return False


@dataclass
class PreparedDocument:
    """Everything ``index`` needs, as plain values (no ORM objects cross threads)."""

    document_id: int
    organization_id: int | None
    workspace_id: int | None
    owner_id: int | None
    filename: str
    version_id: int | None
    text: str
    chunks: list = field(default_factory=list)


def _mark_failed(db: Session, document_id: int, error: Exception) -> None:
    db.rollback()
    db.execute(update(Document).where(Document.id == document_id).values(status="failed"))
    job = db.scalar(select(ProcessingJob).where(ProcessingJob.document_id == document_id).order_by(ProcessingJob.id.desc()).limit(1))
    if job:
        job.status = "failed"
        job.error = str(error)
    db.commit()


def _no_text_reason() -> str:
    from app.document_processing.ocr.ocr_service import ocr_available

    if ocr_available():
        return "No readable text was found in this file, even with OCR."
    return (
        "No readable text was extracted. Scanned pages and images need OCR, which is "
        "unavailable (install rapidocr_onnxruntime or enable OCR_ENABLED)."
    )


class DocumentProcessingPipeline:
    def __init__(self, db: Session | None = None) -> None:
        self.db = db

    def _session(self) -> tuple[Session, bool]:
        return (self.db, False) if self.db is not None else (SessionLocal(), True)

    def process(self, document_id: int) -> dict:
        return self.index(self.prepare(document_id))

    def prepare(self, document_id: int) -> PreparedDocument:
        db, owns_db = self._session()
        try:
            document = db.get(Document, document_id)
            if not document:
                raise ValueError("Document not found")
            job = db.scalar(select(ProcessingJob).where(ProcessingJob.document_id == document_id).order_by(ProcessingJob.id.desc()).limit(1))
            if job:
                job.status = "running"
                job.attempts = (job.attempts or 0) + 1
            document.status = "processing"
            version_id = db.scalar(
                select(DocumentVersion.id)
                .where(DocumentVersion.document_id == document_id)
                .order_by(DocumentVersion.version_number.desc())
                .limit(1)
            )
            prepared = PreparedDocument(
                document_id=document.id,
                organization_id=document.organization_id,
                workspace_id=document.workspace_id,
                owner_id=document.owner_id,
                filename=document.filename,
                version_id=version_id,
                text="",
            )
            storage_path = document.storage_path
            db.commit()  # status=processing is visible while the file is read

            text = normalize_text(IngestionService().extract(storage_path))
            prepared.text = text
            prepared.chunks = ChunkingService().chunk(text)
            return prepared
        except Exception as exc:
            _mark_failed(db, document_id, exc)
            raise
        finally:
            if owns_db:
                db.close()

    def index(self, prepared: PreparedDocument) -> dict:
        """Store the chunks (searchable by keyword at once), then embed them.

        1. One transaction replaces the old chunks with the new ones and sets
           the status to ``indexing``: from here the document can be searched
           and cited with keyword retrieval, seconds after upload.
        2. The chunks are embedded with no transaction open (the slow part).
        3. The vectors are stored in batched UPDATEs and the final status is
           set; then the vector store is updated.
        """
        document_id = prepared.document_id
        texts = [chunk.text for chunk in prepared.chunks]
        text = prepared.text

        # ---- 1. text and chunks
        db, owns_db = self._session()
        try:
            document = db.get(Document, document_id)
            if document is None or document.is_deleted:
                return self._deleted(document_id)
            db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
            rows = [
                {
                    "organization_id": document.organization_id,
                    "workspace_id": document.workspace_id,
                    "document_id": document_id,
                    "document_version_id": prepared.version_id,
                    "chunk_index": chunk.index,
                    "chunk_text": chunk.text,
                    "page_number": chunk.page_number,
                    "stable_chunk_id": sha256(
                        f"{document_id}:{prepared.version_id or 0}:{chunk.index}:{chunk.text}".encode("utf-8")
                    ).hexdigest(),
                    "source_metadata": document.filename,
                }
                for chunk in prepared.chunks
            ]
            if rows:
                # One bulk INSERT (no RETURNING, so every dialect batches it),
                # then one SELECT for the new ids.
                db.execute(insert(DocumentChunk), rows)
            ids = dict(db.execute(
                select(DocumentChunk.chunk_index, DocumentChunk.id).where(DocumentChunk.document_id == document_id)
            ).all())
            chunk_records = [
                SimpleNamespace(id=ids[row["chunk_index"]], chunk_index=row["chunk_index"], chunk_text=row["chunk_text"], page_number=row["page_number"])
                for row in rows
            ]
            document.extracted_text = text
            if texts:
                document.status = INDEXING_STATUS
            db.commit()
        except Exception as exc:
            _mark_failed(db, document_id, exc)
            if owns_db:
                db.close()
            raise
        if owns_db:
            db.close()
        _drop_vectors(document_id)

        # ---- 2. embeddings, no transaction open
        indexing_error = None
        vectors = None
        model_name = None
        if texts:
            try:
                embedding_service = EmbeddingService()
                model_name = embedding_service.model_name
                vectors = embedding_service.embed(texts)
            except (RuntimeError, ValueError, OSError, httpx.HTTPError) as exc:
                indexing_error = str(exc)
                vectors = None
        elif text.strip():
            indexing_error = "No indexable text chunks were produced."
        else:
            indexing_error = _no_text_reason()

        # ---- 3. vectors and final status
        db, owns_db = self._session()
        try:
            document = db.get(Document, document_id)
            if document is None or document.is_deleted:
                return self._deleted(document_id)
            if vectors is not None:
                db.execute(update(DocumentChunk), [
                    {"id": record.id, "embedding_json": json.dumps(vector, separators=(",", ":")), "embedding_model": model_name}
                    for record, vector in zip(chunk_records, vectors)
                ])
            document.status = (
                "completed" if text and indexing_error is None
                else "completed_keyword_only" if text
                else "completed_without_text"
            )
            if prepared.version_id is not None:
                db.execute(
                    update(DocumentVersion)
                    .where(DocumentVersion.id == prepared.version_id)
                    .values(processing_status=document.status)
                )
            job = db.scalar(select(ProcessingJob).where(ProcessingJob.document_id == document_id).order_by(ProcessingJob.id.desc()).limit(1))
            if job:
                job.status = (
                    "completed" if not indexing_error
                    else "indexing_failed" if text
                    else "extraction_empty"
                )
                job.error = indexing_error
            status = document.status
            db.commit()
        except Exception as exc:
            _mark_failed(db, document_id, exc)
            raise
        finally:
            if owns_db:
                db.close()

        vector_indexed = False
        if vectors is not None and model_name is not None:
            document_record = SimpleNamespace(
                id=document_id,
                organization_id=prepared.organization_id,
                workspace_id=prepared.workspace_id,
                owner_id=prepared.owner_id,
                filename=prepared.filename,
            )
            vector_indexed = _index_vectors(document_record, chunk_records, vectors, model_name)
        return {
            "vector_indexed": vector_indexed,
            "document_id": document_id,
            "chunk_count": len(prepared.chunks),
            "status": status,
            "semantic_indexed": indexing_error is None and bool(prepared.chunks),
            "indexing_error": indexing_error,
        }

    @staticmethod
    def _deleted(document_id: int) -> dict:
        # Deleted while it was being processed: nothing more to store.
        return {"vector_indexed": False, "document_id": document_id, "chunk_count": 0,
                "status": "deleted", "semantic_indexed": False, "indexing_error": None}
