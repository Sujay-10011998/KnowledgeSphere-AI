import base64
from datetime import datetime, timezone
import hashlib
import hmac
import logging
from pathlib import Path
import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session

from app.ai.vector_store.index_manager import get_index_manager, vector_store_enabled
from app.api.deps import current_user
from app.core.database import get_db
from app.core.config import settings
from app.document_processing.extractors.media_extractor import media_kind
from app.document_processing.ingestion.file_registry import FILE_TYPES, IMAGE_EXTENSIONS, MEDIA_EXTENSIONS
from app.models.audit_log import AuditLog
from app.models.connector import Connector
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.document_version import DocumentVersion
from app.models.processing_job import ProcessingJob
from app.models.user import User
from app.models.workspace import WorkspaceMember
from app.services.authorization_service import require_workspace_access
from app.workers.document_queue import IN_FLIGHT_STATUSES, enqueue_document

router = APIRouter(prefix="/documents", tags=["Documents"])
logger = logging.getLogger(__name__)
SORTS = {
    "created_at": Document.created_at,
    "updated_at": Document.updated_at,
    "filename": func.lower(Document.filename),
    "size": Document.size_bytes,
}


class DocumentUpdate(BaseModel):
    filename: Optional[str] = Field(default=None, min_length=1, max_length=500)
    category: Optional[str] = Field(default=None, max_length=100)
    workspace_id: Optional[int] = None
    tags: Optional[list[str]] = Field(default=None, max_length=20)


class VersionCompareRequest(BaseModel):
    focus: Optional[str] = Field(default=None, max_length=500)


class HighlightRequest(BaseModel):
    text: str = Field(min_length=1, max_length=20000)


def _authorized_document_query(user):
    query = select(Document).where(Document.is_deleted.is_(False))
    if user.organization_id is not None:
        query = query.where(Document.organization_id == user.organization_id)
    else:
        query = query.where(Document.owner_id == user.id)
    return query


def readable_document(db: Session, user, doc_id: int) -> Document:
    doc = db.scalar(_authorized_document_query(user).where(Document.id == doc_id))
    if not doc:
        raise HTTPException(404, "Document not found")
    if doc.workspace_id is not None:
        require_workspace_access(db, user, doc.workspace_id)
    return doc


def require_editor(user, doc: Document) -> None:
    if doc.owner_id != user.id and user.role not in {"ADMIN", "MANAGER"}:
        raise HTTPException(403, "Only the uploader or an organization manager can change this document")


def viewer_kind(doc: Document) -> str:
    suffix = Path(doc.filename).suffix.lower()
    if suffix == ".pdf":
        return "pdf"
    if suffix in IMAGE_EXTENSIONS:
        return "image"
    return "text"


def _latest_job(db: Session, doc_id: int) -> ProcessingJob | None:
    return db.scalar(select(ProcessingJob).where(ProcessingJob.document_id == doc_id).order_by(ProcessingJob.id.desc()).limit(1))


def _pdf_page_count(path: Path) -> int | None:
    try:
        import pymupdf

        with pymupdf.open(path) as document:
            return document.page_count
    except Exception:
        return None


