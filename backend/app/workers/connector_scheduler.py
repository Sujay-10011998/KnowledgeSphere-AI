"""Background scheduler for connector re-syncs.

A daemon thread wakes every CONNECTOR_SYNC_CHECK_SECONDS and syncs, one after
another, the active connectors whose sync_interval_minutes has passed since
their last sync (0 = manual syncs only). Does nothing when
CONNECTOR_SYNC_ENABLED is false.

With several API processes each runs a scheduler; a connector already syncing
in this process is skipped, and one marked "syncing" by another process is
left alone until the run looks stale (see sync.STALE_SYNC_SECONDS).
"""
from __future__ import annotations

import logging
import threading

from app.core.config import settings
from app.core.database import SessionLocal

logger = logging.getLogger(__name__)

_thread: threading.Thread | None = None
_stop = threading.Event()


def run_due_syncs(session_factory=None, stop: threading.Event | None = None) -> list[int]:
    """Sync every connector that is due; returns their ids. Used by the thread and by tests."""
    from app.services.connectors.sync import due_connectors, sync_connector

    factory = session_factory or SessionLocal
    db = factory()
    try:
        due = due_connectors(db)
    finally:
        db.close()
    for connector_id in due:
        if stop is not None and stop.is_set():
            break
        db = factory()
        try:
            sync_connector(db, connector_id, trigger="schedule")
        except Exception:
            logger.exception("Scheduled sync of connector %s failed", connector_id)
        finally:
            db.close()
    return due


def _loop() -> None:
    interval = max(10, int(settings.connector_sync_check_seconds or 300))
    # A short pause first so startup (migrations, model warm-up) is not slowed down.
    if _stop.wait(min(30, interval)):
        return
    while not _stop.is_set():
        try:
            run_due_syncs(stop=_stop)
        except Exception:
            logger.exception("Connector scheduler tick failed")
        if _stop.wait(interval):
            return


def start_connector_scheduler() -> None:
    global _thread
    if not settings.connector_sync_enabled:
        return None
    if _thread is not None and _thread.is_alive():
        return None
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="connector-scheduler", daemon=True)
    _thread.start()
    logger.info("Connector scheduler started (checks every %ss)", settings.connector_sync_check_seconds)
    return None


def stop_connector_scheduler() -> None:
    global _thread
    _stop.set()
    if _thread is not None:
        _thread.join(timeout=5)
    _thread = None
    return None
