"""Outgoing webhooks (document.processed, ...).

A webhook created by an administrator receives the events of the whole
organization; anyone else's receives only events about their own documents and
chats. The signing secret is shown once, at creation (or when rotated).
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.database import get_db
from app.models.audit_log import AuditLog
from app.models.platform import Webhook, WebhookDelivery
from app.services import webhook_service

router = APIRouter(prefix="/webhooks", tags=["Webhooks"])

MAX_WEBHOOKS = 20


class WebhookCreate(BaseModel):
    url: str = Field(min_length=8, max_length=1000)
    events: list[str] = Field(min_length=1)
    is_active: bool = True


class WebhookUpdate(BaseModel):
    url: str | None = Field(default=None, min_length=8, max_length=1000)
    events: list[str] | None = None
    is_active: bool | None = None
    rotate_secret: bool = False


def _is_admin(user) -> bool:
    return user.role == "ADMIN" and user.organization_id is not None


def _clean_events(events: list[str]) -> list[str]:
    cleaned = []
    for event in events:
        name = event.strip()
        if name not in webhook_service.EVENTS:
            raise HTTPException(422, f"Unknown event {name!r}; choose from {', '.join(webhook_service.EVENTS)}")
        if name not in cleaned:
            cleaned.append(name)
    if not cleaned:
        raise HTTPException(422, "Choose at least one event")
    return cleaned


def _clean_url(url: str) -> str:
    try:
        return webhook_service.validate_url(url)
    except webhook_service.WebhookUrlError as exc:
        raise HTTPException(422, str(exc)) from exc


def _visible(user):
    if _is_admin(user):
        return (Webhook.user_id == user.id) | (Webhook.organization_id == user.organization_id)
    return Webhook.user_id == user.id


def _get(db: Session, user, webhook_id: int) -> Webhook:
    hook = db.scalar(select(Webhook).where(Webhook.id == webhook_id, _visible(user)))
    if hook is None:
        raise HTTPException(404, "Webhook not found")
    return hook


def _delivery_out(delivery: WebhookDelivery) -> dict:
    return {
        "id": delivery.id,
        "webhook_id": delivery.webhook_id,
        "event": delivery.event,
        "status_code": delivery.status_code,
        "ok": delivery.error is None and delivery.status_code is not None and delivery.status_code < 300,
        "error": delivery.error,
        "duration_ms": delivery.duration_ms,
        "created_at": delivery.created_at,
        "payload": delivery.payload,
    }


def _out(db: Session, hook: Webhook) -> dict:
    deliveries = db.scalar(select(func.count(WebhookDelivery.id)).where(WebhookDelivery.webhook_id == hook.id)) or 0
    return {
        "id": hook.id,
        "url": hook.url,
        "events": hook.events or [],
        "is_active": hook.is_active,
        "scope": "organization" if hook.organization_id is not None else "personal",
        "user_id": hook.user_id,
        "secret_hint": f"{hook.secret[:6]}…{hook.secret[-4:]}" if hook.secret else None,
        "last_status": hook.last_status,
        "last_error": hook.last_error,
        "deliveries": deliveries,
        "created_at": hook.created_at,
    }


@router.get("/events")
def list_events(user=Depends(current_user)):
    return [{"event": name, "description": description} for name, description in webhook_service.EVENTS.items()]


@router.get("")
def list_webhooks(db: Session = Depends(get_db), user=Depends(current_user)):
    hooks = db.scalars(select(Webhook).where(_visible(user)).order_by(Webhook.id.desc())).all()
    return [_out(db, hook) for hook in hooks]


@router.post("", status_code=201)
def create_webhook(payload: WebhookCreate, db: Session = Depends(get_db), user=Depends(current_user)):
    """Create a webhook. The response's `secret` is shown only now: use it to verify signatures."""
    count = db.scalar(select(func.count(Webhook.id)).where(Webhook.user_id == user.id)) or 0
    if count >= MAX_WEBHOOKS:
        raise HTTPException(409, f"You already have {MAX_WEBHOOKS} webhooks; delete one first")
    hook = Webhook(
        organization_id=user.organization_id if _is_admin(user) else None,
        user_id=user.id,
        url=_clean_url(payload.url),
        events=_clean_events(payload.events),
        secret=webhook_service.generate_secret(),
        is_active=payload.is_active,
    )
    db.add(hook)
    db.flush()
    db.add(AuditLog(user_id=user.id, action="webhook_created", details={"webhook_id": hook.id, "events": hook.events}))
    db.commit()
    db.refresh(hook)
    return {**_out(db, hook), "secret": hook.secret}


@router.patch("/{webhook_id}")
def update_webhook(webhook_id: int, payload: WebhookUpdate, db: Session = Depends(get_db), user=Depends(current_user)):
    hook = _get(db, user, webhook_id)
    if payload.url is not None:
        hook.url = _clean_url(payload.url)
    if payload.events is not None:
        hook.events = _clean_events(payload.events)
    if payload.is_active is not None:
        hook.is_active = payload.is_active
    if payload.rotate_secret:
        hook.secret = webhook_service.generate_secret()
    db.add(AuditLog(user_id=user.id, action="webhook_updated", details={"webhook_id": hook.id, "rotated_secret": payload.rotate_secret}))
    db.commit()
    db.refresh(hook)
    result = _out(db, hook)
    if payload.rotate_secret:
        result["secret"] = hook.secret
    return result


@router.delete("/{webhook_id}", status_code=204)
def delete_webhook(webhook_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    hook = _get(db, user, webhook_id)
    db.add(AuditLog(user_id=user.id, action="webhook_deleted", details={"webhook_id": hook.id}))
    # The foreign key cascades on PostgreSQL; delete explicitly for SQLite.
    db.execute(delete(WebhookDelivery).where(WebhookDelivery.webhook_id == hook.id))
    db.delete(hook)
    db.commit()
    return Response(status_code=204)


@router.post("/{webhook_id}/test")
def test_webhook(webhook_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    """Send a `webhook.test` event now (one attempt) and return the delivery."""
    hook = _get(db, user, webhook_id)
    delivery = webhook_service.deliver(db, hook, webhook_service.TEST_EVENT, {
        "message": "Test delivery from KnowledgeSphere AI",
        "webhook_id": hook.id,
        "requested_by": user.id,
    })
    return _delivery_out(delivery)


@router.get("/{webhook_id}/deliveries")
def list_deliveries(
    webhook_id: int,
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    hook = _get(db, user, webhook_id)
    deliveries = db.scalars(
        select(WebhookDelivery).where(WebhookDelivery.webhook_id == hook.id)
        .order_by(WebhookDelivery.id.desc()).limit(limit)
    ).all()
    return [_delivery_out(item) for item in deliveries]
