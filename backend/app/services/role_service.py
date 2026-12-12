"""Changing a member's organization role.

Every way of changing a role (the role endpoints, ``PATCH /users/{id}`` and
the bootstrap script) goes through :func:`change_role`, so the rules, the audit
trail and the notification are the same whichever one is used. Only
organization administrators may change roles; nobody is ever promoted
automatically.
"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog
from app.models.user import User
from app.services import notification_service

ROLES: tuple[str, ...] = ("ADMIN", "MANAGER", "USER")
ROLE_LABELS = {"ADMIN": "Administrator", "MANAGER": "Manager", "USER": "User"}
ROLE_DESCRIPTIONS = {
    "ADMIN": "Full control: roles, members, organization settings, usage and audit.",
    "MANAGER": "Invites users, manages access and workspaces; cannot change roles.",
    "USER": "Uses documents, search and chat shared with them.",
}


def normalize_role(role: str) -> str:
    value = (role or "").strip().upper()
    if value not in ROLES:
        raise HTTPException(status_code=422, detail=f"Unknown role. Choose one of: {', '.join(ROLES)}")
    return value


def require_admin(actor: User) -> None:
    if actor.organization_id is None:
        raise HTTPException(status_code=404, detail="You don't belong to an organization")
    if actor.role != "ADMIN":
        raise HTTPException(status_code=403, detail="Only organization administrators can change roles")


def active_admin_count(db: Session, organization_id: int) -> int:
    return db.scalar(select(func.count(User.id)).where(
        User.organization_id == organization_id,
        User.role == "ADMIN",
        User.is_active.is_(True),
        User.is_deleted.is_(False),
    )) or 0


def find_member(db: Session, actor: User, *, user_id: int | None = None, email: str | None = None) -> User:
    """A member of the actor's organization, by id or email.

    People outside the organization are reported as not found, so the
    endpoints don't reveal who has an account elsewhere.
    """
    if (user_id is None) == (email is None):
        raise HTTPException(status_code=422, detail="Give either a user id or an email address")
    query = select(User).where(User.organization_id == actor.organization_id, User.is_deleted.is_(False))
    if user_id is not None:
        query = query.where(User.id == user_id)
    else:
        query = query.where(func.lower(User.email) == email.strip().lower())
    member = db.scalar(query)
    if member is None:
        raise HTTPException(
            status_code=404,
            detail="No member of your organization matches. Invite them first, then change their role.",
        )
    return member


def change_role(db: Session, actor: User | None, target: User, role: str, *, source: str = "api") -> dict:
    """Set ``target``'s role and record it. The caller commits.

    ``actor`` is None only for the bootstrap script, which runs with direct
    database access instead of an administrator's session.
    """
    role = normalize_role(role)
    if target.organization_id is None and role != "USER":
        # Roles are organization roles; an administrator of no organization
        # would see every unaffiliated account in the admin reports.
        raise HTTPException(
            status_code=409,
            detail="This person doesn't belong to an organization yet. They need to create or join one first.",
        )
    if actor is not None:
        require_admin(actor)
        if target.organization_id != actor.organization_id:
            raise HTTPException(status_code=404, detail="Member not found")
    previous = target.role
    result = {
        "id": target.id,
        "email": target.email,
        "full_name": target.full_name,
        "previous_role": previous,
        "role": role,
        "is_active": target.is_active,
        "changed": previous != role,
    }
    if previous == role:
        return result
    if previous == "ADMIN" and target.organization_id is not None and target.is_active:
        if active_admin_count(db, target.organization_id) <= 1:
            raise HTTPException(
                status_code=409,
                detail="The organization must keep at least one active administrator. Promote someone else first.",
            )
    target.role = role
    db.add(AuditLog(user_id=actor.id if actor else None, action="role_changed", details={
        "target_user_id": target.id,
        "organization_id": target.organization_id,
        "from": previous,
        "to": role,
        "source": source,
    }))
    if actor is None or actor.id != target.id:
        by = (actor.full_name or actor.email) if actor else "A system administrator"
        notification_service.notify(
            db, target, "security",
            f"Your role is now {ROLE_LABELS[role]}",
            f"{by} changed your role from {ROLE_LABELS.get(previous, previous)} to {ROLE_LABELS[role]}.",
            "/settings?tab=organization",
            {"previous_role": previous, "role": role},
        )
    return result
