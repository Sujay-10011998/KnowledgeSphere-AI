"""Exact calculations over CSV/XLSX documents."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai.llm_provider import get_llm_provider, is_rate_limited, provider_error_detail
from app.api.deps import current_user
from app.core.database import get_db
from app.models.document import Document
from app.services import tabular_service
from app.services.knowledge_scope import authorized_documents_query

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/tabular", tags=["Tabular"])

MAX_DOCUMENTS = 20


class TabularQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    # Empty = the user's most recent spreadsheets.
    document_ids: list[int] = Field(default_factory=list, max_length=MAX_DOCUMENTS)
    workspace_id: int | None = None


def _readable_documents(db: Session, user, document_ids: list[int], workspace_id: int | None = None) -> list[Document]:
    query = authorized_documents_query(user, workspace_id, None)
    if document_ids:
        query = query.where(Document.id.in_(document_ids))
        documents = list(db.scalars(query).all())
        if len(documents) != len(set(document_ids)):
            raise HTTPException(status_code=404, detail="Document not found")
        return documents
    documents = list(db.scalars(query.order_by(Document.created_at.desc()).limit(500)).all())
    return [document for document in documents if tabular_service.is_tabular_document(document)][:MAX_DOCUMENTS]


@router.post("/ask")
def ask(payload: TabularQuestion, db: Session = Depends(get_db), user=Depends(current_user)):
    if payload.workspace_id is not None:
        from app.services.authorization_service import require_workspace_access

        require_workspace_access(db, user, payload.workspace_id)
    documents = _readable_documents(db, user, payload.document_ids, payload.workspace_id)
    if not any(tabular_service.is_tabular_document(document) for document in documents):
        raise HTTPException(status_code=422, detail="Choose at least one spreadsheet (CSV, TSV or Excel file).")
    try:
        result = tabular_service.ask(db, user, payload.question, documents, get_llm_provider)
    except tabular_service.TabularError as exc:
        db.commit()  # keep the usage of the calls that were made
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        logger.warning("Tabular question failed", exc_info=True)
        raise HTTPException(status_code=429 if is_rate_limited(exc) else 503, detail=provider_error_detail(exc)) from exc
    db.commit()
    return result


@router.get("/schema/{document_id}")
def schema(document_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    document = db.scalar(authorized_documents_query(user, None, None).where(Document.id == document_id))
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if not tabular_service.is_tabular_document(document):
        raise HTTPException(status_code=422, detail="This document is not a spreadsheet (CSV, TSV or Excel file).")
    try:
        return tabular_service.schema_for_document(document)
    except tabular_service.TabularError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

