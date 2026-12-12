"""Creating, joining and inviting people to organizations."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import re
import secrets

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.chat import ChatSession
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.invitation import Invitation
from app.models.knowledge_base import KnowledgeBase
from app.models.llm_usage import LLMUsage
from app.models.organization import Organization
from app.models.user import User

ROLES = ("ADMIN", "MANAGER", "USER")


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:180] or "organization"


def unique_slug(db: Session, name: str) -> str:
    base = slugify(name)
    slug = base
    suffix = 2
    while db.scalar(select(Organization.id).where(Organization.slug == slug)):
        slug = f"{base}-{suffix}"
        suffix += 1
    return slug


def _adopt_personal_data(db: Session, user: User, organization_id: int) -> None:
    """Move a user's personal documents, knowledge bases and chats into the organization.

    Before joining, a user's data has no organization (it is scoped by owner);
    organization members' queries filter by organization_id, so without this
    the user would lose sight of everything they uploaded.
    """
    document_ids = select(Document.id).where(Document.owner_id == user.id, Document.organization_id.is_(None))
    db.execute(
        update(DocumentChunk)
        .where(DocumentChunk.document_id.in_(document_ids), DocumentChunk.organization_id.is_(None))
        .values(organization_id=organization_id)
        .execution_options(synchronize_session=False)
    )
    db.execute(
        update(Document)
        .where(Document.owner_id == user.id, Document.organization_id.is_(None))
        .values(organization_id=organization_id)
        .execution_options(synchronize_session=False)
    )
    db.execute(
        update(KnowledgeBase)
        .where(KnowledgeBase.created_by == user.id, KnowledgeBase.organization_id.is_(None))
        .values(organization_id=organization_id)
        .execution_options(synchronize_session=False)
    )
    db.execute(
        update(ChatSession)
        .where(ChatSession.user_id == user.id, ChatSession.organization_id.is_(None))
        .values(organization_id=organization_id)
        .execution_options(synchronize_session=False)
    )
    db.execute(
        update(LLMUsage)
        .where(LLMUsage.user_id == user.id, LLMUsage.organization_id.is_(None))
        .values(organization_id=organization_id)
        .execution_options(synchronize_session=False)
    )


def create_organization(db: Session, user: User, name: str) -> Organization:
    if user.organization_id is not None:
        raise HTTPException(status_code=409, detail="You already belong to an organization")
    name = name.strip()
    if db.scalar(select(Organization.id).where(func.lower(Organization.name) == name.lower())):
        raise HTTPException(status_code=409, detail="An organization with this name already exists")
    organization = Organization(name=name, slug=unique_slug(db, name))
    db.add(organization)
    db.flush()
    _adopt_personal_data(db, user, organization.id)
    user.organization_id = organization.id
    # No automatic promotion: the creator keeps the role they already have
    # (USER for everyone who registered normally). The first administrator is
    # appointed with scripts/create_admin.py; after that, administrators
    # assign roles through the /users role endpoints.
    return organization


def join_organization(db: Session, user: User, organization_id: int, role: str) -> None:
    if user.organization_id is not None and user.organization_id != organization_id:
        raise HTTPException(
            status_code=409,
            detail="You already belong to another organization. Leave it before accepting this invitation.",
        )
    _adopt_personal_data(db, user, organization_id)
    user.organization_id = organization_id
    user.role = role if role in ROLES else "USER"


def create_invitation(db: Session, inviter: User, email: str, role: str) -> tuple[Invitation, str]:
    email = email.strip().lower()
    if role not in ROLES:
        raise HTTPException(status_code=422, detail="Unknown role")
    # Choosing a role above USER is a role assignment, which only administrators make.
    if inviter.role != "ADMIN" and role != "USER":
        raise HTTPException(status_code=403, detail="Only administrators can invite people as managers or administrators")
    member = db.scalar(select(User).where(func.lower(User.email) == email, User.is_deleted.is_(False)))
    if member is not None and member.organization_id == inviter.organization_id:
        raise HTTPException(status_code=409, detail="This person is already a member")
    if member is not None and member.organization_id is not None:
        raise HTTPException(status_code=409, detail="This person already belongs to another organization")
    now = datetime.now(timezone.utc)
    # A new invitation replaces any pending one for the same address.
    db.execute(
        update(Invitation)
        .where(
            Invitation.organization_id == inviter.organization_id,
            Invitation.email == email,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
        )
        .values(revoked_at=now)
        .execution_options(synchronize_session=False)
    )
    token = secrets.token_urlsafe(32)
    invitation = Invitation(
        organization_id=inviter.organization_id,
        email=email,
        role=role,
        token_hash=token_hash(token),
        invited_by_id=inviter.id,
        expires_at=now + timedelta(days=settings.invitation_expire_days),
    )
    db.add(invitation)
    db.flush()
    return invitation, token


def invitation_status(invitation: Invitation) -> str:
    if invitation.accepted_at:
        return "accepted"
    if invitation.revoked_at:
        return "revoked"
    if _aware(invitation.expires_at) <= datetime.now(timezone.utc):
        return "expired"
    return "pending"


def find_pending_invitation(db: Session, token: str) -> Invitation:
    invitation = db.scalar(select(Invitation).where(Invitation.token_hash == token_hash(token)))
    if invitation is None:
        raise HTTPException(status_code=404, detail="This invitation link is invalid")
    status = invitation_status(invitation)
    if status != "pending":
        raise HTTPException(status_code=410, detail=f"This invitation has been {status}")
    return invitation


def accept_invitation(db: Session, user: User, invitation: Invitation) -> Organization:
    if user.email.lower() != invitation.email.lower():
        raise HTTPException(status_code=403, detail="This invitation was sent to a different email address")
    organization = db.get(Organization, invitation.organization_id)
    if organization is None or not organization.is_active:
        raise HTTPException(status_code=410, detail="This organization is no longer active")
    join_organization(db, user, organization.id, invitation.role)
    invitation.accepted_at = datetime.now(timezone.utc)
    invitation.accepted_by_id = user.id
    return organization


def invite_url(token: str) -> str:
    return f"{settings.frontend_url.rstrip('/')}/invite/{token}"


def invitation_response(invitation: Invitation, inviter_name: str | None = None) -> dict:
    return {
        "id": invitation.id,
        "email": invitation.email,
        "role": invitation.role,
        "status": invitation_status(invitation),
        "invited_by": inviter_name,
        "expires_at": invitation.expires_at,
        "accepted_at": invitation.accepted_at,
        "created_at": invitation.created_at,
    }
