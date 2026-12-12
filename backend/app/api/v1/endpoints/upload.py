from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.database import get_db
from app.models.audit_log import AuditLog
from app.models.document import Document
from app.models.document_version import DocumentVersion
from app.models.knowledge_base import knowledge_base_documents
from app.models.processing_job import ProcessingJob
from app.services.authorization_service import require_workspace_access
from app.services.document_storage import StoredUpload, read_upload, store
from app.services.knowledge_scope import authorized_documents_query
from app.workers.document_queue import IN_FLIGHT_STATUSES, enqueue_document

router = APIRouter(prefix="/documents", tags=["Documents"])

# Document columns a caller of create_document may set (where the file came from).
SOURCE_ATTRIBUTES = frozenset({"source_type", "source_url", "connector_id", "external_id", "category"})


class SameNameCheck(BaseModel):
    filenames: list[str] = Field(min_length=1, max_length=200)


def _duplicate_of(db: Session, user, checksum: str) -> Document | None:
    """An identical document the user can already see (none that they can't: no leaks)."""
    return db.scalar(
        authorized_documents_query(user, None, None)
        .where(Document.checksum == checksum)
        .order_by(Document.id)
        .limit(1)
    )


@router.post("/upload/check")
def check_same_name(payload: SameNameCheck, db: Session = Depends(get_db), user=Depends(current_user)):
    """Which of these file names already belong to a document the user can update.

    The upload page offers "Save as new version of <name>" for those instead
    of creating a second document with the same name.
    """
    wanted = {Path(name).name.strip().lower(): Path(name).name.strip() for name in payload.filenames if name and name.strip()}
    if not wanted:
        return {"matches": {}}
    query = (
        authorized_documents_query(user, None, None)
        .where(func.lower(Document.filename).in_(list(wanted)))
        .order_by(Document.updated_at.desc(), Document.id.desc())
    )
    if user.role not in {"ADMIN", "MANAGER"}:
        query = query.where(Document.owner_id == user.id)
    matches: dict[str, dict] = {}
    for doc in db.scalars(query).all():
        original = wanted.get(doc.filename.lower())
        if original is None or original in matches:
            continue
        matches[original] = {
            "id": doc.id,
            "filename": doc.filename,
            "status": doc.status,
            "updated_at": doc.updated_at,
            "busy": doc.status in IN_FLIGHT_STATUSES,
        }
    return {"matches": matches}


