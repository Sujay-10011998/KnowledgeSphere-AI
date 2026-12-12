"""Structured field extraction into tables, export to Excel."""
from __future__ import annotations

import re
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings.embedding_service import EmbeddingService
from app.ai.llm_provider import get_llm_provider
from app.api.deps import current_user
from app.core.database import get_db
from app.models.ai_outputs import Extraction
from app.models.audit_log import AuditLog
from app.models.document import Document
from app.services import extraction_service
from app.services.knowledge_scope import authorized_documents_query

router = APIRouter(prefix="/extractions", tags=["Extractions"])


class FieldSpec(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    type: Literal["text", "number", "date", "money", "list"] = "text"


class ExtractionCreate(BaseModel):
    name: str = Field(default="", max_length=200)
    fields: list[FieldSpec] = Field(default_factory=list, max_length=extraction_service.MAX_FIELDS)
    preset: str | None = None
    document_ids: list[int] = Field(min_length=1, max_length=extraction_service.MAX_DOCUMENTS)


def _owned(db: Session, user, extraction_id: int) -> Extraction:
    extraction = db.scalar(select(Extraction).where(Extraction.id == extraction_id, Extraction.user_id == user.id))
    if extraction is None or (user.organization_id is not None and extraction.organization_id not in (None, user.organization_id)):
        raise HTTPException(status_code=404, detail="Extraction not found")
    return extraction


@router.get("/presets")
def presets(user=Depends(current_user)):
    return [{"key": key, "label": value["label"], "fields": value["fields"]} for key, value in extraction_service.PRESETS.items()]


@router.post("", status_code=202)
@router.post("/", status_code=202, include_in_schema=False)
def create_extraction(payload: ExtractionCreate, db: Session = Depends(get_db), user=Depends(current_user)):
    fields = [item.model_dump() for item in payload.fields]
    if not fields and payload.preset:
        preset = extraction_service.PRESETS.get(payload.preset.lower())
        if preset is None:
            raise HTTPException(status_code=422, detail="Unknown preset")
        fields = preset["fields"]
    try:
        fields = extraction_service.normalize_fields(fields)
    except extraction_service.ExtractionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    document_ids = list(dict.fromkeys(payload.document_ids))
    documents = list(db.scalars(authorized_documents_query(user, None, None).where(Document.id.in_(document_ids))).all())
    if len(documents) != len(document_ids):
        raise HTTPException(status_code=404, detail="Document not found")
    pending = [document.filename for document in documents if document.status in {"queued", "processing"}]
    if pending:
        raise HTTPException(status_code=409, detail=f"Still processing: {', '.join(pending)}. Try again in a moment.")
    name = payload.name.strip() or (
        f"{extraction_service.PRESETS[payload.preset.lower()]['label']} fields" if payload.preset and payload.preset.lower() in extraction_service.PRESETS
        else ", ".join(item["name"] for item in fields[:3])
    )
    extraction = Extraction(
        organization_id=user.organization_id, user_id=user.id, name=name[:200], fields=fields,
        document_ids=document_ids, rows=[], status="running",
    )
    db.add(extraction)
    db.add(AuditLog(user_id=user.id, action="extraction_created", details={"documents": len(document_ids), "fields": len(fields)}))
    db.commit()
    db.refresh(extraction)
    extraction_service.start(db, extraction, user.id, get_llm_provider, EmbeddingService)
    db.refresh(extraction)
    return extraction_service.to_dict(extraction)


@router.get("")
@router.get("/", include_in_schema=False)
def list_extractions(limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db), user=Depends(current_user)):
    items = db.scalars(
        select(Extraction).where(Extraction.user_id == user.id).order_by(Extraction.created_at.desc(), Extraction.id.desc()).limit(limit)
    ).all()
    for item in items:
        extraction_service.mark_if_stale(db, item)
    return [extraction_service.to_dict(item, rows=False) for item in items]


@router.get("/{extraction_id}")
def get_extraction(extraction_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    extraction = _owned(db, user, extraction_id)
    extraction_service.mark_if_stale(db, extraction)
    return extraction_service.to_dict(extraction)


@router.delete("/{extraction_id}", status_code=204)
def delete_extraction(extraction_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    db.delete(_owned(db, user, extraction_id))
    db.commit()
    return Response(status_code=204)


@router.get("/{extraction_id}/export.xlsx")
def export_extraction(extraction_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    extraction = _owned(db, user, extraction_id)
    data = extraction_service.export_xlsx(extraction)
    filename = (re.sub(r"[^\w\- ]+", "", extraction.name).strip() or "extraction")[:80] + ".xlsx"
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=\"extraction.xlsx\"; filename*=UTF-8''{quote(filename)}"},
    )
