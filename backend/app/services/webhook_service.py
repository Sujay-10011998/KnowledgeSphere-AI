"""Outgoing webhooks.

`emit_event()` finds the active webhooks subscribed to an event (those of the
organization, and the user's own) and POSTs to each in a background thread:

    POST <url>
    Content-Type: application/json
    X-KnowledgeSphere-Event: document.processed
    X-KnowledgeSphere-Delivery: <uuid>
    X-KnowledgeSphere-Signature: sha256=<hex HMAC-SHA256 of the raw body with the webhook secret>

    {"id": "<uuid>", "event": "document.processed", "created_at": "...", "data": {...}}

Every attempt is stored as a WebhookDelivery. Private, loopback and link-local
addresses are refused (SSRF) outside development and test.
"""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone
import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import socket
import sys
import threading
import time
import uuid

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import is_development, settings
from app.models.platform import Webhook, WebhookDelivery

logger = logging.getLogger(__name__)

EVENTS: dict[str, str] = {
    "document.processed": "A document finished processing and is searchable",
    "document.failed": "A document could not be processed",
    "chat.answered": "The assistant answered a chat question",
    "answer.flagged": "Someone flagged an answer for review",
}
TEST_EVENT = "webhook.test"
SIGNATURE_HEADER = "X-KnowledgeSphere-Signature"
USER_AGENT = "KnowledgeSphere-Webhooks/1.0"
# Pauses before re-trying a delivery that failed with a connection error or 5xx.
RETRY_DELAYS: tuple[float, ...] = (2.0, 10.0)
MAX_ERROR_LENGTH = 500

_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="webhooks")
_pending: set[Future] = set()
_pending_lock = threading.Lock()


class WebhookUrlError(ValueError):
    """The URL may not receive webhooks."""


def generate_secret() -> str:
    return "whsec_" + secrets.token_hex(24)


def sign(secret: str, body: bytes) -> str:
    """Value of the signature header: `sha256=` + hex HMAC-SHA256 of the raw body."""
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _private_networks_allowed() -> bool:
    return is_development()


def _blocked_address(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
        or ip.is_multicast or ip.is_unspecified or not ip.is_global
    )


def validate_url(url: str) -> str:
    """The cleaned URL, or WebhookUrlError. Resolves the host to refuse internal addresses."""
    url = (url or "").strip()
    try:
        parsed = httpx.URL(url)
    except Exception as exc:
        raise WebhookUrlError("Enter a valid http(s) URL") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.host:
        raise WebhookUrlError("Enter a valid http(s) URL")
    if parsed.userinfo:
        raise WebhookUrlError("Credentials in the URL are not allowed; use the signing secret instead")
    if _private_networks_allowed():
        return url
    host = parsed.host
    if host.lower() in {"localhost", "localhost.localdomain"} or host.lower().endswith(".localhost"):
        raise WebhookUrlError("Webhooks cannot be sent to local or private addresses")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise WebhookUrlError(f"Could not resolve {host}") from exc
    addresses = {info[4][0] for info in infos}
    if not addresses or any(_blocked_address(address) for address in addresses):
        raise WebhookUrlError("Webhooks cannot be sent to local or private addresses")
    return url


def _envelope(event: str, payload: dict) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "event": event,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "data": payload,
    }


def deliver(db: Session, webhook: Webhook, event: str, payload: dict, *, retries: tuple[float, ...] = ()) -> WebhookDelivery:
    """POST one event to one webhook now, record the delivery and commit."""
    envelope = _envelope(event, payload)
    body = json.dumps(envelope, separators=(",", ":"), default=str).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "X-KnowledgeSphere-Event": event,
        "X-KnowledgeSphere-Delivery": envelope["id"],
        SIGNATURE_HEADER: sign(webhook.secret, body),
    }
    status_code: int | None = None
    error: str | None = None
    started = time.perf_counter()
    for attempt in range(len(retries) + 1):
        status_code, error = None, None
        started = time.perf_counter()
        try:
            validate_url(webhook.url)  # again at delivery: DNS may have changed since it was saved
            response = httpx.post(
                webhook.url, content=body, headers=headers,
                timeout=settings.webhook_timeout_seconds, follow_redirects=False,
            )
            status_code = response.status_code
            if status_code >= 300:
                error = f"HTTP {status_code}: {response.text[:200]}".strip()
        except WebhookUrlError as exc:
            error = str(exc)
            break
        except httpx.TimeoutException:
            error = f"Timed out after {settings.webhook_timeout_seconds:g} s"
        except httpx.HTTPError as exc:
            error = f"{exc.__class__.__name__}: {exc}"
        except Exception as exc:  # never let one webhook break the others
            error = f"{exc.__class__.__name__}: {exc}"
        retryable = status_code is None or status_code >= 500 or status_code == 429
        if error is None or not retryable or attempt >= len(retries):
            break
        time.sleep(retries[attempt])
    delivery = WebhookDelivery(
        webhook_id=webhook.id,
        event=event,
        payload=envelope,
        status_code=status_code,
        error=error[:MAX_ERROR_LENGTH] if error else None,
        duration_ms=int((time.perf_counter() - started) * 1000),
    )
    db.add(delivery)
    webhook.last_status = status_code
    webhook.last_error = delivery.error
    db.commit()
    db.refresh(delivery)
    return delivery


