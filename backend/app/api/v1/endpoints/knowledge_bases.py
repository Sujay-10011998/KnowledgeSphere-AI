import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.database import get_db
from app.models.audit_log import AuditLog
from app.models.document import Document
from app.models.knowledge_base import KnowledgeBase, knowledge_base_documents
from app.models.workspace import Workspace, WorkspaceMember
from app.services.authorization_service import require_workspace_access

router = APIRouter(prefix="/knowledge-bases", tags=["Knowledge Bases"])


class KnowledgeBaseCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    description: str = Field(default="", max_length=5000)
    workspace_id: int | None = None


class KnowledgeBaseUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=5000)


def _scope(query, user):
    if user.organization_id is not None:
        query = query.where(KnowledgeBase.organization_id == user.organization_id)
        if user.role != "ADMIN":
            query = query.where(
                (KnowledgeBase.workspace_id.is_(None))
                | KnowledgeBase.workspace_id.in_(
                    select(WorkspaceMember.workspace_id).where(
                        WorkspaceMember.user_id == user.id
                    )
                )
            )
        return query
    return query.where(KnowledgeBase.created_by == user.id)


def _require_manager(user):
    if user.organization_id is not None and user.role not in {"ADMIN", "MANAGER"}:
        raise HTTPException(status_code=403, detail="Manager or administrator role required")


def _get_kb(db: Session, user, knowledge_base_id: int) -> KnowledgeBase:
    knowledge_base = db.scalar(_scope(
        select(KnowledgeBase).where(KnowledgeBase.id == knowledge_base_id),
        user,
    ))
    if not knowledge_base:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    return knowledge_base


@router.get("/")
def list_knowledge_bases(db: Session = Depends(get_db), user=Depends(current_user)):
    # One grouped COUNT instead of one query per knowledge base: with a remote
    # database every extra query is a full network round trip.
    document_counts = (
        select(
            knowledge_base_documents.c.knowledge_base_id.label("kb_id"),
            func.count().label("document_count"),
        )
        .group_by(knowledge_base_documents.c.knowledge_base_id)
        .subquery()
    )
    rows = db.execute(_scope(
        select(KnowledgeBase, document_counts.c.document_count)
        .outerjoin(document_counts, document_counts.c.kb_id == KnowledgeBase.id)
        .order_by(KnowledgeBase.updated_at.desc()),
        user,
    )).all()
    return [
        {
            "id": item.id,
            "name": item.name,
            "slug": item.slug,
            "description": item.description,
            "workspace_id": item.workspace_id,
            "document_count": document_count or 0,
            "created_at": item.created_at,
            "updated_at": item.updated_at,
        }
        for item, document_count in rows
    ]


@router.post("/", status_code=201)
def create_knowledge_base(
    payload: KnowledgeBaseCreate,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    _require_manager(user)
    if payload.workspace_id is not None:
        require_workspace_access(db, user, payload.workspace_id)
    slug = re.sub(r"[^a-z0-9]+", "-", payload.name.lower()).strip("-")
    existing = db.scalar(_scope(
        select(KnowledgeBase).where(KnowledgeBase.slug == slug),
        user,
    ))
    if existing:
        raise HTTPException(status_code=409, detail="A knowledge base with this name already exists")
    item = KnowledgeBase(
        organization_id=user.organization_id,
        workspace_id=payload.workspace_id,
        created_by=user.id,
        name=payload.name.strip(),
        slug=slug,
        description=payload.description.strip(),
    )
    db.add(item)
    db.flush()
    db.add(AuditLog(
        user_id=user.id,
        action="knowledge_base_created",
        details={"knowledge_base_id": item.id},
    ))
    db.commit()
    db.refresh(item)
    return {
        "id": item.id,
        "name": item.name,
        "slug": item.slug,
        "description": item.description,
        "workspace_id": item.workspace_id,
        "document_count": 0,
    }


@router.get("/{knowledge_base_id}")
def get_knowledge_base(
    knowledge_base_id: int,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    item = _get_kb(db, user, knowledge_base_id)
    documents = db.execute(
        select(Document.id, Document.filename, Document.status, Document.size_bytes)
        .join(
            knowledge_base_documents,
            knowledge_base_documents.c.document_id == Document.id,
        )
        .where(
            knowledge_base_documents.c.knowledge_base_id == item.id,
            Document.is_deleted.is_(False),
        )
        .order_by(Document.filename)
    ).all()
    return {
        "id": item.id,
        "name": item.name,
        "slug": item.slug,
        "description": item.description,
        "workspace_id": item.workspace_id,
        "documents": [
            {"id": row.id, "filename": row.filename, "status": row.status, "size_bytes": row.size_bytes}
            for row in documents
        ],
    }


@router.patch("/{knowledge_base_id}")
def update_knowledge_base(
    knowledge_base_id: int,
    payload: KnowledgeBaseUpdate,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    _require_manager(user)
    item = _get_kb(db, user, knowledge_base_id)
    updates = payload.model_dump(exclude_unset=True)
    if "name" in updates:
        item.name = updates["name"].strip()
        item.slug = re.sub(r"[^a-z0-9]+", "-", item.name.lower()).strip("-")
    if "description" in updates:
        item.description = updates["description"].strip()
    db.commit()
    db.refresh(item)
    return {"id": item.id, "name": item.name, "slug": item.slug, "description": item.description}


@router.delete("/{knowledge_base_id}", status_code=204)
def delete_knowledge_base(
    knowledge_base_id: int,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    _require_manager(user)
    item = _get_kb(db, user, knowledge_base_id)
    db.execute(delete(knowledge_base_documents).where(
        knowledge_base_documents.c.knowledge_base_id == item.id
    ))
    db.delete(item)
    db.add(AuditLog(user_id=user.id, action="knowledge_base_deleted", details={"knowledge_base_id": item.id}))
    db.commit()


@router.post("/{knowledge_base_id}/documents/{document_id}", status_code=204)
def add_document(
    knowledge_base_id: int,
    document_id: int,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    _require_manager(user)
    item = _get_kb(db, user, knowledge_base_id)
    query = select(Document).where(
        Document.id == document_id,
        Document.is_deleted.is_(False),
    )
    if user.organization_id is not None:
        query = query.where(Document.organization_id == user.organization_id)
    else:
        query = query.where(Document.owner_id == user.id)
    document = db.scalar(query)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")
    if item.workspace_id is not None and document.workspace_id != item.workspace_id:
        raise HTTPException(status_code=409, detail="Document belongs to another workspace")
    statement_values = {
        "knowledge_base_id": item.id,
        "document_id": document.id,
    }
    if db.bind.dialect.name == "sqlite":
        statement = sqlite_insert(knowledge_base_documents).values(**statement_values)
    else:
        statement = pg_insert(knowledge_base_documents).values(**statement_values)
    db.execute(statement.on_conflict_do_nothing(
        index_elements=["knowledge_base_id", "document_id"]
    ))
    db.commit()


@router.delete("/{knowledge_base_id}/documents/{document_id}", status_code=204)
def remove_document(
    knowledge_base_id: int,
    document_id: int,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    _require_manager(user)
    item = _get_kb(db, user, knowledge_base_id)
    db.execute(delete(knowledge_base_documents).where(
        knowledge_base_documents.c.knowledge_base_id == item.id,
        knowledge_base_documents.c.document_id == document_id,
    ))
    db.commit()