# Declared as a sync endpoint on purpose: the DB session and file write are
# blocking, so FastAPI must run this in its threadpool rather than on the
# event loop. Heavy processing is handed to the background queue.
@router.post("/upload", status_code=201)
def upload(
    file: UploadFile = File(...),
    workspace_id: int | None = Query(default=None),
    allow_duplicate: bool = Query(default=False, description="Store the file even if an identical one exists"),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    if workspace_id is not None:
        require_workspace_access(db, user, workspace_id)
    return create_document(db, user, read_upload(file), workspace_id, allow_duplicate)


def create_document(
    db: Session,
    user,
    upload_data: StoredUpload,
    workspace_id: int | None,
    allow_duplicate: bool,
    details: dict | None = None,
    attributes: dict | None = None,
    knowledge_base_id: int | None = None,
):
    """Store a validated file as a new document and queue it for processing.

    Shared by uploads, adding a converted file, URL import and connectors. The
    caller checks workspace and knowledge-base access. `attributes` sets where
    the document came from (see SOURCE_ATTRIBUTES).
    Returns the response body, or a 409 JSONResponse for a duplicate.
    """
    unknown = set(attributes or {}) - SOURCE_ATTRIBUTES
    if unknown:
        raise ValueError(f"Unsupported document attributes: {sorted(unknown)}")
    if not allow_duplicate:
        duplicate = _duplicate_of(db, user, upload_data.checksum)
        if duplicate is not None:
            return JSONResponse(status_code=409, content={
                "detail": f"{upload_data.filename} is identical to {duplicate.filename}, which is already uploaded.",
                "code": "duplicate",
                "existing_document_id": duplicate.id,
                "existing_filename": duplicate.filename,
            })
    target = store(upload_data)
    doc = Document(
        organization_id=user.organization_id,
        workspace_id=workspace_id,
        owner_id=user.id,
        filename=upload_data.filename or target.name,
        storage_path=str(target),
        content_type=upload_data.content_type,
        size_bytes=len(upload_data.data),
        checksum=upload_data.checksum,
        status="queued",
        **(attributes or {}),
    )
    db.add(doc)
    db.flush()
    if knowledge_base_id is not None:
        add_to_knowledge_base(db, knowledge_base_id, doc.id)
    db.add(DocumentVersion(
        document_id=doc.id,
        uploader_id=user.id,
        version_number=1,
        storage_path=str(target),
        checksum=upload_data.checksum,
        change_summary="Initial upload",
    ))
    db.add(ProcessingJob(document_id=doc.id, status="queued"))
    db.add(AuditLog(user_id=user.id, action="document_uploaded", details={"document_id": doc.id, **(details or {})}))
    # Read the values before committing: the commit expires the object, and
    # reading it back afterwards would cost another database round trip.
    response = {
        "id": doc.id,
        "filename": doc.filename,
        "status": doc.status,
        "checksum": upload_data.checksum,
        "version_number": 1,
    }
    db.commit()
    # Extraction + embedding can take minutes for large files or on first
    # model load, so it runs in the background queue. The client polls
    # GET /documents/{id}/status to follow progress.
    enqueue_document(response["id"])
    return response


def add_to_knowledge_base(db: Session, knowledge_base_id: int, document_id: int) -> None:
    """Link a document to a knowledge base (no-op when already linked). The caller commits."""
    linked = db.execute(select(knowledge_base_documents.c.document_id).where(
        knowledge_base_documents.c.knowledge_base_id == knowledge_base_id,
        knowledge_base_documents.c.document_id == document_id,
    )).first()
    if linked is None:
        db.execute(knowledge_base_documents.insert().values(knowledge_base_id=knowledge_base_id, document_id=document_id))


def add_version(db: Session, user, doc: Document, upload_data: StoredUpload, change_summary: str = "", rename: bool = False) -> dict:
    """Store new content for an existing document as its next version, and queue it.

    The caller checks permission, that the document is not being processed and
    that the content changed. With `rename` the document takes the new file's
    name (connectors: the remote item was renamed).
    """
    current = db.scalar(select(func.max(DocumentVersion.version_number)).where(DocumentVersion.document_id == doc.id)) or 0
    target = store(upload_data)
    version = DocumentVersion(
        document_id=doc.id,
        uploader_id=user.id,
        version_number=current + 1,
        storage_path=str(target),
        checksum=upload_data.checksum,
        change_summary=change_summary.strip(),
    )
    db.add(version)
    doc.storage_path = str(target)
    doc.checksum = upload_data.checksum
    doc.size_bytes = len(upload_data.data)
    doc.content_type = upload_data.content_type
    if rename and upload_data.filename:
        doc.filename = upload_data.filename
    doc.status = "queued"
    job = db.scalar(select(ProcessingJob).where(ProcessingJob.document_id == doc.id).order_by(ProcessingJob.id.desc()).limit(1))
    if job:
        job.status, job.error = "queued", None
    else:
        db.add(ProcessingJob(document_id=doc.id, status="queued"))
    db.add(AuditLog(user_id=user.id, action="document_version_uploaded", details={
        "document_id": doc.id, "version_number": version.version_number,
    }))
    db.flush()
    response = {
        "id": doc.id,
        "filename": doc.filename,
        "status": doc.status,
        "version_id": version.id,
        "version_number": version.version_number,
        "checksum": upload_data.checksum,
    }
    db.commit()
    enqueue_document(response["id"])
    return response


@router.post("/{doc_id}/versions", status_code=201)
def upload_version(
    doc_id: int,
    file: UploadFile = File(...),
    change_summary: str = Form(default="", max_length=2000),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """Replace a document's content with a new version; earlier versions stay downloadable."""
    from app.api.v1.endpoints.documents import readable_document, require_editor

    doc = readable_document(db, user, doc_id)
    require_editor(user, doc)
    if doc.status in IN_FLIGHT_STATUSES:
        raise HTTPException(409, "This document is still being processed; wait until it finishes")
    upload_data = read_upload(file)
    if upload_data.suffix != Path(doc.filename).suffix.lower():
        raise HTTPException(422, "A new version must have the same file type as the document")
    if upload_data.checksum == doc.checksum:
        raise HTTPException(409, "This file is identical to the current version")
    return add_version(db, user, doc, upload_data, change_summary)
