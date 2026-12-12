"""Syncing a connector: remote items → documents (new document, new version, or unchanged).

For every item the provider lists:

* never seen → a new document (source_type "connector", connector_id,
  external_id), added to the connector's knowledge base if it has one;
* seen, and the remote copy changed after our last version (or, without a
  modified time, its bytes differ) → a new DocumentVersion, like an upload of
  a new version;
* unchanged, still processing, or deleted by a user in the app → skipped.

Items removed at the source are kept (they may still be cited); a user can
delete them. Each item is committed on its own, so one bad file does not undo
the others. The run's counts and errors are kept in ``connector.stats``
(``history`` holds the last runs).
"""
from __future__ import annotations

from datetime import datetime, timezone
import logging
import threading

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.audit_log import AuditLog
from app.models.connector import Connector
from app.models.document import Document
from app.models.document_version import DocumentVersion
from app.models.user import User
from app.services import secrets
from app.services.connectors import ConnectorError, Provider, RemoteItem, provider_class
from app.services.document_storage import validated
from app.workers.document_queue import IN_FLIGHT_STATUSES

logger = logging.getLogger(__name__)

HISTORY_LENGTH = 20
MAX_ERRORS = 20
# A sync marked running for longer than this is assumed dead (process restart).
STALE_SYNC_SECONDS = 3 * 3600

_running: set[int] = set()
_lock = threading.Lock()


def now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def build_provider(connector: Connector, credentials: dict | None = None) -> Provider:
    cls = provider_class(connector.kind)
    if credentials is None:
        credentials = secrets.decrypt_json(connector.credentials_encrypted)
    return cls(connector.config or {}, credentials)


def is_running(connector_id: int) -> bool:
    with _lock:
        return connector_id in _running


def _claim(connector_id: int) -> bool:
    with _lock:
        if connector_id in _running:
            return False
        _running.add(connector_id)
        return True


def _release(connector_id: int) -> None:
    with _lock:
        _running.discard(connector_id)


def _sync_item(db: Session, connector: Connector, owner: User, provider: Provider, item: RemoteItem) -> str:
    """Bring one remote item in; returns "added", "updated" or "skipped"."""
    from app.api.v1.endpoints.upload import add_to_knowledge_base, add_version, create_document

    existing = db.scalar(
        select(Document)
        .where(Document.connector_id == connector.id, Document.external_id == item.external_id)
        .order_by(Document.is_deleted, Document.id.desc())
        .limit(1)
    )
    if existing is not None and existing.is_deleted:
        return "skipped"  # deleted in the app: don't bring it back
    if existing is not None:
        if connector.knowledge_base_id is not None:
            add_to_knowledge_base(db, connector.knowledge_base_id, existing.id)
            db.commit()
        if existing.status in IN_FLIGHT_STATUSES:
            return "skipped"
        if item.modified_at is not None:
            last = db.scalar(select(func.max(DocumentVersion.created_at)).where(DocumentVersion.document_id == existing.id))
            if last is not None and _aware(last) >= _aware(item.modified_at):
                return "skipped"
    fetched = provider.fetch(item)
    try:
        upload = validated(fetched.filename, fetched.data, fetched.content_type)
    except HTTPException as exc:
        raise ConnectorError(f"{item.name}: {exc.detail}") from exc
    if existing is not None:
        if upload.checksum == existing.checksum:
            return "skipped"
        add_version(db, owner, existing, upload, f"Synced from {connector.name}", rename=True)
        if item.url and existing.source_url != item.url:
            existing.source_url = item.url[:2000]
            db.commit()
        return "updated"
    create_document(
        db, owner, upload, connector.workspace_id, allow_duplicate=True,
        details={"connector_id": connector.id, "external_id": item.external_id},
        attributes={
            "source_type": "connector",
            "connector_id": connector.id,
            "external_id": item.external_id[:500],
            "source_url": (item.url or "")[:2000] or None,
        },
        knowledge_base_id=connector.knowledge_base_id,
    )
    return "added"


def sync_connector(db: Session, connector_id: int, trigger: str = "manual") -> dict:
    """Run one sync now, in this thread. Returns the run summary (also stored in stats.history)."""
    if not _claim(connector_id):
        return {"status": "already_running"}
    try:
        return _sync(db, connector_id, trigger)
    finally:
        _release(connector_id)