def subscribed_webhooks(db: Session, organization_id: int | None, user_id: int | None, event: str) -> list[Webhook]:
    """Active webhooks of the organization, and the user's own, that listen to `event`."""
    scope = []
    if organization_id is not None:
        scope.append(Webhook.organization_id == organization_id)
    if user_id is not None:
        scope.append(Webhook.user_id == user_id)
    if not scope:
        return []
    hooks = db.scalars(select(Webhook).where(Webhook.is_active.is_(True), or_(*scope)).order_by(Webhook.id)).all()
    return [hook for hook in hooks if event in (hook.events or [])]


def _logging_usable() -> bool:
    """False while the interpreter shuts down or a handler's stream is closed (e.g. pytest
    has finished): background threads must then stay silent instead of printing errors."""
    if sys.is_finalizing():
        return False
    for handler in logging.getLogger().handlers + logger.handlers:
        stream = getattr(handler, "stream", None)
        if stream is not None and getattr(stream, "closed", False):
            return False
    return True


def _quiet_log(level: int, message: str, *args, exc_info: bool = False) -> None:
    try:
        if _logging_usable():
            logger.log(level, message, *args, exc_info=exc_info)
    except Exception:
        pass


def _matching_webhook_ids(organization_id: int | None, user_id: int | None, event: str) -> list[int]:
    from app.core import database

    with database.SessionLocal() as db:
        return [hook.id for hook in subscribed_webhooks(db, organization_id, user_id, event)]


def _deliver_event(webhook_ids: list[int], event: str, payload: dict) -> int:
    from app.core import database

    delivered = 0
    with database.SessionLocal() as db:
        for webhook_id in webhook_ids:
            hook = db.get(Webhook, webhook_id)
            if hook is None or not hook.is_active:
                continue
            try:
                deliver(db, hook, event, payload, retries=RETRY_DELAYS)
                delivered += 1
            except Exception:
                db.rollback()
                _quiet_log(logging.WARNING, "Webhook %s delivery of %s failed", webhook_id, event, exc_info=True)
    return delivered


def _run_safely(webhook_ids: list[int], event: str, payload: dict) -> int:
    try:
        return _deliver_event(webhook_ids, event, payload)
    except Exception:
        _quiet_log(logging.WARNING, "Could not deliver webhook event %s", event, exc_info=True)
        return 0


def emit_event(organization_id: int | None, user_id: int, event: str, payload: dict) -> None:
    """Send `event` to every subscribed webhook in the background. Never raises.

    The subscribed webhooks are looked up first (one indexed query): without any,
    nothing else happens and no thread is used."""
    try:
        webhook_ids = _matching_webhook_ids(organization_id, user_id, event)
    except Exception:
        _quiet_log(logging.DEBUG, "Webhook lookup for %s failed", event, exc_info=True)
        return
    if not webhook_ids:
        return
    try:
        future = _executor.submit(_run_safely, webhook_ids, event, dict(payload or {}))
    except Exception:  # executor shut down (process exiting)
        _quiet_log(logging.WARNING, "Webhook event %s dropped: delivery threads are not running", event)
        return
    with _pending_lock:
        _pending.add(future)
    future.add_done_callback(_forget)


def _forget(future: Future) -> None:
    with _pending_lock:
        _pending.discard(future)


def wait_for_deliveries(timeout: float = 10.0) -> None:
    """Block until queued deliveries finish (tests, shutdown)."""
    with _pending_lock:
        futures = list(_pending)
    if futures:
        wait(futures, timeout=timeout)


def document_processed(document_id: int) -> None:
    """Post-processing hook: emit document.processed or document.failed. Never raises."""
    try:
        from app.core import database
        from app.models.document import Document
        from app.models.document_chunk import DocumentChunk
        from app.models.processing_job import ProcessingJob
        from sqlalchemy import func

        with database.SessionLocal() as db:
            document = db.get(Document, document_id)
            if document is None or document.is_deleted:
                return
            status = (document.status or "").lower()
            if status == "failed":
                event = "document.failed"
            elif status.startswith("completed"):
                event = "document.processed"
            else:
                return  # still in flight (or uploaded): nothing to report yet
            payload = {
                "document_id": document.id,
                "filename": document.filename,
                "status": document.status,
                "content_type": document.content_type,
                "size_bytes": document.size_bytes,
                "organization_id": document.organization_id,
                "workspace_id": document.workspace_id,
                "owner_id": document.owner_id,
                "url": f"{settings.frontend_url.rstrip('/')}/documents/{document.id}",
            }
            if event == "document.processed":
                payload["chunk_count"] = db.scalar(
                    select(func.count(DocumentChunk.id)).where(DocumentChunk.document_id == document.id)
                ) or 0
            else:
                job = db.scalar(select(ProcessingJob).where(ProcessingJob.document_id == document.id).order_by(ProcessingJob.id.desc()).limit(1))
                payload["error"] = (job.error or "")[:MAX_ERROR_LENGTH] if job else None
            organization_id, owner_id = document.organization_id, document.owner_id
        emit_event(organization_id, owner_id, event, payload)
    except Exception:
        _quiet_log(logging.WARNING, "Webhook hook failed for document %s", document_id, exc_info=True)
