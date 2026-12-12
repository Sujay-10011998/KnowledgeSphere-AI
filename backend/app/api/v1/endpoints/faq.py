"""Approved answers pinned to a knowledge base (or the whole organization).

Who manages them: organization administrators and managers (the roles that manage
knowledge bases), the person who pinned an entry, and the creator of the entry's
knowledge base. Without an organization, users manage their own entries.
Every member can list the entries that apply to them.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.database import get_db
from app.models.audit_log import AuditLog
from app.models.chat import ChatMessage, ChatSession
from app.models.collaboration import FaqEntry
from app.models.knowledge_base import KnowledgeBase
from app.models.user import User
from app.services import faq_service
from app.services.collaboration_access import display_name, question_before, same_organization, visible_message

router = APIRouter(prefix="/faq", tags=["FAQ"])

SOURCE_KEYS = ("index", "document_id", "filename", "page_number", "chunk_index", "excerpt", "relevance", "cited")


class FaqCreate(BaseModel):
    message_id: int
    knowledge_base_id: int | None = None
    question: str | None = Field(default=None, max_length=2000)
    answer: str | None = Field(default=None, max_length=20000)
    share_token: str | None = Field(default=None, max_length=64)


class FaqUpdate(BaseModel):
    question: str | None = Field(default=None, min_length=1, max_length=2000)
    answer: str | None = Field(default=None, min_length=1, max_length=20000)
    is_active: bool | None = None
    knowledge_base_id: int | None = None
    clear_knowledge_base: bool = False  # make the entry organization-wide


def _is_manager(user) -> bool:
    return user.role in {"ADMIN", "MANAGER"}


def _knowledge_base(db: Session, user, knowledge_base_id: int | None) -> KnowledgeBase | None:
    if knowledge_base_id is None:
        return None
    if knowledge_base_id not in faq_service.visible_knowledge_base_ids(db, user):
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    return db.get(KnowledgeBase, knowledge_base_id)


def _can_pin(user, knowledge_base: KnowledgeBase | None) -> bool:
    if user.organization_id is None:
        return True
    if _is_manager(user):
        return True
    return knowledge_base is not None and knowledge_base.created_by == user.id


def can_manage(db: Session, user, entry: FaqEntry) -> bool:
    if user.organization_id is None:
        return entry.organization_id is None and entry.created_by == user.id
    if entry.organization_id != user.organization_id:
        return False
    if _is_manager(user) or entry.created_by == user.id:
        return True
    if entry.knowledge_base_id is not None:
        knowledge_base = db.get(KnowledgeBase, entry.knowledge_base_id)
        return knowledge_base is not None and knowledge_base.created_by == user.id
    return False


def _pinnable_message(db: Session, user, message_id: int, share_token: str | None) -> ChatMessage:
    """The asker, a colleague viewing the shared chat, or an administrator of the asker's organization."""
    try:
        message, _session = visible_message(db, user, message_id, share_token)
    except HTTPException:
        message = db.get(ChatMessage, message_id)
        session = db.get(ChatSession, message.session_id) if message is not None else None
        owner = db.get(User, session.user_id) if session is not None else None
        if message is None or owner is None or not (user.role == "ADMIN" and same_organization(user, owner)):
            raise
    if message.role != "assistant":
        raise HTTPException(status_code=422, detail="Only answers can be pinned")
    return message


def _sources(metadata: dict | None) -> list[dict]:
    sources = [item for item in (metadata or {}).get("sources") or [] if isinstance(item, dict)]
    cited = [item for item in sources if item.get("cited")] or sources
    return [{key: item.get(key) for key in SOURCE_KEYS} for item in cited]


def _response(db: Session, user, entry: FaqEntry, names: dict[int, str] | None = None, kb_names: dict[int, str] | None = None) -> dict:
    if names is None:
        creator = db.get(User, entry.created_by)
        names = {entry.created_by: display_name(creator)}
    if kb_names is None:
        knowledge_base = db.get(KnowledgeBase, entry.knowledge_base_id) if entry.knowledge_base_id else None
        kb_names = {knowledge_base.id: knowledge_base.name} if knowledge_base is not None else {}
    return {
        "id": entry.id,
        "question": entry.question,
        "answer": entry.answer,
        "sources": entry.sources or [],
        "knowledge_base_id": entry.knowledge_base_id,
        "knowledge_base_name": kb_names.get(entry.knowledge_base_id) if entry.knowledge_base_id else None,
        "message_id": entry.message_id,
        "is_active": entry.is_active,
        "use_count": entry.use_count or 0,
        "has_embedding": bool(entry.embedding_json),
        "created_by": {"id": entry.created_by, "name": names.get(entry.created_by, "Former member")},
        "created_at": entry.created_at,
        "can_manage": can_manage(db, user, entry),
    }


