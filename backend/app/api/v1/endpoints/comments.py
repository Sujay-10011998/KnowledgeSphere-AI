"""Comments with @mentions on documents and answers."""
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.api.v1.endpoints.documents import readable_document
from app.core.database import get_db
from app.models.collaboration import Comment
from app.models.chat import ChatMessage, ChatSession
from app.models.document import Document
from app.models.user import User
from app.services import notification_service
from app.services.collaboration_access import (
    MENTION_TOKEN, display_name, mentioned_user_ids, readable_document_ids, visible_message,
)

router = APIRouter(prefix="/comments", tags=["Comments"])

TargetType = Literal["document", "message"]


class CommentCreate(BaseModel):
    target_type: TargetType
    target_id: int
    body: str = Field(min_length=1, max_length=5000)
    mentions: list[int] = Field(default_factory=list, max_length=50)
    share_token: str | None = Field(default=None, max_length=64)


class CommentUpdate(BaseModel):
    body: str = Field(min_length=1, max_length=5000)
    mentions: list[int] = Field(default_factory=list, max_length=50)


class Target:
    def __init__(self, kind: str, target_id: int, organization_id: int | None, link: str, label: str,
                 document: Document | None = None, shared: bool = True):
        self.kind = kind
        self.id = target_id
        self.organization_id = organization_id
        self.link = link
        self.label = label
        self.document = document
        self.shared = shared


def _target(db: Session, user, kind: str, target_id: int, share_token: str | None) -> Target:
    """The comment target, or 404 when the user may not see it."""
    if kind == "document":
        try:
            document = readable_document(db, user, target_id)
        except HTTPException as exc:
            # A document in a workspace the user isn't in: as good as missing.
            raise HTTPException(status_code=404, detail="Document not found") from exc
        return Target(kind, document.id, document.organization_id, f"/documents/{document.id}", document.filename, document)
    message, session = visible_message(db, user, target_id, share_token)
    owner = db.get(User, session.user_id)
    if session.share_token:
        link = f"/shared/{session.share_token}#message-{message.id}"
    else:
        link = f"/chat?session={session.id}"
    return Target(kind, message.id, owner.organization_id if owner else None, link,
                  f"an answer in “{session.title}”", shared=bool(session.share_token))


def _notify_mentions(db: Session, user, target: Target, comment: Comment, user_ids: list[int]) -> list[int]:
    if not user_ids:
        return []
    if target.kind == "document":
        # Only colleagues who can open the document hear about it.
        allowed = []
        for candidate in db.scalars(select(User).where(User.id.in_(user_ids))).all():
            if readable_document_ids(db, candidate, {target.id}):
                allowed.append(candidate.id)
        user_ids = [item for item in user_ids if item in allowed]
    preview = MENTION_TOKEN.sub(lambda match: f"@{match.group(1)}", comment.body)
    return notification_service.notify_mentions(
        db, user, user_ids,
        f"{display_name(user)} mentioned you on {target.label}",
        preview[:280],
        target.link,
        {"comment_id": comment.id, "target_type": target.kind, "target_id": target.id},
    )


def _response(comment: Comment, users: dict[int, User], viewer) -> dict:
    author = users.get(comment.user_id)
    return {
        "id": comment.id,
        "target_type": comment.target_type,
        "target_id": comment.target_id,
        "body": comment.body,
        "mentions": [
            {"id": item, "name": display_name(users.get(item))} for item in (comment.mentions or [])
        ],
        "author": {
            "id": comment.user_id,
            "name": display_name(author),
        },
        "created_at": comment.created_at,
        "updated_at": comment.updated_at,
        "can_edit": comment.user_id == viewer.id,
        "can_delete": comment.user_id == viewer.id or _is_org_admin(viewer, comment),
    }


def _is_org_admin(user, comment: Comment) -> bool:
    return user.role == "ADMIN" and (comment.organization_id is None or comment.organization_id == user.organization_id)


def _users_for(db: Session, comments: list[Comment]) -> dict[int, User]:
    ids: set[int] = set()
    for comment in comments:
        ids.add(comment.user_id)
        ids.update(comment.mentions or [])
    if not ids:
        return {}
    return {item.id: item for item in db.scalars(select(User).where(User.id.in_(ids))).all()}