def _sync(db: Session, connector_id: int, trigger: str) -> dict:
    connector = db.get(Connector, connector_id)
    if connector is None:
        return {"status": "missing"}
    started = now()
    run = {
        "started_at": started.isoformat(), "finished_at": None, "trigger": trigger, "status": "running",
        "added": 0, "updated": 0, "skipped": 0, "failed": 0, "errors": [],
    }
    connector.status = "syncing"
    connector.stats = {**(connector.stats or {}), "started_at": started.isoformat()}
    db.commit()

    provider = None
    fatal: str | None = None
    try:
        owner = db.get(User, connector.owner_id)
        if owner is None or not owner.is_active:
            raise ConnectorError("The connector's owner account is no longer active; recreate the connector.")
        provider = build_provider(connector)
        for item in provider.list_items():
            try:
                outcome = _sync_item(db, connector, owner, provider, item)
                run[outcome] += 1
            except Exception as exc:
                db.rollback()
                run["failed"] += 1
                message = str(exc) if isinstance(exc, ConnectorError) else f"{item.name}: {exc.__class__.__name__}: {exc}"
                if not isinstance(exc, ConnectorError):
                    logger.warning("Connector %s: item %s failed", connector_id, item.external_id, exc_info=True)
                if len(run["errors"]) < MAX_ERRORS:
                    run["errors"].append(message[:500])
    except ConnectorError as exc:
        fatal = str(exc)
    except secrets.SecretDecryptionError as exc:
        fatal = str(exc)
    except Exception as exc:  # never leave the connector "syncing"
        logger.exception("Connector %s sync failed", connector_id)
        fatal = f"Unexpected error: {exc.__class__.__name__}: {exc}"
        db.rollback()
    finally:
        if provider is not None:
            provider.close()

    connector = db.get(Connector, connector_id)
    if connector is None:
        return {"status": "missing"}
    if provider is not None and provider.updated_credentials:
        connector.credentials_encrypted = secrets.encrypt_json(provider.updated_credentials)
    finished = now()
    run["finished_at"] = finished.isoformat()
    run["status"] = "error" if fatal else ("partial" if run["failed"] else "ok")
    if fatal:
        run["errors"].insert(0, fatal[:500])
    totals = connector.stats or {}
    history = [run, *(totals.get("history") or [])][:HISTORY_LENGTH]
    document_count = db.scalar(
        select(func.count(Document.id)).where(Document.connector_id == connector.id, Document.is_deleted.is_(False))
    ) or 0
    connector.stats = {
        "added": int(totals.get("added") or 0) + run["added"],
        "updated": int(totals.get("updated") or 0) + run["updated"],
        "skipped": run["skipped"],
        "failed": run["failed"],
        "documents": document_count,
        "last_run": run,
        "history": history,
    }
    connector.status = "error" if fatal else "ok"
    connector.last_error = fatal or (run["errors"][0] if run["errors"] else None)
    connector.last_synced_at = finished
    db.add(AuditLog(user_id=connector.owner_id, action="connector_synced", details={
        "connector_id": connector.id, "status": run["status"], "added": run["added"], "updated": run["updated"],
        "failed": run["failed"], "trigger": trigger,
    }))
    db.commit()
    return run


def start_background_sync(connector_id: int, trigger: str = "manual") -> bool:
    """Sync in a daemon thread with its own session; False when a sync is already running."""
    if is_running(connector_id):
        return False

    def work() -> None:
        db = SessionLocal()
        try:
            sync_connector(db, connector_id, trigger)
        except Exception:
            logger.exception("Background sync of connector %s failed", connector_id)
        finally:
            db.close()

    threading.Thread(target=work, name=f"connector-sync-{connector_id}", daemon=True).start()
    return True


def due_connectors(db: Session, at: datetime | None = None) -> list[int]:
    """Active connectors whose interval has passed since their last sync."""
    at = at or now()
    due = []
    for connector in db.scalars(select(Connector).where(Connector.is_active.is_(True)).order_by(Connector.id)).all():
        if connector.status == "syncing":
            started = (connector.stats or {}).get("started_at")
            try:
                started_at = _aware(datetime.fromisoformat(started)) if started else None
            except ValueError:
                started_at = None
            if is_running(connector.id) or (started_at and (at - started_at).total_seconds() < STALE_SYNC_SECONDS):
                continue
        last = _aware(connector.last_synced_at)
        interval = max(5, int(connector.sync_interval_minutes or 0)) * 60
        if connector.sync_interval_minutes and connector.sync_interval_minutes > 0 and (last is None or (at - last).total_seconds() >= interval):
            due.append(connector.id)
    return due
