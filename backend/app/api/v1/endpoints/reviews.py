"""Answers flagged as wrong, and the admins' review queue."""
from datetime import datetime, timezone
import inspect
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.database import get_db
from app.models.chat import ChatMessage, ChatSession
from app.models.collaboration import AnswerFlag
from app.models.user import User
from app.services import notification_service
from app.services.collaboration_access import display_name, mark_readable, question_before, visible_message

router = APIRouter(prefix="/reviews", tags=["Reviews"])
logger = logging.getLogger(__name__)

Status = Literal["open", "resolved", "dismissed"]


class FlagCreate(BaseModel):
    message_id: int
    reason: str = Field(default="", max_length=2000)
    share_token: str | None = Field(default=None, max_length=64)


class FlagUpdate(BaseModel):
    status: Status
    note: str | None = Field(default=None, max_length=4000)


def _is_admin(user) -> bool:
    return user.role == "ADMIN"


def emit_webhook(event: str, organization_id: int | None, payload: dict, db: Session | None = None) -> None:
    """Emit a webhook event when the webhook service exists (it is optional)."""
    try:
        from app.services.webhook_service import emit_event  # type: ignore[attr-defined]
    except (ImportError, AttributeError):
        return
    try:
        values = {
            "db": db, "session": db, "organization_id": organization_id,
            "event": event, "event_type": event, "name": event,
            "payload": payload, "data": payload,
        }
        parameters = inspect.signature(emit_event).parameters
        kwargs = {name: values[name] for name in parameters if name in values}
        if not kwargs:
            emit_event(event, payload)
        else:
            emit_event(**kwargs)
    except Exception:
        logger.warning("Could not emit the %s webhook", event, exc_info=True)


def _flag_response(db: Session, viewer, flag: AnswerFlag, users: dict[int, User]) -> dict:
    message = db.get(ChatMessage, flag.message_id)
    session = db.get(ChatSession, message.session_id) if message is not None else None
    metadata = mark_readable(db, viewer, message.citation_metadata if message is not None else {})
    sources = metadata.get("sources") or []
    return {
        "id": flag.id,
        "status": flag.status,
        "reason": flag.reason,
        "created_at": flag.created_at,
        "resolved_at": flag.resolved_at,
        "resolution_note": flag.resolution_note,
        "reporter": {"id": flag.user_id, "name": display_name(users.get(flag.user_id)),
                     "email": users[flag.user_id].email if flag.user_id in users else None},
        "resolved_by": {"id": flag.resolved_by, "name": display_name(users.get(flag.resolved_by))} if flag.resolved_by else None,
        "message": {
            "id": flag.message_id,
            "session_id": message.session_id if message is not None else None,
            "session_title": session.title if session is not None else None,
            "share_token": session.share_token if session is not None else None,
            "question": question_before(db, message) if message is not None else "",
            "answer": message.content if message is not None else "",
            "sources": sources,
            "confidence": metadata.get("confidence"),
            "created_at": message.created_at if message is not None else None,
        },
    }


def _users(db: Session, flags: list[AnswerFlag]) -> dict[int, User]:
    ids = {flag.user_id for flag in flags} | {flag.resolved_by for flag in flags if flag.resolved_by}
    if not ids:
        return {}
    return {item.id: item for item in db.scalars(select(User).where(User.id.in_(ids))).all()}


def _visible_flags(user):
    query = select(AnswerFlag)
    if _is_admin(user) and user.organization_id is not None:
        return query.where(AnswerFlag.organization_id == user.organization_id)
    return query.where(AnswerFlag.user_id == user.id)