@router.get("/mentionable")
def mentionable(
    q: str = Query(default="", max_length=100),
    limit: int = Query(default=8, ge=1, le=25),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """Colleagues (same organization) for the @-mention autocomplete."""
    if user.organization_id is None:
        return []
    query = select(User).where(
        User.organization_id == user.organization_id,
        User.is_active.is_(True),
        User.is_deleted.is_(False),
        User.id != user.id,
    )
    term = q.strip().lower()
    if term:
        like = f"%{term}%"
        query = query.where(or_(func.lower(User.full_name).like(like), func.lower(User.email).like(like)))
    users = db.scalars(query.order_by(func.lower(User.full_name), User.email).limit(limit)).all()
    return [{"id": item.id, "name": display_name(item), "email": item.email} for item in users]


@router.get("/")
def list_comments(
    target_type: TargetType,
    target_id: int,
    share_token: str | None = Query(default=None, max_length=64),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    target = _target(db, user, target_type, target_id, share_token)
    comments = list(db.scalars(select(Comment).where(
        Comment.target_type == target.kind,
        Comment.target_id == target.id,
    ).order_by(Comment.created_at, Comment.id)).all())
    users = _users_for(db, comments)
    return [_response(item, users, user) for item in comments]


@router.post("/", status_code=201)
def create_comment(payload: CommentCreate, db: Session = Depends(get_db), user=Depends(current_user)):
    target = _target(db, user, payload.target_type, payload.target_id, payload.share_token)
    body = payload.body.strip()
    if not body:
        raise HTTPException(status_code=422, detail="Write a comment first")
    mentions = mentioned_user_ids(db, user, body, payload.mentions)
    if mentions and target.kind == "message" and not target.shared:
        raise HTTPException(status_code=400, detail="Share this chat before mentioning colleagues: they can't see it yet")
    comment = Comment(
        organization_id=target.organization_id,
        user_id=user.id,
        target_type=target.kind,
        target_id=target.id,
        body=body,
        mentions=mentions,
    )
    db.add(comment)
    db.flush()
    _notify_mentions(db, user, target, comment, mentions)
    db.commit()
    db.refresh(comment)
    return _response(comment, _users_for(db, [comment]), user)


def _own_comment(db: Session, user, comment_id: int) -> Comment:
    comment = db.get(Comment, comment_id)
    if comment is None:
        raise HTTPException(status_code=404, detail="Comment not found")
    if comment.user_id != user.id and not (
        user.role == "ADMIN" and comment.organization_id is not None and comment.organization_id == user.organization_id
    ):
        raise HTTPException(status_code=404, detail="Comment not found")
    return comment


@router.patch("/{comment_id}")
def update_comment(comment_id: int, payload: CommentUpdate, db: Session = Depends(get_db), user=Depends(current_user)):
    comment = _own_comment(db, user, comment_id)
    if comment.user_id != user.id:
        raise HTTPException(status_code=403, detail="Only the author can edit a comment")
    body = payload.body.strip()
    if not body:
        raise HTTPException(status_code=422, detail="A comment cannot be empty")
    target = _target_for_existing(db, user, comment)
    mentions = mentioned_user_ids(db, user, body, payload.mentions)
    if mentions and target is not None and target.kind == "message" and not target.shared:
        raise HTTPException(status_code=400, detail="Share this chat before mentioning colleagues: they can't see it yet")
    added = [item for item in mentions if item not in set(comment.mentions or [])]
    comment.body = body
    comment.mentions = mentions
    comment.updated_at = datetime.now(timezone.utc)
    if target is not None:
        _notify_mentions(db, user, target, comment, added)
    db.commit()
    db.refresh(comment)
    return _response(comment, _users_for(db, [comment]), user)


def _target_for_existing(db: Session, user, comment: Comment) -> Target | None:
    """The target of an existing comment, without re-checking access by share token."""
    try:
        if comment.target_type == "message":
            message = db.get(ChatMessage, comment.target_id)
            session = db.get(ChatSession, message.session_id) if message is not None else None
            if session is None:
                return None
            return _target(db, user, "message", comment.target_id, session.share_token)
        return _target(db, user, comment.target_type, comment.target_id, None)
    except HTTPException:
        return None


@router.delete("/{comment_id}", status_code=204)
def delete_comment(comment_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    comment = _own_comment(db, user, comment_id)
    db.delete(comment)
    db.commit()

