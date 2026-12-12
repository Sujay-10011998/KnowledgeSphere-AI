"""In-app and email notifications, filtered by each user's preferences."""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.notification import Notification
from app.models.user import User
from app.services import email_service

logger = logging.getLogger(__name__)

# Event type -> (label, description, default in-app, default email)
EVENT_TYPES: dict[str, tuple[str, str, bool, bool]] = {
    "document_processed": ("Document ready", "A document you uploaded finished processing and is searchable.", True, False),
    "document_failed": ("Processing failed", "A document you uploaded could not be processed.", True, True),
    "invitation_accepted": ("Invitation accepted", "Someone you invited joined your organization.", True, True),
    "member_joined": ("New member", "A new member joined your organization (administrators).", True, False),
    "security": ("Security alerts", "Password changes, password resets, account lockouts and role changes.", True, True),
    "mention": ("Mentions", "Someone mentioned you in a comment on a document or an answer.", True, True),
    "answer_flagged": ("Flagged answers", "An answer was reported as wrong and waits in the review queue (administrators).", True, False),
    "flag_reviewed": ("Flag reviewed", "An administrator resolved or dismissed an answer you flagged.", True, False),
    "saved_search_match": ("Saved search alerts", "A new document matches one of your saved searches with alerts on.", True, False),
}
# Security alerts are always delivered in-app; only email can be turned off.
MANDATORY_IN_APP = frozenset({"security"})


def preferences(user: User) -> dict[str, dict[str, bool]]:
    stored = user.notification_preferences or {}
    result: dict[str, dict[str, bool]] = {}
    for event, (_label, _description, in_app, email) in EVENT_TYPES.items():
        saved = stored.get(event) if isinstance(stored.get(event), dict) else {}
        result[event] = {
            "in_app": True if event in MANDATORY_IN_APP else bool(saved.get("in_app", in_app)),
            "email": bool(saved.get("email", email)),
        }
    return result


def preference_catalog(user: User) -> list[dict]:
    current = preferences(user)
    return [
        {
            "type": event,
            "label": label,
            "description": description,
            "in_app": current[event]["in_app"],
            "email": current[event]["email"],
            "in_app_locked": event in MANDATORY_IN_APP,
        }
        for event, (label, description, _in_app, _email) in EVENT_TYPES.items()
    ]


def update_preferences(user: User, updates: dict[str, dict[str, bool]]) -> dict[str, dict[str, bool]]:
    current = preferences(user)
    for event, values in updates.items():
        if event not in EVENT_TYPES or not isinstance(values, dict):
            continue
        for channel in ("in_app", "email"):
            if channel in values and not (channel == "in_app" and event in MANDATORY_IN_APP):
                current[event][channel] = bool(values[channel])
    user.notification_preferences = current
    return current


def notify(
    db: Session,
    user: User,
    event: str,
    title: str,
    body: str = "",
    link: str | None = None,
    data: dict | None = None,
) -> Notification | None:
    """Record (and optionally email) a notification. The caller commits."""
    if event not in EVENT_TYPES:
        raise ValueError(f"Unknown notification type: {event}")
    if user.is_deleted or not user.is_active:
        return None
    channels = preferences(user)[event]
    notification = None
    if channels["in_app"]:
        notification = Notification(
            user_id=user.id,
            type=event,
            title=title[:300],
            body=body,
            link=link,
            data=data or {},
        )
        db.add(notification)
    if channels["email"]:
        email_service.send_notification_email(user.email, title, body, link)
    return notification


def notify_admins(
    db: Session,
    organization_id: int,
    event: str,
    title: str,
    body: str = "",
    link: str | None = None,
    exclude_user_ids: set | None = None,
    data: dict | None = None,
) -> int:
    """Notify every active administrator of the organization; returns how many were notified."""
    admins = db.scalars(select(User).where(
        User.organization_id == organization_id,
        User.role == "ADMIN",
        User.is_active.is_(True),
        User.is_deleted.is_(False),
    )).all()
    count = 0
    for admin in admins:
        if admin.id not in (exclude_user_ids or set()):
            if notify(db, admin, event, title, body, link, data) is not None:
                count += 1
    return count


def notify_mentions(
    db: Session,
    author: User,
    user_ids: list[int],
    title: str,
    body: str = "",
    link: str | None = None,
    data: dict | None = None,
) -> list[int]:
    """Tell each mentioned colleague (same organization, not the author) once; returns who was notified."""
    if not user_ids or author.organization_id is None:
        return []
    users = db.scalars(select(User).where(
        User.id.in_(set(user_ids)),
        User.organization_id == author.organization_id,
        User.is_active.is_(True),
        User.is_deleted.is_(False),
    )).all()
    notified: list[int] = []
    for user in users:
        if user.id == author.id:
            continue
        notify(db, user, "mention", title, body, link, data)
        notified.append(user.id)
    return notified


def notify_document_result(document_id: int) -> None:
    """Tell a document's owner that background processing finished (own session)."""
    from app.core.database import SessionLocal
    from app.models.document import Document

    try:
        with SessionLocal() as db:
            document = db.get(Document, document_id)
            if document is None or document.is_deleted:
                return
            owner = db.get(User, document.owner_id)
            if owner is None:
                return
            link = f"/documents/{document.id}"
            if document.status == "failed":
                notify(db, owner, "document_failed", f"Couldn't process {document.filename}",
                       "Open the document to see the error and reprocess it.", link, {"document_id": document.id})
            elif document.status == "completed_without_text":
                notify(db, owner, "document_failed", f"No readable text in {document.filename}",
                       "The file was stored, but no text could be extracted from it.", link, {"document_id": document.id})
            elif document.status.startswith("completed"):
                notify(db, owner, "document_processed", f"{document.filename} is ready",
                       "It is now searchable in AI Search and AI Chat.", link, {"document_id": document.id})
            db.commit()
    except Exception:
        logger.warning("Could not record the processing notification of document %s", document_id, exc_info=True)
