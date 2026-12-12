"""Background job dashboard: queue, failures, retry, re-indexing progress.

Administrators only; everything is scoped to the administrator's organization
(or, without one, to their own documents).
"""
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.ai.vector_store.index_manager import _current_model_name, get_index_manager, vector_store_enabled
from app.api.deps import current_user
from app.core.database import get_db
from app.models.audit_log import AuditLog
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.processing_job import ProcessingJob
from app.models.user import User
from app.workers import document_queue
from app.workers.document_queue import IN_FLIGHT_STATUSES, enqueue_document

router = APIRouter(prefix="/admin/jobs", tags=["Admin jobs"])

# Dashboard groups -> document statuses.
STATUS_GROUPS: dict[str, tuple[str, ...]] = {
    "queued": ("queued", "uploaded"),
    "processing": ("processing",),
    "indexing": ("indexing",),
    "failed": ("failed",),
    "completed": ("completed", "completed_without_text", "completed_keyword_only"),
}
MAX_VECTOR_CHECK = 500  # documents compared against the vector store per request
MAX_RETRY_ALL = 200


def _require_admin(user) -> None:
    if user.role != "ADMIN":
        raise HTTPException(status_code=403, detail="Administrator role required")


def _document_scope(user):
    base = Document.is_deleted.is_(False)
    if user.organization_id is not None:
        return base & (Document.organization_id == user.organization_id)
    return base & (Document.owner_id == user.id)


def _latest_jobs(db: Session, document_ids: list[int]) -> dict[int, ProcessingJob]:
    if not document_ids:
        return {}
    latest = (
        select(func.max(ProcessingJob.id))
        .where(ProcessingJob.document_id.in_(document_ids))
        .group_by(ProcessingJob.document_id)
    )
    jobs = db.scalars(select(ProcessingJob).where(ProcessingJob.id.in_(latest))).all()
    return {job.document_id: job for job in jobs}


def _queue_status() -> dict:
    try:
        return document_queue.status()
    except Exception as exc:  # the dashboard must load even if the broker is down
        return {"ok": False, "mode": "unknown", "error": exc.__class__.__name__}


def _reindex_progress(db: Session, user, check_vectors: bool) -> dict:
    model = _current_model_name()
    scope = _document_scope(user)
    completed = STATUS_GROUPS["completed"]
    embedded = case(
        ((DocumentChunk.embedding_json.is_not(None)) & (DocumentChunk.embedding_model == model), 1),
        else_=0,
    )
    rows = db.execute(
        select(DocumentChunk.document_id, func.count(DocumentChunk.id), func.coalesce(func.sum(embedded), 0))
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(scope, Document.status.in_(completed))
        .group_by(DocumentChunk.document_id)
    ).all()
    total_chunks = sum(int(count) for _, count, _ in rows)
    embedded_chunks = sum(int(done) for _, _, done in rows)
    missing_documents = [int(document_id) for document_id, count, done in rows if int(done) < int(count)]
    result = {
        "embedding_model": model,
        "documents": len(rows),
        "chunks": total_chunks,
        "embedded_chunks": embedded_chunks,
        "progress": round(embedded_chunks / total_chunks, 4) if total_chunks else 1.0,
        "documents_missing_embeddings": len(missing_documents),
        "vector_store": "chroma" if vector_store_enabled() else "sql",
        "vectors": None,
    }
    if check_vectors and vector_store_enabled() and rows:
        sql_counts = {int(document_id): int(count) for document_id, count, _ in rows[:MAX_VECTOR_CHECK]}
        try:
            vector_counts = get_index_manager().client.chunk_counts(model, list(sql_counts))
            stale = [item for item, count in sql_counts.items() if vector_counts.get(item, 0) != count]
            result["vectors"] = {
                "checked_documents": len(sql_counts),
                "indexed_documents": len(sql_counts) - len(stale),
                "stale_documents": len(stale),
                "vectors": sum(vector_counts.values()),
            }
        except Exception as exc:
            result["vectors"] = {"error": f"Vector store unavailable ({exc.__class__.__name__})"}
    return result