@router.post("/", status_code=201)
def pin_answer(payload: FaqCreate, db: Session = Depends(get_db), user=Depends(current_user)):
    message = _pinnable_message(db, user, payload.message_id, payload.share_token)
    knowledge_base = _knowledge_base(db, user, payload.knowledge_base_id)
    if not _can_pin(user, knowledge_base):
        raise HTTPException(
            status_code=403,
            detail="Only administrators, managers and the knowledge base's owner can approve answers",
        )
    question = (payload.question or "").strip() or question_before(db, message).strip()
    answer = (payload.answer or "").strip() or message.content.strip()
    if not question:
        raise HTTPException(status_code=422, detail="Give the question this answer replies to")
    if not answer:
        raise HTTPException(status_code=422, detail="The answer is empty")
    entry = FaqEntry(
        organization_id=user.organization_id,
        knowledge_base_id=knowledge_base.id if knowledge_base is not None else None,
        created_by=user.id,
        message_id=message.id,
        question=question,
        answer=answer,
        sources=_sources(message.citation_metadata),
        embedding_json=faq_service.embed_question(question),
        is_active=True,
        use_count=0,
    )
    db.add(entry)
    db.flush()
    db.add(AuditLog(user_id=user.id, action="faq_pinned", details={"faq_id": entry.id, "message_id": message.id}))
    db.commit()
    db.refresh(entry)
    return _response(db, user, entry)


@router.get("/")
def list_entries(
    response: Response,
    knowledge_base_id: int | None = Query(default=None),
    include_inactive: bool = Query(default=True),
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    query = faq_service.scoped_entries_query(db, user, None, active_only=not include_inactive)
    if knowledge_base_id is not None:
        query = query.where(FaqEntry.knowledge_base_id == knowledge_base_id)
    if q and q.strip():
        term = f"%{q.strip()}%"
        query = query.where(or_(FaqEntry.question.ilike(term), FaqEntry.answer.ilike(term)))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    response.headers["X-Total-Count"] = str(total)
    entries = list(db.scalars(query.order_by(FaqEntry.created_at.desc(), FaqEntry.id.desc()).offset(offset).limit(limit)).all())
    creators = {item.id: display_name(item) for item in db.scalars(
        select(User).where(User.id.in_({entry.created_by for entry in entries} or {-1}))
    ).all()}
    kb_ids = {entry.knowledge_base_id for entry in entries if entry.knowledge_base_id}
    kb_names = {item.id: item.name for item in db.scalars(select(KnowledgeBase).where(KnowledgeBase.id.in_(kb_ids or {-1}))).all()}
    return [_response(db, user, entry, creators, kb_names) for entry in entries]


def _entry(db: Session, user, entry_id: int) -> FaqEntry:
    entry = db.scalar(faq_service.scoped_entries_query(db, user, None, active_only=False).where(FaqEntry.id == entry_id))
    if entry is None:
        raise HTTPException(status_code=404, detail="FAQ entry not found")
    return entry


@router.get("/{entry_id}")
def get_entry(entry_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    return _response(db, user, _entry(db, user, entry_id))


@router.patch("/{entry_id}")
def update_entry(entry_id: int, payload: FaqUpdate, db: Session = Depends(get_db), user=Depends(current_user)):
    entry = _entry(db, user, entry_id)
    if not can_manage(db, user, entry):
        raise HTTPException(status_code=403, detail="You can't change this FAQ entry")
    updates = payload.model_dump(exclude_unset=True)
    if updates.get("question") is not None:
        question = updates["question"].strip()
        if not question:
            raise HTTPException(status_code=422, detail="The question cannot be empty")
        if question != entry.question:
            entry.question = question
            entry.embedding_json = faq_service.embed_question(question)
    if updates.get("answer") is not None:
        answer = updates["answer"].strip()
        if not answer:
            raise HTTPException(status_code=422, detail="The answer cannot be empty")
        entry.answer = answer
    if updates.get("is_active") is not None:
        entry.is_active = bool(updates["is_active"])
    if payload.clear_knowledge_base:
        if user.organization_id is not None and not _is_manager(user):
            raise HTTPException(status_code=403, detail="Only administrators and managers can make an answer organization-wide")
        entry.knowledge_base_id = None
    elif updates.get("knowledge_base_id") is not None:
        knowledge_base = _knowledge_base(db, user, updates["knowledge_base_id"])
        if not _can_pin(user, knowledge_base):
            raise HTTPException(status_code=403, detail="You can't move answers to this knowledge base")
        entry.knowledge_base_id = knowledge_base.id
    db.commit()
    db.refresh(entry)
    return _response(db, user, entry)


@router.delete("/{entry_id}", status_code=204)
def delete_entry(entry_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    entry = _entry(db, user, entry_id)
    if not can_manage(db, user, entry):
        raise HTTPException(status_code=403, detail="You can't delete this FAQ entry")
    db.add(AuditLog(user_id=user.id, action="faq_deleted", details={"faq_id": entry.id}))
    db.delete(entry)
    db.commit()
