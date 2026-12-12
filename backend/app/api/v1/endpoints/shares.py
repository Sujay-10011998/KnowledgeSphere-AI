"""Read-only chat links for colleagues."""
from datetime import datetime, timezone
import secrets

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.database import get_db
from app.models.audit_log import AuditLog
from app.models.chat import ChatMessage, ChatSession
from app.models.user import User
from app.services.collaboration_access import (
    cited_document_ids, can_view_shared_session, display_name, mark_readable, readable_document_ids,
)

router = APIRouter(prefix="/shared-chats", tags=["Shared chats"])


def _owned_session(db: Session, user, session_id: int) -> ChatSession:
    session = db.scalar(select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user.id))
    if session is None:
        raise HTTPException(status_code=404, detail="Chat session not found")
    return session


def _share_info(session: ChatSession) -> dict:
    return {
        "session_id": session.id,
        "token": session.share_token,
        "path": f"/shared/{session.share_token}" if session.share_token else None,
        "shared_at": session.shared_at,
    }


@router.get("/sessions/{session_id}")
def get_share(session_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    """Whether the owner's chat currently has a share link."""
    return _share_info(_owned_session(db, user, session_id))


@router.post("/{session_id}")
def create_share(session_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    """Create (or return the existing) read-only link to one of the user's chats."""
    session = _owned_session(db, user, session_id)
    if user.organization_id is None:
        raise HTTPException(status_code=400, detail="Join or create an organization to share chats with colleagues")
    if not session.share_token:
        session.share_token = secrets.token_urlsafe(24)
        session.shared_at = datetime.now(timezone.utc)
        db.add(AuditLog(user_id=user.id, action="chat_shared", details={"session_id": session.id}))
        db.commit()
        db.refresh(session)
    return _share_info(session)


@router.delete("/{session_id}", status_code=204)
def revoke_share(session_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    session = _owned_session(db, user, session_id)
    if session.share_token:
        session.share_token = None
        session.shared_at = None
        db.add(AuditLog(user_id=user.id, action="chat_share_revoked", details={"session_id": session.id}))
        db.commit()


@router.get("/{token}")
def get_shared_chat(token: str, db: Session = Depends(get_db), user=Depends(current_user)):
    """The shared conversation, for the owner and signed-in members of the owner's organization."""
    session = db.scalar(select(ChatSession).where(ChatSession.share_token == token)) if token else None
    if session is None or not can_view_shared_session(db, user, session, token):
        raise HTTPException(status_code=404, detail="This shared chat does not exist or is no longer shared")
    owner = db.get(User, session.user_id)
    messages = db.scalars(select(ChatMessage).where(ChatMessage.session_id == session.id).order_by(ChatMessage.id)).all()
    all_ids: set[int] = set()
    for item in messages:
        all_ids |= cited_document_ids(item.citation_metadata or {})
    readable = readable_document_ids(db, user, all_ids)
    return {
        "token": session.share_token,
        "session_id": session.id,
        "title": session.title,
        "owner": {"id": owner.id if owner else None, "name": display_name(owner)},
        "is_owner": session.user_id == user.id,
        "shared_at": session.shared_at,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
        "messages": [
            {
                "id": item.id,
                "role": item.role,
                "content": item.content,
                "citations": mark_readable(db, user, item.citation_metadata, readable),
                "model": item.model,
                "created_at": item.created_at,
            }
            for item in messages
        ],
    }
