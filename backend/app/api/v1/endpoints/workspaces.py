from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.database import get_db
from app.models.workspace import Workspace
from app.models.workspace import WorkspaceMember
from app.models.audit_log import AuditLog
from app.models.user import User
from app.services.authorization_service import require_workspace_access

router = APIRouter(prefix="/workspaces", tags=["Workspaces"])


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    slug: str = Field(min_length=2, max_length=200, pattern=r"^[a-z0-9-]+$")


@router.get("/")
def list_workspaces(db: Session = Depends(get_db), user=Depends(current_user)):
    if user.organization_id is None:
        return []
    query = select(Workspace).where(
        Workspace.organization_id == user.organization_id,
        Workspace.is_active.is_(True),
    )
    if user.role != "ADMIN":
        query = query.join(WorkspaceMember).where(WorkspaceMember.user_id == user.id)
    workspaces = db.scalars(query.order_by(Workspace.id)).all()
    return [{"id": item.id, "name": item.name, "slug": item.slug} for item in workspaces]


@router.post("/", status_code=201)
def create_workspace(
    payload: WorkspaceCreate,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    if user.organization_id is None:
        raise HTTPException(status_code=400, detail="User is not assigned to an organization")
    if user.role not in {"ADMIN", "MANAGER"}:
        raise HTTPException(status_code=403, detail="Insufficient workspace permissions")
    if db.scalar(select(Workspace).where(
        Workspace.organization_id == user.organization_id,
        Workspace.slug == payload.slug,
    )):
        raise HTTPException(status_code=409, detail="Workspace slug already exists")
    workspace = Workspace(
        organization_id=user.organization_id,
        name=payload.name,
        slug=payload.slug,
    )
    db.add(workspace)
    db.flush()
    db.add(WorkspaceMember(
        workspace_id=workspace.id,
        user_id=user.id,
        role="MANAGER",
    ))
    db.add(AuditLog(user_id=user.id, action="workspace_created", details={"workspace_slug": payload.slug}))
    db.commit()
    db.refresh(workspace)
    return {"id": workspace.id, "name": workspace.name, "slug": workspace.slug}


@router.get("/{workspace_id}/members")
def list_members(
    workspace_id: int,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    require_workspace_access(db, user, workspace_id)
    rows = db.execute(
        select(WorkspaceMember, User)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(User.full_name, User.email)
    ).all()
    return [
        {
            "user_id": member.user_id,
            "email": member_user.email,
            "full_name": member_user.full_name,
            "role": member.role,
            "created_at": member.created_at,
        }
        for member, member_user in rows
    ]


class WorkspaceMemberRequest(BaseModel):
    user_id: int
    role: str = Field(default="USER", pattern=r"^(MANAGER|USER)$")


@router.put("/{workspace_id}/members")
def add_or_update_member(
    workspace_id: int,
    payload: WorkspaceMemberRequest,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    workspace = require_workspace_access(db, user, workspace_id)
    requester_membership = db.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.user_id == user.id,
    ))
    if user.role != "ADMIN" and (
        not requester_membership or requester_membership.role != "MANAGER"
    ):
        raise HTTPException(status_code=403, detail="Workspace manager permission required")
    target_user = db.scalar(select(User).where(
        User.id == payload.user_id,
        User.organization_id == workspace.organization_id,
        User.is_active.is_(True),
        User.is_deleted.is_(False),
    ))
    if not target_user:
        raise HTTPException(status_code=404, detail="Organization user not found")
    membership = db.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.user_id == target_user.id,
    ))
    if membership:
        membership.role = payload.role
    else:
        membership = WorkspaceMember(
            workspace_id=workspace_id,
            user_id=target_user.id,
            role=payload.role,
        )
        db.add(membership)
    db.add(AuditLog(
        user_id=user.id,
        action="workspace_member_changed",
        details={"workspace_id": workspace_id, "member_id": target_user.id, "role": payload.role},
    ))
    db.commit()
    return {"workspace_id": workspace_id, "user_id": target_user.id, "role": membership.role}


@router.delete("/{workspace_id}/members/{member_user_id}", status_code=204)
def remove_member(
    workspace_id: int,
    member_user_id: int,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    require_workspace_access(db, user, workspace_id)
    requester_membership = db.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.user_id == user.id,
    ))
    if user.role != "ADMIN" and (
        not requester_membership or requester_membership.role != "MANAGER"
    ):
        raise HTTPException(status_code=403, detail="Workspace manager permission required")
    membership = db.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.user_id == member_user_id,
    ))
    if not membership:
        raise HTTPException(status_code=404, detail="Workspace member not found")
    db.add(AuditLog(
        user_id=user.id,
        action="workspace_member_removed",
        details={"workspace_id": workspace_id, "member_id": member_user_id},
    ))
    db.delete(membership)
    db.commit()