@router.post("/flags", status_code=201)
def flag_answer(payload: FlagCreate, response: Response, db: Session = Depends(get_db), user=Depends(current_user)):
    """Report an answer as wrong: by the asker, or a colleague viewing the shared chat."""
    message, session = visible_message(db, user, payload.message_id, payload.share_token)
    if message.role != "assistant":
        raise HTTPException(status_code=422, detail="Only answers can be flagged")
    existing = db.scalar(select(AnswerFlag).where(
        AnswerFlag.message_id == message.id,
        AnswerFlag.user_id == user.id,
        AnswerFlag.status == "open",
    ))
    if existing is not None:
        response.status_code = 200
        return _flag_response(db, user, existing, _users(db, [existing]))
    owner = db.get(User, session.user_id)
    organization_id = owner.organization_id if owner is not None else user.organization_id
    flag = AnswerFlag(
        organization_id=organization_id,
        message_id=message.id,
        user_id=user.id,
        reason=payload.reason.strip(),
        status="open",
    )
    db.add(flag)
    db.flush()
    question = question_before(db, message)
    if organization_id is not None:
        notification_service.notify_admins(
            db, organization_id, "answer_flagged",
            f"{display_name(user)} flagged an answer as wrong",
            (f"Question: {question[:160]}\n" if question else "") + (f"Reason: {flag.reason[:200]}" if flag.reason else ""),
            f"/admin/reviews?flag={flag.id}",
            exclude_user_ids={user.id},
            data={"flag_id": flag.id, "message_id": message.id},
        )
    db.commit()
    db.refresh(flag)
    emit_webhook("answer.flagged", organization_id, {
        "flag_id": flag.id,
        "message_id": message.id,
        "session_id": session.id,
        "question": question,
        "answer": message.content,
        "reason": flag.reason,
        "reported_by": user.id,
    }, db)
    return _flag_response(db, user, flag, _users(db, [flag]))


@router.get("/flags")
def list_flags(
    response: Response,
    status: Status | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200, description="Reason or answer text contains"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """Administrators: the organization's queue. Everyone else: the answers they flagged."""
    base = _visible_flags(user)
    counts = dict(db.execute(
        select(AnswerFlag.status, func.count(AnswerFlag.id))
        .where(AnswerFlag.id.in_(base.with_only_columns(AnswerFlag.id)))
        .group_by(AnswerFlag.status)
    ).all())
    query = base
    if status:
        query = query.where(AnswerFlag.status == status)
    if q and q.strip():
        term = f"%{q.strip()}%"
        query = query.where(
            AnswerFlag.reason.ilike(term)
            | AnswerFlag.message_id.in_(select(ChatMessage.id).where(ChatMessage.content.ilike(term)))
        )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    response.headers["X-Total-Count"] = str(total)
    flags = list(db.scalars(query.order_by(AnswerFlag.created_at.desc(), AnswerFlag.id.desc()).offset(offset).limit(limit)).all())
    users = _users(db, flags)
    return {
        "items": [_flag_response(db, user, flag, users) for flag in flags],
        "total": total,
        "counts": {name: counts.get(name, 0) for name in ("open", "resolved", "dismissed")},
        "is_admin_view": _is_admin(user) and user.organization_id is not None,
    }


def _flag(db: Session, user, flag_id: int) -> AnswerFlag:
    flag = db.scalar(_visible_flags(user).where(AnswerFlag.id == flag_id))
    if flag is None:
        raise HTTPException(status_code=404, detail="Flag not found")
    return flag


@router.get("/flags/{flag_id}")
def get_flag(flag_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    flag = _flag(db, user, flag_id)
    return _flag_response(db, user, flag, _users(db, [flag]))


@router.patch("/flags/{flag_id}")
def review_flag(flag_id: int, payload: FlagUpdate, db: Session = Depends(get_db), user=Depends(current_user)):
    """Resolve, dismiss or reopen a flag (administrators); the reporter is told."""
    if not _is_admin(user) or user.organization_id is None:
        raise HTTPException(status_code=403, detail="Administrator role required")
    flag = _flag(db, user, flag_id)
    note = (payload.note or "").strip() or None
    flag.status = payload.status
    flag.resolution_note = note
    if payload.status == "open":
        flag.resolved_by = None
        flag.resolved_at = None
    else:
        flag.resolved_by = user.id
        flag.resolved_at = datetime.now(timezone.utc)
        reporter = db.get(User, flag.user_id)
        if reporter is not None and reporter.id != user.id:
            message = db.get(ChatMessage, flag.message_id)
            session = db.get(ChatSession, message.session_id) if message is not None else None
            if session is not None and session.share_token and session.user_id != reporter.id:
                link = f"/shared/{session.share_token}#message-{flag.message_id}"
            elif session is not None:
                link = f"/chat?session={session.id}"
            else:
                link = None
            verb = "resolved" if payload.status == "resolved" else "dismissed"
            notification_service.notify(
                db, reporter, "flag_reviewed",
                f"{display_name(user)} {verb} the answer you flagged",
                note or ("The answer was corrected." if verb == "resolved" else "The answer was reviewed and left as it is."),
                link,
                {"flag_id": flag.id, "status": payload.status},
            )
    db.commit()
    db.refresh(flag)
    return _flag_response(db, user, flag, _users(db, [flag]))
