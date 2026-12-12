from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.workspace import Workspace, WorkspaceMember


def require_workspace_access(db: Session, user, workspace_id: int) -> Workspace:
    workspace = db.get(Workspace, workspace_id)
    if not workspace or workspace.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="Workspace not found")
    if user.role == "ADMIN":
        return workspace
    membership = db.scalar(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id,
        WorkspaceMember.user_id == user.id,
    ))
    if not membership:
        raise HTTPException(status_code=403, detail="Workspace membership required")
    return workspace
