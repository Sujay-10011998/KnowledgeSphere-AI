from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.api.deps import current_user
from app.core.database import get_db
from app.core.config import settings
from app.models.audit_log import AuditLog
from app.models.invitation import Invitation
from app.models.user import User
from app.services import role_service

router = APIRouter(prefix="/users", tags=["Users"])


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


ROLE_PATTERN = r"^(ADMIN|MANAGER|USER|admin|manager|user)$"


class RoleChange(BaseModel):
    role: str = Field(pattern=ROLE_PATTERN)


class RoleChangeByEmail(BaseModel):
    email: EmailStr
    role: str = Field(pattern=ROLE_PATTERN)


class MemberByEmail(BaseModel):
    email: EmailStr


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    role: str | None = Field(default=None, pattern=r"^(ADMIN|MANAGER|USER)$")
    is_active: bool | None = None
    unlock: bool | None = None  # clear a sign-in lockout


@router.get("/me")
def me(user=Depends(current_user)):
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "organization_id": user.organization_id,
        "created_at": user.created_at,
    }


@router.get("/")
def list_users(
    search: str | None = Query(default=None, max_length=200),
    role: str | None = Query(default=None),
    active: bool | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    if user.role not in {"ADMIN", "MANAGER"} or user.organization_id is None:
        raise HTTPException(status_code=403, detail="Organization manager permission required")
    query = select(User).where(
        User.organization_id == user.organization_id,
        User.is_deleted.is_(False),
    )
    if search:
        term = f"%{search.strip()}%"
        query = query.where((User.email.ilike(term)) | (User.full_name.ilike(term)))
    if role:
        query = query.where(User.role == role.upper())
    if active is not None:
        query = query.where(User.is_active.is_(active))
    rows = db.scalars(query.order_by(User.created_at.desc()).offset(offset).limit(limit)).all()
    # Count with the same filters, so pagination matches the search.
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    return {
        "items": [
            {
                "id": item.id,
                "email": item.email,
                "full_name": item.full_name,
                "role": item.role,
                "is_active": item.is_active,
                "created_at": item.created_at,
                "last_login_at": item.last_login_at,
                "is_locked": bool(item.locked_until and _aware(item.locked_until) > datetime.now(timezone.utc)),
            }
            for item in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def unassigned_accounts_visible(user) -> bool:
    """Whether this administrator may see accounts that belong to no organization."""
    return settings.admins_see_unassigned_accounts and user.role == "ADMIN" and user.organization_id is not None


def unassigned_account_count(db: Session) -> int:
    return db.scalar(select(func.count(User.id)).where(
        User.organization_id.is_(None), User.is_deleted.is_(False),
    )) or 0


@router.get("/unassigned")
def list_unassigned_users(
    search: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """Accounts that signed up on their own and belong to no organization.

    They don't appear among the members until they accept an invitation
    (joining moves their personal documents into the organization, so it is
    their choice). Administrators only; off when ADMINS_SEE_UNASSIGNED_ACCOUNTS=false.
    """
    if not unassigned_accounts_visible(user):
        raise HTTPException(status_code=403, detail="Organization administrator permission required")
    query = select(User).where(User.organization_id.is_(None), User.is_deleted.is_(False))
    if search:
        term = f"%{search.strip()}%"
        query = query.where((User.email.ilike(term)) | (User.full_name.ilike(term)))
    rows = db.scalars(query.order_by(User.created_at.desc()).offset(offset).limit(limit)).all()
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    now = datetime.now(timezone.utc)
    pending = {
        email.lower()
        for email, expires_at in db.execute(
            select(Invitation.email, Invitation.expires_at).where(
                Invitation.organization_id == user.organization_id,
                Invitation.accepted_at.is_(None),
                Invitation.revoked_at.is_(None),
            )
        ).all()
        if _aware(expires_at) > now
    }
    return {
        "items": [
            {
                "id": item.id,
                "email": item.email,
                "full_name": item.full_name,
                "is_active": item.is_active,
                "created_at": item.created_at,
                "last_login_at": item.last_login_at,
                "invited": item.email.lower() in pending,
            }
            for item in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.patch("/{user_id}")
def update_user(
    user_id: int,
    payload: UserUpdate,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    if user.role not in {"ADMIN", "MANAGER"} or user.organization_id is None:
        raise HTTPException(status_code=403, detail="Organization manager permission required")
    target = db.scalar(select(User).where(
        User.id == user_id,
        User.organization_id == user.organization_id,
        User.is_deleted.is_(False),
    ))
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    updates = payload.model_dump(exclude_unset=True)
    if updates.pop("unlock", None):
        target.failed_login_attempts = 0
        target.locked_until = None
        updates_unlock = True
    else:
        updates_unlock = False
    new_role = updates.pop("role", None)
    role_change = None
    if new_role is not None:
        role_change = role_service.change_role(db, user, target, new_role, source="patch")
    if target.id == user.id and updates.get("is_active") is False:
        raise HTTPException(status_code=422, detail="You cannot deactivate your own account")
    if target.role == "ADMIN" and updates.get("is_active") is False:
        active_admins = db.scalar(select(func.count(User.id)).where(
            User.organization_id == user.organization_id,
            User.role == "ADMIN",
            User.is_active.is_(True),
            User.is_deleted.is_(False),
        )) or 0
        if active_admins <= 1:
            raise HTTPException(status_code=409, detail="The organization must retain an active administrator")
    for field, value in updates.items():
        setattr(target, field, value)
    fields = list(updates) + (["unlock"] if updates_unlock else [])
    if fields:
        db.add(AuditLog(
            user_id=user.id,
            action="user_updated",
            details={"target_user_id": target.id, "fields": fields},
        ))
    db.commit()
    db.refresh(target)
    return {
        "id": target.id,
        "email": target.email,
        "full_name": target.full_name,
        "role": target.role,
        "is_active": target.is_active,
        "previous_role": role_change["previous_role"] if role_change else target.role,
    }


# ------------------------------------------------------------------ roles
# Administrators only. Every endpoint below ends in role_service.change_role,
# the same code PATCH /users/{id} uses, and commits before answering, so the
# database, the audit log, the member's notification and every client agree.

def _role_response(db: Session, result: dict) -> dict:
    db.commit()
    return result


@router.get("/roles")
def list_roles(db: Session = Depends(get_db), user=Depends(current_user)):
    """The roles that exist, with how many members of the organization hold each."""
    if user.organization_id is None:
        raise HTTPException(status_code=404, detail="You don't belong to an organization")
    counts = dict(db.execute(
        select(User.role, func.count(User.id))
        .where(User.organization_id == user.organization_id, User.is_deleted.is_(False))
        .group_by(User.role)
    ).all())
    return {
        "can_change_roles": user.role == "ADMIN",
        "my_role": user.role,
        "items": [
            {
                "role": role,
                "label": role_service.ROLE_LABELS[role],
                "description": role_service.ROLE_DESCRIPTIONS[role],
                "members": counts.get(role, 0),
            }
            for role in role_service.ROLES
        ],
    }


@router.put("/by-email/role")
def change_role_by_email(payload: RoleChangeByEmail, db: Session = Depends(get_db), user=Depends(current_user)):
    """Change any member's role to any role, finding them by email address."""
    role_service.require_admin(user)
    target = role_service.find_member(db, user, email=str(payload.email))
    return _role_response(db, role_service.change_role(db, user, target, payload.role, source="by_email"))


@router.put("/{user_id}/role")
def change_role_by_id(user_id: int, payload: RoleChange, db: Session = Depends(get_db), user=Depends(current_user)):
    """Change any member's role to any role, by user id."""
    role_service.require_admin(user)
    target = role_service.find_member(db, user, user_id=user_id)
    return _role_response(db, role_service.change_role(db, user, target, payload.role, source="by_id"))


def _add_role_shortcuts(role: str) -> None:
    """POST /users/{id}/make-<role> and POST /users/by-email/make-<role>."""
    slug = role.lower()

    def by_id(user_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
        role_service.require_admin(user)
        target = role_service.find_member(db, user, user_id=user_id)
        return _role_response(db, role_service.change_role(db, user, target, role, source=f"make_{slug}"))

    def by_email(payload: MemberByEmail, db: Session = Depends(get_db), user=Depends(current_user)):
        role_service.require_admin(user)
        target = role_service.find_member(db, user, email=str(payload.email))
        return _role_response(db, role_service.change_role(db, user, target, role, source=f"make_{slug}"))

    label = role_service.ROLE_LABELS[role].lower()
    # The by-email route is registered first so "by-email" is never read as a user id.
    router.add_api_route(
        f"/by-email/make-{slug}", by_email, methods=["POST"],
        name=f"make_{slug}_by_email", summary=f"Make a member {label} (by email)",
    )
    router.add_api_route(
        f"/{{user_id}}/make-{slug}", by_id, methods=["POST"],
        name=f"make_{slug}_by_id", summary=f"Make a member {label} (by user id)",
    )


for _role in role_service.ROLES:
    _add_role_shortcuts(_role)


@router.delete("/me", status_code=204)
def delete_me(db: Session = Depends(get_db), user=Depends(current_user)):
    user.is_active = False
    user.is_deleted = True
    db.add(AuditLog(
        user_id=None,
        action="user_deleted",
        details={"deleted_user_id": user.id, "organization_id": user.organization_id},
    ))
    db.commit()
