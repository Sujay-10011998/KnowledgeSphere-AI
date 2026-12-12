"""External sources (Google Drive, SharePoint/OneDrive, Confluence, Notion, Slack, websites) and URL import.

Connectors are managed by administrators of the organization (or, for a user
without an organization, by that user for their own library). Credentials are
encrypted at rest and never returned: responses only say which ones are set.
Importing one URL is open to every user, like an upload.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.api.v1.endpoints.upload import create_document
from app.core.database import get_db
from app.models.audit_log import AuditLog
from app.models.connector import Connector
from app.models.document import Document
from app.services import secrets, url_import
from app.services.authorization_service import require_workspace_access
from app.services.connectors import PROVIDERS, ConnectorError, provider_class
from app.services.connectors import sync as connector_sync
from app.services.document_storage import validated
from app.services.url_import import UrlImportError

router = APIRouter(prefix="/connectors", tags=["Connectors"])

MIN_INTERVAL_MINUTES = 15


class ConnectorCreate(BaseModel):
    kind: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=200)
    config: dict[str, Any] = Field(default_factory=dict)
    credentials: dict[str, str] = Field(default_factory=dict)
    sync_interval_minutes: int = Field(default=360, ge=0, le=60 * 24 * 30)
    workspace_id: int | None = None
    knowledge_base_id: int | None = None
    is_active: bool = True


class ConnectorUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    config: dict[str, Any] | None = None
    # Only the keys sent are replaced; an empty value keeps the stored one.
    credentials: dict[str, str] | None = None
    sync_interval_minutes: int | None = Field(default=None, ge=0, le=60 * 24 * 30)
    workspace_id: int | None = None
    knowledge_base_id: int | None = None
    is_active: bool | None = None


class ConnectorTest(BaseModel):
    kind: str
    config: dict[str, Any] = Field(default_factory=dict)
    credentials: dict[str, str] = Field(default_factory=dict)


class UrlImport(BaseModel):
    url: str = Field(min_length=4, max_length=2000)
    workspace_id: int | None = None
    knowledge_base_id: int | None = None
    allow_duplicate: bool = False


# ------------------------------------------------------------------ helpers

def _require_connector_admin(user) -> None:
    if user.organization_id is not None and user.role != "ADMIN":
        raise HTTPException(status_code=403, detail="Administrator role required to manage connectors")


def _scoped(user):
    query = select(Connector)
    if user.organization_id is not None:
        return query.where(Connector.organization_id == user.organization_id)
    return query.where(Connector.owner_id == user.id, Connector.organization_id.is_(None))


def _load(db: Session, user, connector_id: int) -> Connector:
    _require_connector_admin(user)
    connector = db.scalar(_scoped(user).where(Connector.id == connector_id))
    if connector is None:
        raise HTTPException(status_code=404, detail="Connector not found")
    return connector


def _check_knowledge_base(db: Session, user, knowledge_base_id: int | None, workspace_id: int | None) -> None:
    if knowledge_base_id is None:
        return
    from app.api.v1.endpoints.knowledge_bases import _get_kb, _require_manager

    _require_manager(user)
    knowledge_base = _get_kb(db, user, knowledge_base_id)
    if knowledge_base.workspace_id is not None and knowledge_base.workspace_id != workspace_id:
        raise HTTPException(status_code=422, detail="That knowledge base belongs to another workspace; choose the same workspace for the documents")


def _clean(kind: str, config: dict, credentials: dict) -> tuple[dict, dict]:
    try:
        cls = provider_class(kind)
        cleaned = cls.clean_config(config)
        credentials = {key: str(value).strip() for key, value in (credentials or {}).items()
                       if key in {item.key for item in cls.credential_fields} and str(value or "").strip()}
        cls.check_credentials(credentials)
    except ConnectorError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return cleaned, credentials


def _iso(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).isoformat()


def _next_sync(connector: Connector) -> str | None:
    if not connector.is_active or not connector.sync_interval_minutes:
        return None
    if connector.last_synced_at is None:
        return _iso(datetime.now(timezone.utc))
    from datetime import timedelta

    last = connector.last_synced_at if connector.last_synced_at.tzinfo else connector.last_synced_at.replace(tzinfo=timezone.utc)
    return (last + timedelta(minutes=connector.sync_interval_minutes)).isoformat()


def _serialize(connector: Connector, document_count: int | None = None) -> dict:
    cls = PROVIDERS.get(connector.kind)
    try:
        stored = secrets.decrypt_json(connector.credentials_encrypted)
        credentials_readable = True
    except secrets.SecretDecryptionError:
        stored, credentials_readable = {}, False
    stats = dict(connector.stats or {})
    stats.pop("history", None)
    return {
        "id": connector.id,
        "kind": connector.kind,
        "kind_label": cls.label if cls else connector.kind,
        "name": connector.name,
        "config": connector.config or {},
        "credentials_set": {key: secrets.mask(value) for key, value in stored.items() if value},
        "credentials_readable": credentials_readable,
        "is_active": connector.is_active,
        "sync_interval_minutes": connector.sync_interval_minutes,
        "status": "syncing" if connector_sync.is_running(connector.id) else connector.status,
        "last_synced_at": _iso(connector.last_synced_at),
        "next_sync_at": _next_sync(connector),
        "last_error": connector.last_error,
        "stats": stats,
        "document_count": document_count if document_count is not None else stats.get("documents", 0),
        "workspace_id": connector.workspace_id,
        "knowledge_base_id": connector.knowledge_base_id,
        "owner_id": connector.owner_id,
        "created_at": _iso(connector.created_at),
    }


def _counts(db: Session, ids: list[int]) -> dict[int, int]:
    if not ids:
        return {}
    rows = db.execute(
        select(Document.connector_id, func.count(Document.id))
        .where(Document.connector_id.in_(ids), Document.is_deleted.is_(False))
        .group_by(Document.connector_id)
    ).all()
    return {connector_id: count for connector_id, count in rows}


def _test(kind: str, config: dict, credentials: dict) -> dict:
    provider = provider_class(kind)(config, credentials)
    try:
        message = provider.test()
        return {"ok": True, "message": message}
    except ConnectorError as exc:
        return {"ok": False, "message": str(exc)}
    except Exception as exc:  # report, don't 500: the admin is checking settings
        return {"ok": False, "message": f"Unexpected error: {exc.__class__.__name__}"}
    finally:
        provider.close()


# ---------------------------------------------------------------- endpoints

@router.get("/kinds")
def connector_kinds(user=Depends(current_user)):
    """The connector types, their settings and how to get their tokens (drives the form)."""
    return [cls.describe() for cls in PROVIDERS.values()]


@router.get("/")
def list_connectors(db: Session = Depends(get_db), user=Depends(current_user)):
    _require_connector_admin(user)
    connectors = db.scalars(_scoped(user).order_by(Connector.created_at.desc(), Connector.id.desc())).all()
    counts = _counts(db, [item.id for item in connectors])
    return [_serialize(item, counts.get(item.id, 0)) for item in connectors]


@router.get("/stats")
def connector_stats(db: Session = Depends(get_db), user=Depends(current_user)):
    """Totals across the connectors the admin manages."""
    _require_connector_admin(user)
    connectors = db.scalars(_scoped(user)).all()
    counts = _counts(db, [item.id for item in connectors])
    return {
        "connectors": len(connectors),
        "active": sum(1 for item in connectors if item.is_active),
        "errors": sum(1 for item in connectors if item.status == "error"),
        "documents": sum(counts.values()),
        "last_synced_at": _iso(max((item.last_synced_at for item in connectors if item.last_synced_at), default=None)),
        "scheduler_enabled": _scheduler_enabled(),
    }


def _scheduler_enabled() -> bool:
    from app.core.config import settings

    return bool(settings.connector_sync_enabled)


@router.post("/", status_code=201)
def create_connector(payload: ConnectorCreate, db: Session = Depends(get_db), user=Depends(current_user)):
    _require_connector_admin(user)
    if payload.workspace_id is not None:
        require_workspace_access(db, user, payload.workspace_id)
    _check_knowledge_base(db, user, payload.knowledge_base_id, payload.workspace_id)
    config, credentials = _clean(payload.kind, payload.config, payload.credentials)
    if 0 < payload.sync_interval_minutes < MIN_INTERVAL_MINUTES:
        raise HTTPException(status_code=422, detail=f"Sync at most every {MIN_INTERVAL_MINUTES} minutes (or 0 for manual syncs only)")
    connector = Connector(
        organization_id=user.organization_id,
        owner_id=user.id,
        workspace_id=payload.workspace_id,
        knowledge_base_id=payload.knowledge_base_id,
        kind=payload.kind,
        name=payload.name.strip(),
        config=config,
        credentials_encrypted=secrets.encrypt_json(credentials) if credentials else None,
        is_active=payload.is_active,
        sync_interval_minutes=payload.sync_interval_minutes,
        status="idle",
        stats={},
    )
    db.add(connector)
    db.flush()
    db.add(AuditLog(user_id=user.id, action="connector_created", details={"connector_id": connector.id, "kind": connector.kind}))
    db.commit()
    db.refresh(connector)
    return _serialize(connector, 0)


@router.get("/{connector_id}")
def get_connector(connector_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    connector = _load(db, user, connector_id)
    return _serialize(connector, _counts(db, [connector.id]).get(connector.id, 0))


@router.patch("/{connector_id}")
def update_connector(connector_id: int, payload: ConnectorUpdate, db: Session = Depends(get_db), user=Depends(current_user)):
    connector = _load(db, user, connector_id)
    updates = payload.model_dump(exclude_unset=True)
    workspace_id = updates.get("workspace_id", connector.workspace_id)
    if "workspace_id" in updates and workspace_id is not None:
        require_workspace_access(db, user, workspace_id)
    knowledge_base_id = updates.get("knowledge_base_id", connector.knowledge_base_id)
    if "knowledge_base_id" in updates or "workspace_id" in updates:
        _check_knowledge_base(db, user, knowledge_base_id, workspace_id)
    if "config" in updates or "credentials" in updates:
        try:
            stored = secrets.decrypt_json(connector.credentials_encrypted)
        except secrets.SecretDecryptionError:
            stored = {}
        merged = {**stored, **{key: value for key, value in (updates.get("credentials") or {}).items() if str(value or "").strip()}}
        config, credentials = _clean(connector.kind, updates.get("config", connector.config or {}), merged)
        connector.config = config
        connector.credentials_encrypted = secrets.encrypt_json(credentials) if credentials else None
    if "name" in updates and updates["name"]:
        connector.name = updates["name"].strip()
    if "sync_interval_minutes" in updates and updates["sync_interval_minutes"] is not None:
        if 0 < updates["sync_interval_minutes"] < MIN_INTERVAL_MINUTES:
            raise HTTPException(status_code=422, detail=f"Sync at most every {MIN_INTERVAL_MINUTES} minutes (or 0 for manual syncs only)")
        connector.sync_interval_minutes = updates["sync_interval_minutes"]
    if "is_active" in updates and updates["is_active"] is not None:
        connector.is_active = updates["is_active"]
    connector.workspace_id = workspace_id
    connector.knowledge_base_id = knowledge_base_id
    db.add(AuditLog(user_id=user.id, action="connector_updated", details={"connector_id": connector.id, "fields": sorted(updates)}))
    db.commit()
    db.refresh(connector)
    return _serialize(connector, _counts(db, [connector.id]).get(connector.id, 0))


@router.delete("/{connector_id}", status_code=204)
def delete_connector(
    connector_id: int,
    delete_documents: bool = Query(default=False, description="Also delete the documents it imported"),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    connector = _load(db, user, connector_id)
    if connector_sync.is_running(connector.id):
        raise HTTPException(status_code=409, detail="A sync is running; try again when it finishes")
    document_ids = list(db.scalars(select(Document.id).where(Document.connector_id == connector.id, Document.is_deleted.is_(False))).all())
    if delete_documents and document_ids:
        from app.api.v1.endpoints.documents import delete_document

        for document_id in document_ids:
            delete_document(document_id, db=db, user=user)
    else:
        # Keep the documents as ordinary ones.
        db.execute(update(Document).where(Document.connector_id == connector.id).values(connector_id=None))
    db.add(AuditLog(user_id=user.id, action="connector_deleted", details={
        "connector_id": connector.id, "kind": connector.kind, "documents_deleted": len(document_ids) if delete_documents else 0,
    }))
    db.delete(connector)
    db.commit()
    return Response(status_code=204)


@router.post("/test")
def test_new_connector(payload: ConnectorTest, user=Depends(current_user)):
    """Check settings before saving them."""
    _require_connector_admin(user)
    config, credentials = _clean(payload.kind, payload.config, payload.credentials)
    return _test(payload.kind, config, credentials)


@router.post("/{connector_id}/test")
def test_connector(connector_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    connector = _load(db, user, connector_id)
    try:
        credentials = secrets.decrypt_json(connector.credentials_encrypted)
    except secrets.SecretDecryptionError as exc:
        return {"ok": False, "message": str(exc)}
    return _test(connector.kind, connector.config or {}, credentials)


@router.post("/{connector_id}/sync", status_code=202)
def sync_now(
    connector_id: int,
    wait: bool = Query(default=False, description="Sync in this request and return the result"),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    connector = _load(db, user, connector_id)
    if connector_sync.is_running(connector.id):
        return JSONResponse(status_code=409, content={"detail": "A sync is already running", "status": "syncing"})
    db.add(AuditLog(user_id=user.id, action="connector_sync_requested", details={"connector_id": connector.id}))
    db.commit()
    if wait:
        run = connector_sync.sync_connector(db, connector.id, trigger="manual")
        db.refresh(connector)
        return {"status": connector.status, "run": run, "connector": _serialize(connector)}
    connector_sync.start_background_sync(connector.id, trigger="manual")
    return {"status": "syncing", "connector_id": connector.id}


@router.get("/{connector_id}/history")
def sync_history(connector_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    connector = _load(db, user, connector_id)
    return (connector.stats or {}).get("history") or []


@router.get("/{connector_id}/documents")
def connector_documents(
    connector_id: int,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    connector = _load(db, user, connector_id)
    documents = db.scalars(
        select(Document)
        .where(Document.connector_id == connector.id, Document.is_deleted.is_(False))
        .order_by(Document.updated_at.desc(), Document.id.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": item.id, "filename": item.filename, "status": item.status, "source_url": item.source_url,
            "external_id": item.external_id, "size_bytes": item.size_bytes, "updated_at": _iso(item.updated_at),
        }
        for item in documents
    ]


@router.post("/import-url", status_code=201)
def import_url(payload: UrlImport, db: Session = Depends(get_db), user=Depends(current_user)):
    """Fetch one public web page (or file) and add it as a document."""
    if payload.workspace_id is not None:
        require_workspace_access(db, user, payload.workspace_id)
    _check_knowledge_base(db, user, payload.knowledge_base_id, payload.workspace_id)
    try:
        page = url_import.fetch(payload.url, url_import.max_import_bytes())
        filename, _suffix = url_import.filename_for(page)
    except UrlImportError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not page.data:
        raise HTTPException(status_code=422, detail="The page is empty")
    upload = validated(filename, page.data, page.content_type)
    return create_document(
        db, user, upload, payload.workspace_id, payload.allow_duplicate,
        details={"source_url": page.final_url},
        attributes={"source_type": "url", "source_url": page.final_url[:2000]},
        knowledge_base_id=payload.knowledge_base_id,
    )
