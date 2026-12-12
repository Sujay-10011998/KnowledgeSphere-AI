"""Write a document from your documents; export DOCX/PDF."""
from __future__ import annotations

import logging
import re
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings.embedding_service import EmbeddingService
from app.ai.llm_provider import get_llm_provider, is_rate_limited, provider_error_detail
from app.api.deps import current_user
from app.core.database import get_db
from app.models.ai_outputs import Draft
from app.models.audit_log import AuditLog
from app.models.knowledge_base import KnowledgeBase
from app.services import draft_service
from app.services.authorization_service import require_workspace_access
from app.services.knowledge_scope import load_knowledge_scope

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/drafts", tags=["Drafts"])

Length = Literal["short", "medium", "long"]
Tone = Literal["neutral", "formal", "friendly", "concise", "persuasive", "technical"]


class DraftCreate(BaseModel):
    title: str = Field(default="", max_length=300)
    instructions: str = Field(min_length=3, max_length=4000)
    document_ids: list[int] = Field(default_factory=list, max_length=50)
    knowledge_base_id: int | None = None
    workspace_id: int | None = None
    length: Length = "medium"
    tone: Tone = "neutral"


class DraftRegenerate(BaseModel):
    instructions: str | None = Field(default=None, min_length=3, max_length=4000)
    length: Length = "medium"
    tone: Tone = "neutral"


class DraftUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    content: str | None = Field(default=None, max_length=200_000)


def _knowledge_base(db: Session, user, knowledge_base_id: int | None) -> KnowledgeBase | None:
    if knowledge_base_id is None:
        return None
    knowledge_base = db.scalar(select(KnowledgeBase).where(
        KnowledgeBase.id == knowledge_base_id,
        (KnowledgeBase.organization_id == user.organization_id)
        if user.organization_id is not None
        else (KnowledgeBase.created_by == user.id),
    ))
    if not knowledge_base:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    if knowledge_base.workspace_id is not None:
        require_workspace_access(db, user, knowledge_base.workspace_id)
    return knowledge_base


def _owned(db: Session, user, draft_id: int) -> Draft:
    draft = db.scalar(select(Draft).where(Draft.id == draft_id, Draft.user_id == user.id))
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found")
    return draft


def _generate(db: Session, user, title: str, instructions: str, document_ids: list[int],
              knowledge_base: KnowledgeBase | None, workspace_id: int | None, length: str, tone: str, strict: bool = True):
    scope = load_knowledge_scope(db, user, workspace_id, knowledge_base, document_ids=document_ids or None)
    if document_ids:
        found = {document.id for document in scope.documents}
        if not strict:
            document_ids = [document_id for document_id in document_ids if document_id in found]
        elif any(document_id not in found for document_id in document_ids):
            raise HTTPException(status_code=404, detail="Document not found")
    if not scope.chunks:
        raise HTTPException(status_code=422, detail="No readable document text in the chosen scope. Upload or choose documents first.")
    sources = draft_service.select_sources(
        db, f"{title}\n{instructions}", scope.chunks, scope.filenames, length, document_ids or None, EmbeddingService,
    )
    if not sources:
        raise HTTPException(status_code=422, detail="No passage in your documents is relevant to these instructions.")
    provider = get_llm_provider()
    try:
        content, sources = draft_service.write(db, user, provider, title, instructions, sources, length, tone)
    except draft_service.DraftError as exc:
        db.commit()
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("Draft generation failed", exc_info=True)
        db.commit()  # keep usage records
        raise HTTPException(status_code=429 if is_rate_limited(exc) else 503, detail=provider_error_detail(exc)) from exc
    used_documents = list(dict.fromkeys(source.document_id for source in sources))
    return content, [source.to_dict() for source in sources], document_ids or used_documents


@router.post("", status_code=201)
@router.post("/", status_code=201, include_in_schema=False)
def create_draft(payload: DraftCreate, db: Session = Depends(get_db), user=Depends(current_user)):
    if payload.workspace_id is not None:
        require_workspace_access(db, user, payload.workspace_id)
    knowledge_base = _knowledge_base(db, user, payload.knowledge_base_id)
    title = payload.title.strip() or draft_service.default_title(payload.instructions)
    document_ids = list(dict.fromkeys(payload.document_ids))
    content, sources, used = _generate(
        db, user, title, payload.instructions.strip(), document_ids, knowledge_base, payload.workspace_id, payload.length, payload.tone,
    )
    draft = Draft(
        organization_id=user.organization_id, user_id=user.id, title=title[:300], instructions=payload.instructions.strip(),
        content=content, sources=sources, document_ids=used,
    )
    db.add(draft)
    db.add(AuditLog(user_id=user.id, action="draft_created", details={"documents": len(used), "length": payload.length}))
    db.commit()
    db.refresh(draft)
    return draft_service.to_dict(draft)


@router.get("")
@router.get("/", include_in_schema=False)
def list_drafts(limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db), user=Depends(current_user)):
    drafts = db.scalars(
        select(Draft).where(Draft.user_id == user.id).order_by(Draft.created_at.desc(), Draft.id.desc()).limit(limit)
    ).all()
    return [draft_service.to_dict(draft, full=False) for draft in drafts]


@router.get("/{draft_id}")
def get_draft(draft_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    return draft_service.to_dict(_owned(db, user, draft_id))


@router.patch("/{draft_id}")
def update_draft(draft_id: int, payload: DraftUpdate, db: Session = Depends(get_db), user=Depends(current_user)):
    draft = _owned(db, user, draft_id)
    if payload.title is not None:
        draft.title = payload.title.strip()
    if payload.content is not None:
        draft.content = payload.content
        draft.sources = draft_service.mark_cited(payload.content, draft.sources or [])
    db.commit()
    db.refresh(draft)
    return draft_service.to_dict(draft)


@router.post("/{draft_id}/regenerate")
def regenerate_draft(draft_id: int, payload: DraftRegenerate, db: Session = Depends(get_db), user=Depends(current_user)):
    """Write the draft again from the same documents (replaces its content)."""
    draft = _owned(db, user, draft_id)
    instructions = (payload.instructions or draft.instructions).strip()
    content, sources, used = _generate(
        db, user, draft.title, instructions, list(draft.document_ids or []), None, None, payload.length, payload.tone, strict=False,
    )
    draft.instructions = instructions
    draft.content = content
    draft.sources = sources
    draft.document_ids = used
    db.commit()
    db.refresh(draft)
    return draft_service.to_dict(draft)


@router.delete("/{draft_id}", status_code=204)
def delete_draft(draft_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    db.delete(_owned(db, user, draft_id))
    db.commit()
    return Response(status_code=204)


def _download(draft: Draft, data: bytes, extension: str, media_type: str) -> Response:
    name = (re.sub(r"[^\w\- ]+", "", draft.title).strip() or "draft")[:80] + f".{extension}"
    return Response(content=data, media_type=media_type, headers={
        "Content-Disposition": f"attachment; filename=\"draft.{extension}\"; filename*=UTF-8''{quote(name)}",
    })


@router.get("/{draft_id}/export.docx")
def export_docx(draft_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    draft = _owned(db, user, draft_id)
    return _download(draft, draft_service.export_docx(draft), "docx",
                     "application/vnd.openxmlformats-officedocument.wordprocessingml.document")


@router.get("/{draft_id}/export.pdf")
def export_pdf(draft_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    draft = _owned(db, user, draft_id)
    return _download(draft, draft_service.export_pdf(draft), "pdf", "application/pdf")
