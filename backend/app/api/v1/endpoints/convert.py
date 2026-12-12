"""File conversion: any signed-in user, whatever their role, can convert a file,
download the result, and add it to the knowledge base."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import threading
import time
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.api.v1.endpoints.upload import create_document
from app.core.config import settings
from app.core.database import get_db
from app.document_processing.ingestion.file_registry import FILE_TYPES, validate_content
from app.models.audit_log import AuditLog
from app.services.authorization_service import require_workspace_access
from app.services.conversion import office, results
from app.services.conversion.engine import ConversionError, convert, route_info
from app.services.conversion.formats import EXTENSIONS, FORMATS, ROUTES, looks_valid, source_format
from app.services.document_storage import StoredUpload

router = APIRouter(prefix="/convert", tags=["Convert"])

# Conversions are CPU- and memory-heavy: a few at a time, the rest wait their turn.
_slots = threading.BoundedSemaphore(3)
CATEGORY_LABELS = {"document": "Documents", "spreadsheet": "Spreadsheets", "presentation": "Presentations", "image": "Images"}


def _result_body(result: results.StoredResult) -> dict:
    suffix = Path(result.filename).suffix.lower()
    return {
        "id": result.id,
        "filename": result.filename,
        "media_type": result.media_type,
        "target": result.target,
        "size_bytes": result.size_bytes,
        "source_filename": result.source_filename,
        "engine": result.engine,
        "note": result.note,
        "expires_at": result.expires_at,
        "can_add_to_documents": suffix in FILE_TYPES,
    }


@router.get("/formats")
def formats(user=Depends(current_user)):
    """Every supported conversion, and whether this server can do it exactly."""
    extensions: dict[str, list[str]] = {}
    for extension, key in EXTENSIONS.items():
        extensions.setdefault(key, []).append(extension)
    categories = []
    for category, label in CATEGORY_LABELS.items():
        sources = []
        for key, targets in ROUTES.items():
            fmt = FORMATS[key]
            if fmt.category != category:
                continue
            sources.append({
                "key": key,
                "label": fmt.label,
                "extensions": sorted(extensions[key], key=len),
                "targets": [
                    {
                        "key": target,
                        "label": FORMATS[target].label,
                        "available": info.available,
                        "exact": info.exact,
                        "engine": info.engine,
                    }
                    for target in targets
                    for info in [route_info(key, target)]
                ],
            })
        categories.append({"key": category, "label": label, "formats": sources})
    return {
        "office_engine": office.engine_name(),
        "max_size_mb": settings.max_conversion_size_mb,
        "retention_minutes": settings.conversion_result_ttl_minutes,
        "accept": ",".join(sorted(EXTENSIONS)),
        "categories": categories,
    }


@router.post("", status_code=201)
def convert_file(
    file: UploadFile = File(...),
    target: str = Form(..., max_length=10),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """Convert one file; the result is kept for a while for download or adding to documents."""
    filename = Path(file.filename or "").name.strip()
    source = source_format(filename)
    target = target.strip().lower().lstrip(".")
    target = {"jpeg": "jpg", "htm": "html", "tif": "tiff"}.get(target, target)
    if source is None:
        raise HTTPException(415, f"{Path(filename).suffix or 'This file type'} files can't be converted")
    if target not in ROUTES[source]:
        allowed = ", ".join(t.upper() for t in ROUTES[source])
        raise HTTPException(422, f"{source.upper()} files convert to {allowed}")
    max_bytes = settings.max_conversion_size_mb * 1024 * 1024
    data = file.file.read(max_bytes + 1)
    file.file.close()
    if len(data) > max_bytes:
        raise HTTPException(413, f"Files up to {settings.max_conversion_size_mb} MB can be converted")
    if not data:
        raise HTTPException(422, "The file is empty")
    if not looks_valid(data, source):
        raise HTTPException(415, f"The file is not a valid {FORMATS[source].label} file")

    if not _slots.acquire(timeout=300):
        raise HTTPException(503, "The converter is busy. Try again in a minute.")
    try:
        converted = convert(data, filename, source, target)
    except ConversionError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        _slots.release()

    result = results.save(
        user.id, converted.filename, converted.data, converted.media_type, converted.target,
        filename, converted.engine, converted.note,
    )
    db.add(AuditLog(user_id=user.id, action="file_converted", details={
        "source": source, "target": target, "engine": converted.engine, "seconds": converted.seconds,
        "size_bytes": len(data),
    }))
    db.commit()
    return {**_result_body(result), "seconds": converted.seconds}


def _owned(result_id: str, user) -> tuple[results.StoredResult, Path]:
    found = results.load(result_id, user.id)
    if found is None:
        raise HTTPException(404, "This converted file is no longer available. Convert the file again.")
    return found


@router.get("/results/{result_id}")
def result_details(result_id: str, user=Depends(current_user)):
    result, _ = _owned(result_id, user)
    return _result_body(result)


@router.get("/results/{result_id}/download")
def download(result_id: str, user=Depends(current_user)):
    result, path = _owned(result_id, user)
    ascii_name = result.filename.encode("ascii", "replace").decode().replace("?", "_").replace('"', "_")
    return FileResponse(
        path,
        media_type=result.media_type,
        headers={
            "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(result.filename)}",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/results/{result_id}/documents", status_code=201)
def add_to_documents(
    result_id: str,
    workspace_id: int | None = Query(default=None),
    allow_duplicate: bool = Query(default=False),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """Add a converted file to the knowledge base, exactly like an upload."""
    result, path = _owned(result_id, user)
    suffix = Path(result.filename).suffix.lower()
    if suffix not in FILE_TYPES:
        label = "ZIP archives" if suffix == ".zip" else f"{suffix.lstrip('.').upper()} files"
        raise HTTPException(415, f"{label} can't be added to the knowledge base. Download the file instead.")
    if workspace_id is not None:
        require_workspace_access(db, user, workspace_id)
    data = path.read_bytes()
    problem = validate_content(data, suffix)
    if problem:
        raise HTTPException(415, problem)
    upload = StoredUpload(result.filename, suffix, data, sha256(data).hexdigest(), result.media_type.split(";")[0])
    return create_document(db, user, upload, workspace_id, allow_duplicate, details={
        "converted_from": result.source_filename,
    })


@router.delete("/results/{result_id}", status_code=204)
def discard(result_id: str, user=Depends(current_user)):
    _owned(result_id, user)
    results.delete(result_id)
