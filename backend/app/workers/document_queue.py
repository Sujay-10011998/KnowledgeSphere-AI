"""In-process background queue for document processing.

Uploads return as soon as the file is stored; processing runs here
afterwards, in two overlapping stages:

* extraction (reading, OCR, chunking): up to EXTRACTION_WORKERS documents at
  once, so a batch of uploads doesn't wait in single file for text extraction;
* embedding and storing: one document at a time on a single worker, which
  keeps CPU-heavy embedding from starving the API and guarantees the embedding
  model is only ever loaded once.

With TASK_QUEUE=celery, documents go to a Celery worker instead (see
app/workers/celery_app.py), so several API processes can share one queue and
processing survives API restarts.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
import os

from app.core.config import settings
from app.document_processing.pipeline.processing_pipeline import DocumentProcessingPipeline

logger = logging.getLogger(__name__)

# Documents in these states are owned by the queue; nothing else may process them.
# "indexing": text and chunks are stored (keyword-searchable), vectors are being made.
IN_FLIGHT_STATUSES = frozenset({"queued", "processing", "indexing"})
# Chat/search re-process documents that lack text or chunks (legacy recovery).
# They must skip in-flight documents (the queue owns them) and documents
# already known to have no extractable text (re-extracting changes nothing).
SKIP_INLINE_PROCESSING = IN_FLIGHT_STATUSES | {"completed_without_text"}

# Embedding, model warm-up and vector backfill: strictly one at a time.
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="document-processing")
# Text extraction and OCR for several documents at once.
EXTRACTION_WORKERS = max(1, min(3, (os.cpu_count() or 2) // 2))
_extract_executor = ThreadPoolExecutor(max_workers=EXTRACTION_WORKERS, thread_name_prefix="document-extraction")


def _notify(document_id: int) -> None:
    from app.services.notification_service import notify_document_result

    try:
        notify_document_result(document_id)
    except Exception:
        logger.exception("Could not send the processing notification for document %s", document_id)
    from app.services.post_processing import run_after_processing

    run_after_processing(document_id)


def _index_stage(prepared) -> None:
    try:
        result = DocumentProcessingPipeline().index(prepared)
        logger.info("Processed document %s: %s", prepared.document_id, result.get("status"))
    except Exception:
        # The pipeline already marked the document and its job as failed.
        logger.exception("Background indexing failed for document %s", prepared.document_id)
    _notify(prepared.document_id)


def _extract_stage(document_id: int) -> None:
    try:
        prepared = DocumentProcessingPipeline().prepare(document_id)
    except Exception:
        logger.exception("Background extraction failed for document %s", document_id)
        _notify(document_id)
        return
    _executor.submit(_index_stage, prepared)


def process_now(document_id: int) -> None:
    """Process one document start to finish and tell its owner how it went (Celery worker)."""
    try:
        result = DocumentProcessingPipeline().process(document_id)
        logger.info("Processed document %s: %s", document_id, result.get("status"))
    except Exception:
        # The pipeline already marked the document and its job as failed.
        logger.exception("Background processing failed for document %s", document_id)
    _notify(document_id)


def _use_celery() -> bool:
    return settings.task_queue.strip().lower() == "celery"


def enqueue_document(document_id: int) -> None:
    """Schedule a stored document for extraction and indexing."""
    if _use_celery():
        try:
            from app.workers.celery_app import process_document_task

            process_document_task.delay(document_id)
            return
        except Exception:
            logger.exception("Could not reach the Celery broker; processing document %s in-process", document_id)
    _extract_executor.submit(_extract_stage, document_id)


def requeue_images_without_description(session) -> list[int]:
    """Queue images stored before image description existed (or while it was off).

    Their text is only what OCR read, so a photo has little or nothing to search or
    summarize. Called at startup; an image is picked up only while descriptions are
    available, and once its text has a description it is not picked up again.
    """
    from pathlib import Path

    from sqlalchemy import select

    from app.ai.vision import image_description_available
    from app.document_processing.extractors.image_extractor import DESCRIPTION_HEADING
    from app.document_processing.ingestion.file_registry import IMAGE_EXTENSIONS
    from app.models.document import Document
    from app.models.processing_job import ProcessingJob

    if not image_description_available():
        return []
    candidates = session.scalars(
        select(Document).where(
            Document.status.in_(("completed", "completed_without_text", "failed")),
            Document.is_deleted.is_(False),
        )
    ).all()
    stale = [
        document for document in candidates
        if Path(document.filename or "").suffix.lower() in IMAGE_EXTENSIONS
        and DESCRIPTION_HEADING not in (document.extracted_text or "")
        and document.storage_path and Path(document.storage_path).is_file()
    ]
    for document in stale:
        document.status = "queued"
        job = session.scalars(
            select(ProcessingJob).where(ProcessingJob.document_id == document.id).order_by(ProcessingJob.id.desc())
        ).first()
        if job:
            job.status = "queued"
            job.error = None
        else:
            session.add(ProcessingJob(document_id=document.id, status="queued"))
    session.commit()
    if stale:
        logger.info("Re-processing %s image(s) to add an AI description", len(stale))
    return [document.id for document in stale]


def status() -> dict:
    """Queue health for /health/ready."""
    if _use_celery():
        try:
            from app.workers.celery_app import celery_app

            with celery_app.connection_for_write() as connection:
                connection.ensure_connection(max_retries=1, timeout=3)
            return {"ok": True, "mode": "celery"}
        except Exception as exc:
            return {"ok": False, "mode": "celery", "error": exc.__class__.__name__}
    return {
        "ok": True,
        "mode": "thread",
        "waiting": _executor._work_queue.qsize() + _extract_executor._work_queue.qsize(),
        "extraction_workers": EXTRACTION_WORKERS,
    }


def _load_embedding_model() -> None:
    from app.ai.embeddings.embedding_service import create_embedding_provider

    try:
        create_embedding_provider()
        logger.info("Embedding model %s is ready", settings.embedding_model)
    except Exception:
        logger.warning("Embedding model warm-up failed; documents will fall back to keyword search", exc_info=True)


def warm_up_embedding_model() -> None:
    """Load a local embedding model ahead of the first upload or search."""
    if settings.embedding_provider.strip().lower() in {"sentence_transformers", "sentence-transformers"}:
        _executor.submit(_load_embedding_model)


def _warm_up_reranker() -> None:
    from app.ai.retrieval import reranker

    reranker.warm_up()


def warm_up_reranker() -> None:
    """Load the cross-encoder ahead of the first chat or search."""
    if settings.reranker_enabled:
        _executor.submit(_warm_up_reranker)


def _sync_vector_index() -> None:
    """Backfill the vector store with documents indexed before it existed."""
    from sqlalchemy import select

    from app.ai.embeddings.embedding_service import EmbeddingService
    from app.ai.vector_store.index_manager import get_index_manager
    from app.core.database import SessionLocal
    from app.models.document import Document

    try:
        with SessionLocal() as db:
            document_ids = list(db.scalars(
                select(Document.id).where(
                    Document.is_deleted.is_(False),
                    Document.status.in_({"completed", "completed_keyword_only"}),
                )
            ).all())
            if not document_ids:
                return
            get_index_manager().ensure_indexed(db, document_ids, EmbeddingService())
            db.commit()
        logger.info("Vector store is in sync for %s documents", len(document_ids))
    except Exception:
        logger.warning("Vector store backfill failed; documents are indexed on first query instead", exc_info=True)


def sync_vector_index() -> None:
    from app.ai.vector_store.index_manager import vector_store_enabled

    if vector_store_enabled():
        _executor.submit(_sync_vector_index)


def shutdown() -> None:
    _extract_executor.shutdown(wait=False, cancel_futures=True)
    _executor.shutdown(wait=False, cancel_futures=True)
