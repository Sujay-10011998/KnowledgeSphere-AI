"""Who may see a chat answer: its asker, or colleagues it was shared with."""
from __future__ import annotations

import copy
import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.chat import ChatMessage, ChatSession
from app.models.document import Document
from app.models.user import User
from app.services.knowledge_scope import authorized_documents_query

MENTION_TOKEN = re.compile(r"@\[([^\]\n]{1,200})\]\(user:(\d+)\)")


def display_name(user: User | None) -> str:
    if user is None:
        return "Former member"
    return (user.full_name or "").strip() or user.email.split("@")[0]


def same_organization(viewer, owner) -> bool:
    return viewer.organization_id is not None and viewer.organization_id == owner.organization_id


def can_view_shared_session(db: Session, viewer, session: ChatSession, share_token: str | None = None) -> bool:
    """The owner always; otherwise the session must be shared (and the token match, when given)
    and the viewer must belong to the owner's organization."""
    if session.user_id == viewer.id:
        return True
    if not session.share_token:
        return False
    if share_token is not None and share_token != session.share_token:
        return False
    owner = db.get(User, session.user_id)
    return owner is not None and same_organization(viewer, owner)


def visible_message(db: Session, viewer, message_id: int, share_token: str | None = None) -> tuple[ChatMessage, ChatSession]:
    """The message and its session, or 404 when the viewer may not see it."""
    message = db.get(ChatMessage, message_id)
    session = db.get(ChatSession, message.session_id) if message is not None else None
    if message is None or session is None or not can_view_shared_session(db, viewer, session, share_token):
        raise HTTPException(status_code=404, detail="Answer not found")
    return message, session


def question_before(db: Session, message: ChatMessage) -> str:
    """The user question this assistant message answers."""
    question = db.scalar(select(ChatMessage).where(
        ChatMessage.session_id == message.session_id,
        ChatMessage.role == "user",
        ChatMessage.id < message.id,
    ).order_by(ChatMessage.id.desc()).limit(1))
    return question.content if question is not None else ""


def cited_document_ids(metadata: dict) -> set[int]:
    ids: set[int] = set()
    for key in ("sources", "citations", "attachments"):
        for item in metadata.get(key) or []:
            if isinstance(item, dict) and isinstance(item.get("document_id"), int):
                ids.add(item["document_id"])
    return ids


def readable_document_ids(db: Session, viewer, document_ids: set[int]) -> set[int]:
    if not document_ids:
        return set()
    return set(db.scalars(
        authorized_documents_query(viewer, None, None).with_only_columns(Document.id).where(Document.id.in_(document_ids))
    ).all())


def mark_readable(db: Session, viewer, metadata: dict | None, readable: set[int] | None = None) -> dict:
    """A copy of a message's citation metadata where every source, citation and attachment
    carries `readable`: False for documents the viewer may not open (filename, page and
    excerpt stay: the person who shared the answer chose to show them)."""
    result = copy.deepcopy(metadata or {})
    if readable is None:
        readable = readable_document_ids(db, viewer, cited_document_ids(result))
    for key in ("sources", "citations", "attachments"):
        items = result.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict):
                item["readable"] = item.get("document_id") in readable
    return result


def mentioned_user_ids(db: Session, author, body: str, explicit: list[int] | None = None) -> list[int]:
    """Users mentioned with `@[Name](user:ID)` tokens or listed explicitly: only active
    members of the author's organization, never the author, in first-mention order."""
    if author.organization_id is None:
        return []
    candidates: list[int] = []
    for match in MENTION_TOKEN.finditer(body or ""):
        candidates.append(int(match.group(2)))
    candidates.extend(int(item) for item in (explicit or []))
    ordered = [item for item in dict.fromkeys(candidates) if item != author.id]
    if not ordered:
        return []
    allowed = set(db.scalars(select(User.id).where(
        User.id.in_(ordered),
        User.organization_id == author.organization_id,
        User.is_active.is_(True),
        User.is_deleted.is_(False),
    )).all())
    return [item for item in ordered if item in allowed]