@router.get("/summary")
def jobs_summary(
    check_vectors: bool = Query(default=False, description="Also compare chunk counts with the vector store (slower)"),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """Document counts by status group, job counts, queue size and re-indexing progress."""
    _require_admin(user)
    counts = dict(db.execute(
        select(Document.status, func.count(Document.id)).where(_document_scope(user)).group_by(Document.status)
    ).all())
    groups = {group: sum(counts.get(status, 0) for status in statuses) for group, statuses in STATUS_GROUPS.items()}
    grouped_statuses = {status for statuses in STATUS_GROUPS.values() for status in statuses}
    other = {status: count for status, count in counts.items() if status not in grouped_statuses and status != "deleted"}
    document_ids = select(Document.id).where(_document_scope(user))
    job_counts = dict(db.execute(
        select(ProcessingJob.status, func.count(ProcessingJob.id))
        .where(ProcessingJob.document_id.in_(document_ids))
        .group_by(ProcessingJob.status)
    ).all())
    return {
        "documents": groups,
        "other_statuses": other,
        "jobs": job_counts,
        "queue": _queue_status(),
        "reindex": _reindex_progress(db, user, check_vectors),
        "generated_at": datetime.now(timezone.utc),
    }


@router.get("")
def list_jobs(
    status: str | None = Query(default=None, description="queued, processing, indexing, failed or completed"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """Documents with their latest processing job, newest first; failures include the error."""
    _require_admin(user)
    conditions = [_document_scope(user)]
    if status:
        if status not in STATUS_GROUPS:
            raise HTTPException(422, f"Unknown status; choose from {', '.join(STATUS_GROUPS)}")
        conditions.append(Document.status.in_(STATUS_GROUPS[status]))
    total = db.scalar(select(func.count(Document.id)).where(*conditions)) or 0
    documents = db.scalars(
        select(Document).where(*conditions).order_by(Document.updated_at.desc(), Document.id.desc()).offset(offset).limit(limit)
    ).all()
    jobs = _latest_jobs(db, [item.id for item in documents])
    owners = dict(db.execute(
        select(User.id, func.coalesce(User.full_name, User.email)).where(User.id.in_({item.owner_id for item in documents}))
    ).all()) if documents else {}
    items = []
    for document in documents:
        job = jobs.get(document.id)
        items.append({
            "document_id": document.id,
            "filename": document.filename,
            "status": document.status,
            "owner": owners.get(document.owner_id),
            "size_bytes": document.size_bytes,
            "job_id": job.id if job else None,
            "job_status": job.status if job else None,
            "attempts": job.attempts if job else 0,
            "error": job.error if job else None,
            "created_at": document.created_at,
            "updated_at": job.updated_at if job else document.updated_at,
        })
    return {"total": total, "items": items}


def _retry(db: Session, user, document: Document) -> str | None:
    """Queue a document again (as documents.reprocess_document does). Returns why it was skipped."""
    if document.status in IN_FLIGHT_STATUSES:
        return "already in progress"
    if not document.storage_path or not Path(document.storage_path).is_file():
        return "the stored file is no longer available"
    document.status = "queued"
    job = db.scalar(select(ProcessingJob).where(ProcessingJob.document_id == document.id).order_by(ProcessingJob.id.desc()).limit(1))
    if job:
        job.status = "queued"
        job.error = None
    else:
        db.add(ProcessingJob(document_id=document.id, status="queued"))
    db.add(AuditLog(user_id=user.id, action="document_reprocess_requested", details={"document_id": document.id, "source": "jobs_dashboard"}))
    return None


@router.post("/{document_id}/retry")
def retry_document(document_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    _require_admin(user)
    document = db.scalar(select(Document).where(Document.id == document_id, _document_scope(user)))
    if document is None:
        raise HTTPException(404, "Document not found")
    problem = _retry(db, user, document)
    if problem == "already in progress":
        return {"id": document.id, "status": document.status, "queued": False}
    if problem:
        raise HTTPException(409, f"Cannot retry: {problem}; upload it again")
    db.commit()
    enqueue_document(document.id)
    return {"id": document.id, "status": document.status, "queued": True}


@router.post("/retry-failed")
def retry_failed(db: Session = Depends(get_db), user=Depends(current_user)):
    """Queue every failed document again (up to 200 per call)."""
    _require_admin(user)
    failed = db.scalars(
        select(Document).where(_document_scope(user), Document.status == "failed").order_by(Document.id).limit(MAX_RETRY_ALL)
    ).all()
    queued: list[int] = []
    skipped: list[dict] = []
    for document in failed:
        problem = _retry(db, user, document)
        if problem:
            skipped.append({"document_id": document.id, "filename": document.filename, "reason": problem})
        else:
            queued.append(document.id)
    db.commit()
    for document_id in queued:
        enqueue_document(document_id)
    return {"queued": len(queued), "skipped": skipped}


@router.post("/reindex")
def sync_vectors(user=Depends(current_user)):
    """Back-fill missing vectors in the vector store (runs in the background)."""
    _require_admin(user)
    if not vector_store_enabled():
        return {"started": False, "detail": "The vector store is off (VECTOR_STORE=sql); nothing to re-index"}
    document_queue.sync_vector_index()
    return {"started": True}