@router.get("/")
def list_documents(
    response: Response,
    workspace_id: int | None = Query(default=None),
    category: str | None = Query(default=None),
    status: str | None = Query(default=None),
    search: str | None = Query(default=None, max_length=200, description="Filename contains"),
    tag: str | None = Query(default=None, max_length=40, description="Has this tag"),
    source_type: str | None = Query(default=None, pattern=r"^(upload|url|connector|recording)$"),
    sort: str = Query(default="created_at", pattern=r"^(created_at|updated_at|filename|size)$"),
    order: str = Query(default="desc", pattern=r"^(asc|desc)$"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    query = _authorized_document_query(user)
    if workspace_id is not None:
        require_workspace_access(db, user, workspace_id)
        query = query.where(Document.workspace_id == workspace_id)
    elif user.organization_id is not None and user.role != "ADMIN":
        query = query.where(
            (Document.workspace_id.is_(None))
            | Document.id.in_(
                select(Document.id)
                .join(WorkspaceMember, WorkspaceMember.workspace_id == Document.workspace_id)
                .where(WorkspaceMember.user_id == user.id)
            )
        )
    if category:
        query = query.where(Document.category == category)
    if status:
        query = query.where(Document.status == status)
    if search and search.strip():
        query = query.where(Document.filename.ilike(f"%{search.strip()}%"))
    if tag and tag.strip():
        # Tags are a JSON list; match the quoted value in its text form (portable across databases).
        needle = tag.strip().lower().replace("\\", "").replace('"', "")
        query = query.where(cast(Document.tags, String).ilike(f'%"{needle}"%'))
    if source_type:
        query = query.where(Document.source_type == source_type)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    response.headers["X-Total-Count"] = str(total)
    column = SORTS[sort]
    ordering = (column.asc(), Document.id.asc()) if order == "asc" else (column.desc(), Document.id.desc())
    documents = db.scalars(query.order_by(*ordering).offset(offset).limit(limit)).all()
    return [
        {
            "id": item.id,
            "filename": item.filename,
            "content_type": item.content_type,
            "category": item.category,
            "workspace_id": item.workspace_id,
            "status": item.status,
            "size_bytes": item.size_bytes,
            "tags": item.tags or [],
            "source_type": item.source_type or "upload",
            "near_duplicate_of_id": item.near_duplicate_of_id,
            "created_at": item.created_at,
            "updated_at": item.updated_at,
        }
        for item in documents
    ]


@router.get("/{doc_id}")
def get_document(
    doc_id: int,
    include_text: bool = Query(default=True),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    doc = readable_document(db, user, doc_id)
    job = _latest_job(db, doc.id)
    owner = db.get(User, doc.owner_id)
    versions = db.scalar(select(func.count(DocumentVersion.id)).where(DocumentVersion.document_id == doc.id)) or 0
    chunk_stats = db.execute(
        select(func.count(DocumentChunk.id), func.max(DocumentChunk.page_number))
        .where(DocumentChunk.document_id == doc.id)
    ).one()
    kind = viewer_kind(doc)
    path = Path(doc.storage_path)
    page_count = _pdf_page_count(path) if kind == "pdf" and path.is_file() else (chunk_stats[1] or (1 if kind == "image" else None))
    suffix = Path(doc.filename).suffix.lower()
    connector = db.get(Connector, doc.connector_id) if doc.connector_id else None
    near_duplicate = None
    if doc.near_duplicate_of_id:
        original = db.scalar(_authorized_document_query(user).where(Document.id == doc.near_duplicate_of_id))
        if original is not None:
            near_duplicate = {"id": original.id, "filename": original.filename}
    return {
        "id": doc.id,
        "filename": doc.filename,
        "content_type": doc.content_type,
        "file_type": FILE_TYPES[suffix].label if suffix in FILE_TYPES else suffix.lstrip(".").upper(),
        "category": doc.category,
        "workspace_id": doc.workspace_id,
        "status": doc.status,
        "error": job.error if job else None,
        "size_bytes": doc.size_bytes,
        "checksum": doc.checksum,
        "owner": {"id": owner.id, "name": owner.full_name or owner.email} if owner else None,
        "can_edit": doc.owner_id == user.id or user.role in {"ADMIN", "MANAGER"},
        "version_count": versions,
        "chunk_count": chunk_stats[0] or 0,
        "page_count": page_count,
        "viewer": kind,
        "file_available": path.is_file(),
        "extracted_text": doc.extracted_text if include_text else None,
        "text_length": len(doc.extracted_text or ""),
        "media": media_kind(doc.filename),
        "tags": doc.tags or [],
        "ai_summary": doc.ai_summary,
        "entities": doc.entities or {},
        "source_type": doc.source_type or "upload",
        "source_url": doc.source_url,
        "connector": {"id": connector.id, "name": connector.name, "kind": connector.kind} if connector else None,
        "near_duplicate_of": near_duplicate,
        "created_at": doc.created_at,
        "updated_at": doc.updated_at,
    }


@router.get("/{doc_id}/status")
def get_document_status(doc_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    """Small payload for polling background processing after an upload."""
    doc = readable_document(db, user, doc_id)
    job = _latest_job(db, doc.id)
    return {
        "id": doc.id,
        "status": doc.status,
        "job_status": job.status if job else None,
        "error": job.error if job else None,
        "semantic_indexed": doc.status == "completed",
    }


@router.get("/{doc_id}/chunks")
def document_chunks(
    doc_id: int,
    page: int | None = Query(default=None, ge=1),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """The indexed passages of a document, in order (the text viewer)."""
    doc = readable_document(db, user, doc_id)
    query = select(DocumentChunk.id, DocumentChunk.chunk_index, DocumentChunk.page_number, DocumentChunk.chunk_text).where(
        DocumentChunk.document_id == doc.id
    )
    if page is not None:
        query = query.where(DocumentChunk.page_number == page)
    rows = db.execute(query.order_by(DocumentChunk.chunk_index).offset(offset).limit(limit)).all()
    return [
        {"id": row.id, "chunk_index": row.chunk_index, "page_number": row.page_number, "text": row.chunk_text}
        for row in rows
    ]


@router.get("/{doc_id}/pages/{page_number}/image")
def page_image(
    doc_id: int,
    page_number: int,
    dpi: int = Query(default=110, ge=50, le=200),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """A PDF page rendered as PNG, or the image itself for image documents."""
    doc = readable_document(db, user, doc_id)
    path = Path(doc.storage_path)
    if not path.is_file():
        raise HTTPException(404, "Stored document is unavailable")
    kind = viewer_kind(doc)
    headers = {"Cache-Control": "private, max-age=3600"}
    if kind == "image":
        if page_number != 1:
            raise HTTPException(404, "Page not found")
        return FileResponse(path, media_type=doc.content_type, headers=headers)
    if kind != "pdf":
        raise HTTPException(415, "Page images are available for PDF and image documents")
    import pymupdf

    with pymupdf.open(path) as document:
        if not 1 <= page_number <= document.page_count:
            raise HTTPException(404, "Page not found")
        png = document[page_number - 1].get_pixmap(dpi=dpi).tobytes("png")
    return Response(png, media_type="image/png", headers=headers)


def _passage_lines(text: str) -> list[str]:
    """Lines of a passage worth searching for on the page (long enough to be unambiguous)."""
    lines = []
    for line in re.split(r"[\r\n]+", text):
        line = re.sub(r"\s+", " ", line).strip()
        if len(line) >= 12 or len(line.split()) >= 3:
            lines.append(line[:200])
    return lines[:80]


@router.post("/{doc_id}/pages/{page_number}/highlights")
def page_highlights(
    doc_id: int,
    page_number: int,
    payload: HighlightRequest,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """Where a passage appears on a PDF page, as rectangles relative to the page size (0..1)."""
    doc = readable_document(db, user, doc_id)
    path = Path(doc.storage_path)
    if viewer_kind(doc) != "pdf" or not path.is_file():
        return {"rects": [], "matched_lines": 0, "total_lines": 0}
    import pymupdf

    lines = _passage_lines(payload.text)
    rects: list[dict] = []
    matched = 0
    with pymupdf.open(path) as document:
        if not 1 <= page_number <= document.page_count:
            raise HTTPException(404, "Page not found")
        page = document[page_number - 1]
        width, height = page.rect.width, page.rect.height
        for line in lines:
            hits = page.search_for(line, quads=False)
            if not hits and len(line) > 60:
                # Long lines may wrap differently in the PDF; try their halves.
                middle = len(line) // 2
                hits = page.search_for(line[:middle].strip()) + page.search_for(line[middle:].strip())
            if hits:
                matched += 1
            for rect in hits[:4]:
                rects.append({
                    "x": round(rect.x0 / width, 5),
                    "y": round(rect.y0 / height, 5),
                    "w": round(rect.width / width, 5),
                    "h": round(rect.height / height, 5),
                })
    return {"rects": rects, "matched_lines": matched, "total_lines": len(lines)}


@router.post("/{doc_id}/reprocess", status_code=202)
def reprocess_document(doc_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    """Re-run extraction and indexing for a stored document (e.g. after a failure)."""
    doc = readable_document(db, user, doc_id)
    if doc.owner_id != user.id and user.role not in {"ADMIN", "MANAGER"}:
        raise HTTPException(403, "Insufficient permission to reprocess this document")
    if doc.status in IN_FLIGHT_STATUSES:
        return {"id": doc.id, "status": doc.status}
    if not Path(doc.storage_path).is_file():
        raise HTTPException(409, "The stored file is no longer available; upload it again")
    doc.status = "queued"
    job = _latest_job(db, doc.id)
    if job:
        job.status = "queued"
        job.error = None
    else:
        db.add(ProcessingJob(document_id=doc.id, status="queued"))
    db.add(AuditLog(user_id=user.id, action="document_reprocess_requested", details={"document_id": doc.id}))
    db.commit()
    enqueue_document(doc.id)
    return {"id": doc.id, "status": doc.status}


@router.get("/{doc_id}/download")
def download_document(
    doc_id: int,
    inline: bool = Query(default=False, description="Display in the browser instead of downloading"),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    doc = readable_document(db, user, doc_id)
    path = Path(doc.storage_path)
    if not path.is_file():
        raise HTTPException(404, "Stored document is unavailable")
    if not inline:
        db.add(AuditLog(user_id=user.id, action="document_download", details={"document_id": doc.id}))
        db.commit()
    return FileResponse(
        path,
        filename=doc.filename,
        media_type=doc.content_type,
        content_disposition_type="inline" if inline else "attachment",
    )


@router.delete("/{doc_id}", status_code=204)
def delete_document(doc_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    doc = readable_document(db, user, doc_id)
    if doc.owner_id != user.id and user.role not in {"ADMIN", "MANAGER"}:
        raise HTTPException(403, "Insufficient permission to delete this document")
    paths = {doc.storage_path} | set(db.scalars(
        select(DocumentVersion.storage_path).where(DocumentVersion.document_id == doc.id)
    ).all())
    for stored in paths:
        Path(stored).unlink(missing_ok=True)
    doc.is_deleted = True
    doc.status = "deleted"
    db.add(AuditLog(user_id=user.id, action="document_deleted", details={"document_id": doc.id}))
    db.commit()
    # Retrieval only searches documents authorized in SQL, so a deleted
    # document can no longer surface; this also frees its vectors.
    if vector_store_enabled():
        try:
            get_index_manager().delete_document(doc_id)
        except Exception:
            logger.warning("Could not delete vectors of document %s", doc_id, exc_info=True)


@router.patch("/{doc_id}")
def update_document(
    doc_id: int,
    payload: DocumentUpdate,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    doc = db.scalar(_authorized_document_query(user).where(Document.id == doc_id))
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    if doc.owner_id != user.id and user.role not in {"ADMIN", "MANAGER"}:
        raise HTTPException(status_code=403, detail="Insufficient permission to update this document")
    updates = payload.model_dump(exclude_unset=True)
    if "filename" in updates:
        if updates["filename"] is None:
            raise HTTPException(status_code=422, detail="Filename cannot be null")
        new_name = Path(updates["filename"]).name.strip()
        if not new_name:
            raise HTTPException(status_code=422, detail="Filename cannot be empty")
        if Path(new_name).suffix.lower() != Path(doc.filename).suffix.lower():
            raise HTTPException(status_code=422, detail="Renamed filename must keep its file extension")
        doc.filename = new_name
    if "category" in updates:
        doc.category = (updates["category"] or "").strip() or "uncategorized"
    if "tags" in updates:
        cleaned = [re.sub(r"\s+", " ", str(tag)).strip().lower().lstrip("#")[:40] for tag in updates["tags"] or []]
        doc.tags = list(dict.fromkeys(tag for tag in cleaned if tag))[:20] if updates["tags"] is not None else []
    if "workspace_id" in updates:
        if updates["workspace_id"] is not None:
            require_workspace_access(db, user, updates["workspace_id"])
        doc.workspace_id = updates["workspace_id"]
        db.query(DocumentChunk).filter(
            DocumentChunk.document_id == doc.id
        ).update(
            {DocumentChunk.workspace_id: updates["workspace_id"]},
            synchronize_session=False,
        )
    db.add(AuditLog(user_id=user.id, action="document_updated", details={"document_id": doc.id, "fields": list(updates)}))
    db.commit()
    db.refresh(doc)
    return {
        "id": doc.id,
        "filename": doc.filename,
        "category": doc.category,
        "workspace_id": doc.workspace_id,
        "status": doc.status,
        "tags": doc.tags or [],
    }


@router.get("/{doc_id}/versions")
def document_versions(
    doc_id: int,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    document = readable_document(db, user, doc_id)
    rows = db.execute(
        select(DocumentVersion, User.full_name, User.email)
        .outerjoin(User, User.id == DocumentVersion.uploader_id)
        .where(DocumentVersion.document_id == doc_id)
        .order_by(DocumentVersion.version_number.desc())
    ).all()
    return [
        {
            "id": item.id,
            "version_number": item.version_number,
            "checksum": item.checksum,
            "processing_status": item.processing_status,
            "change_summary": item.change_summary,
            "uploaded_by": name or email,
            "is_current": item.checksum == document.checksum and item.storage_path == document.storage_path,
            "file_available": Path(item.storage_path).is_file(),
            "created_at": item.created_at,
        }
        for item, name, email in rows
    ]


@router.get("/{doc_id}/versions/{version_id}/download")
def download_version(
    doc_id: int,
    version_id: int,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    document = readable_document(db, user, doc_id)
    version = db.scalar(select(DocumentVersion).where(
        DocumentVersion.id == version_id, DocumentVersion.document_id == document.id,
    ))
    if version is None or not Path(version.storage_path).is_file():
        raise HTTPException(404, "Version file is unavailable")
    stem, suffix = Path(document.filename).stem, Path(document.filename).suffix
    db.add(AuditLog(user_id=user.id, action="document_download", details={
        "document_id": document.id, "version_number": version.version_number,
    }))
    db.commit()
    return FileResponse(version.storage_path, filename=f"{stem} (v{version.version_number}){suffix}", media_type=document.content_type)


# ------------------------------------------------------------ media playback
# <audio>/<video> elements can't send the bearer token, so the page asks for a
# short-lived signed URL and the player streams from it (HTTP Range requests
# are served by FileResponse, so seeking works without downloading everything).

MEDIA_URL_SECONDS = 6 * 3600


def _media_key() -> bytes:
    return hashlib.sha256(f"knowledgesphere-media:{settings.jwt_secret_key}".encode()).digest()


def _sign_media(doc_id: int, user_id: int, expires: int) -> str:
    payload = f"{doc_id}:{user_id}:{expires}"
    signature = hmac.new(_media_key(), payload.encode(), hashlib.sha256).digest()
    encode = lambda raw: base64.urlsafe_b64encode(raw).decode().rstrip("=")  # noqa: E731
    return f"{encode(payload.encode())}.{encode(signature)}"


def _verify_media(token: str, doc_id: int) -> int:
    """The user id the token was issued to, if it is genuine, unexpired and for this document."""
    try:
        payload_part, signature_part = token.split(".", 1)
        pad = lambda text: text + "=" * (-len(text) % 4)  # noqa: E731
        payload = base64.urlsafe_b64decode(pad(payload_part)).decode()
        signature = base64.urlsafe_b64decode(pad(signature_part))
        expected = hmac.new(_media_key(), payload.encode(), hashlib.sha256).digest()
        token_doc, user_id, expires = (int(value) for value in payload.split(":"))
    except (ValueError, TypeError, UnicodeDecodeError):
        raise HTTPException(401, "Invalid media link") from None
    if not hmac.compare_digest(signature, expected) or token_doc != doc_id:
        raise HTTPException(401, "Invalid media link")
    if expires < int(datetime.now(timezone.utc).timestamp()):
        raise HTTPException(401, "This media link has expired; reload the page")
    return user_id


@router.get("/{doc_id}/media-url")
def media_url(doc_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    """A signed URL for the audio/video player (valid for a few hours)."""
    doc = readable_document(db, user, doc_id)
    kind = media_kind(doc.filename)
    if kind is None:
        raise HTTPException(415, "This document is not an audio or video file")
    if not Path(doc.storage_path).is_file():
        raise HTTPException(404, "Stored document is unavailable")
    expires = int(datetime.now(timezone.utc).timestamp()) + MEDIA_URL_SECONDS
    token = _sign_media(doc.id, user.id, expires)
    return {
        "url": f"/api/v1/documents/{doc.id}/stream?token={token}",
        "kind": kind,
        "content_type": doc.content_type,
        "expires_at": expires,
    }


@router.get("/{doc_id}/stream")
def stream_media(doc_id: int, token: str = Query(min_length=10, max_length=500), db: Session = Depends(get_db)):
    user_id = _verify_media(token, doc_id)
    user = db.scalar(select(User).where(User.id == user_id, User.is_active.is_(True)))
    if user is None:
        raise HTTPException(401, "Invalid media link")
    doc = readable_document(db, user, doc_id)  # access is checked again: it may have been revoked
    path = Path(doc.storage_path)
    if Path(doc.filename).suffix.lower() not in MEDIA_EXTENSIONS or not path.is_file():
        raise HTTPException(404, "Media is unavailable")
    return FileResponse(
        path,
        media_type=doc.content_type,
        filename=doc.filename,
        content_disposition_type="inline",
        headers={"Cache-Control": "private, max-age=3600", "Accept-Ranges": "bytes"},
    )


# ----------------------------------------------------- comparing versions

@router.post("/{doc_id}/versions/{version_id}/compare")
def compare_version(
    doc_id: int,
    version_id: int,
    payload: VersionCompareRequest | None = None,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """Compare an earlier version with the current one, as a saved comparison.

    Uses the Compare feature (exact diff + AI explanation of the changes); the
    earlier version's text is read from its stored file. Returns the saved
    comparison (open it at /compare?saved=<id>).
    """
    from types import SimpleNamespace

    from app.api.v1.endpoints import comparisons
    from app.document_processing.chunking.chunking_service import ChunkingService
    from app.document_processing.ingestion.ingestion_service import IngestionService
    from app.document_processing.normalization.text_normalizer import normalize_text
    from app.services.comparison.analysis import ComparedText

    doc = readable_document(db, user, doc_id)
    version = db.scalar(select(DocumentVersion).where(DocumentVersion.id == version_id, DocumentVersion.document_id == doc.id))
    if version is None:
        raise HTTPException(404, "Version not found")
    if version.checksum == doc.checksum and version.storage_path == doc.storage_path:
        raise HTTPException(422, "That is the current version; choose an earlier one to compare with it")
    if media_kind(doc.filename) is not None:
        raise HTTPException(422, "Comparing versions of audio or video files isn't supported")
    if not Path(version.storage_path).is_file():
        raise HTTPException(404, "The file of that version is no longer stored")
    scope = comparisons.authorized_scope(db, user, [doc.id])
    current = scope.documents[0]
    if not (current.extracted_text or "").strip():
        raise HTTPException(409, "The current version has no extracted text to compare")
    try:
        old_text = normalize_text(IngestionService().extract(version.storage_path) or "")
    except Exception as exc:
        logger.info("Could not read version %s of document %s", version.id, doc.id, exc_info=True)
        raise HTTPException(422, f"Could not read version {version.version_number}: {exc}") from exc
    if not old_text.strip():
        raise HTTPException(422, f"No text could be read from version {version.version_number}")
    latest = db.scalar(select(func.max(DocumentVersion.version_number)).where(DocumentVersion.document_id == doc.id)) or 1
    stem, suffix = Path(doc.filename).stem, Path(doc.filename).suffix
    old_label = f"{stem} (v{version.version_number}){suffix}"
    new_label = f"{stem} (v{latest}){suffix}"
    chunks = [
        SimpleNamespace(
            id=f"version:{version.id}:{chunk.index}", document_id=comparisons.UPLOAD_ID, chunk_index=chunk.index,
            chunk_text=chunk.text, page_number=chunk.page_number, embedding_json=None, embedding_model=None,
        )
        for chunk in ChunkingService().chunk(old_text)[: comparisons.MAX_UPLOAD_CHUNKS]
    ]
    texts = [
        ComparedText(f"version:{version.id}", None, old_label, old_text, version.checksum),
        ComparedText(f"document:{current.id}", current.id, new_label, current.extracted_text or "", current.checksum),
    ]
    filenames = {**scope.filenames, current.id: new_label, comparisons.UPLOAD_ID: old_label}
    focus = comparisons._clean_focus(payload.focus if payload else None)
    try:
        plan = comparisons._build_plan(texts, list(scope.chunks) + chunks, filenames, {(0, 1): None}, "versions", focus)
        plan.upload_filename = old_label
        return comparisons._run(db, user, plan)
    except comparisons._Rejected as rejected:
        return rejected.response
