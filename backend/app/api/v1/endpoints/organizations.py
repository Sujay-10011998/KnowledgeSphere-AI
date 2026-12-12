from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.database import get_db
from app.core.rate_limit import auth_rate_limit
from app.models.audit_log import AuditLog
from app.models.document import Document
from app.models.invitation import Invitation
from app.models.organization import Organization
from app.models.user import User
from app.services import email_service, organization_service

router = APIRouter(prefix="/organizations", tags=["Organizations"])


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)


class OrganizationUpdate(BaseModel):
    name: str = Field(min_length=2, max_length=200)


class InvitationCreate(BaseModel):
    email: EmailStr
    role: str = Field(default="USER", pattern=r"^(ADMIN|MANAGER|USER)$")


def _organization_response(db: Session, organization: Organization, user: User) -> dict:
    members = db.scalar(select(func.count(User.id)).where(
        User.organization_id == organization.id, User.is_deleted.is_(False),
    )) or 0
    documents = db.scalar(select(func.count(Document.id)).where(
        Document.organization_id == organization.id, Document.is_deleted.is_(False),
    )) or 0
    return {
        "id": organization.id,
        "name": organization.name,
        "slug": organization.slug,
        "created_at": organization.created_at,
        "member_count": members,
        "document_count": documents,
        "my_role": user.role,
    }


def _require_manager(user: User) -> None:
    if user.organization_id is None:
        raise HTTPException(status_code=404, detail="You don't belong to an organization")
    if user.role not in {"ADMIN", "MANAGER"}:
        raise HTTPException(status_code=403, detail="Organization manager permission required")


def _require_admin(user: User) -> None:
    if user.organization_id is None:
        raise HTTPException(status_code=404, detail="You don't belong to an organization")
    if user.role != "ADMIN":
        raise HTTPException(status_code=403, detail="Organization administrator permission required")


def _active_admins(db: Session, organization_id: int) -> int:
    return db.scalar(select(func.count(User.id)).where(
        User.organization_id == organization_id,
        User.role == "ADMIN",
        User.is_active.is_(True),
        User.is_deleted.is_(False),
    )) or 0


@router.get("/")
def list_organizations(db: Session = Depends(get_db), user=Depends(current_user)):
    if user.organization_id is None:
        return []
    organization = db.get(Organization, user.organization_id)
    if not organization:
        return []
    return [{"id": organization.id, "name": organization.name, "slug": organization.slug}]


@router.get("/current")
def current_organization(db: Session = Depends(get_db), user=Depends(current_user)):
    if user.organization_id is None:
        return None
    organization = db.get(Organization, user.organization_id)
    return _organization_response(db, organization, user) if organization else None


@router.post("/", status_code=201)
def create_organization(
    payload: OrganizationCreate,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """Any user without an organization can create one. Creating it grants no role:
    administrators are appointed with scripts/create_admin.py or by another administrator."""
    organization = organization_service.create_organization(db, user, payload.name)
    db.add(AuditLog(user_id=user.id, action="organization_created", details={"organization_id": organization.id}))
    db.commit()
    db.refresh(organization)
    return _organization_response(db, organization, user)


@router.patch("/current")
def rename_organization(
    payload: OrganizationUpdate,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    _require_admin(user)
    organization = db.get(Organization, user.organization_id)
    name = payload.name.strip()
    clash = db.scalar(select(Organization.id).where(
        func.lower(Organization.name) == name.lower(), Organization.id != organization.id,
    ))
    if clash:
        raise HTTPException(status_code=409, detail="An organization with this name already exists")
    organization.name = name
    db.add(AuditLog(user_id=user.id, action="organization_renamed", details={"organization_id": organization.id}))
    db.commit()
    return _organization_response(db, organization, user)


@router.post("/current/leave", status_code=204)
def leave_organization(db: Session = Depends(get_db), user=Depends(current_user)):
    if user.organization_id is None:
        raise HTTPException(status_code=404, detail="You don't belong to an organization")
    if user.role == "ADMIN" and _active_admins(db, user.organization_id) <= 1:
        raise HTTPException(status_code=409, detail="Make another member an administrator before you leave")
    organization_id = user.organization_id
    user.organization_id = None
    user.role = "USER"
    db.add(AuditLog(user_id=user.id, action="organization_left", details={"organization_id": organization_id}))
    db.commit()


@router.delete("/current/members/{member_id}", status_code=204)
def remove_member(member_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    """Remove someone from the organization. Documents they uploaded stay with the organization."""
    _require_admin(user)
    if member_id == user.id:
        raise HTTPException(status_code=422, detail="Use 'Leave organization' to remove yourself")
    member = db.scalar(select(User).where(
        User.id == member_id, User.organization_id == user.organization_id, User.is_deleted.is_(False),
    ))
    if member is None:
        raise HTTPException(status_code=404, detail="Member not found")
    member.organization_id = None
    member.role = "USER"
    db.add(AuditLog(user_id=user.id, action="member_removed", details={
        "organization_id": user.organization_id, "member_id": member.id,
    }))
    db.commit()


# ------------------------------------------------------------- invitations
@router.get("/current/invitations")
def list_invitations(
    include_closed: bool = False,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    _require_manager(user)
    rows = db.execute(
        select(Invitation, User.full_name, User.email)
        .outerjoin(User, User.id == Invitation.invited_by_id)
        .where(Invitation.organization_id == user.organization_id)
        .order_by(Invitation.created_at.desc())
        .limit(200)
    ).all()
    items = [
        organization_service.invitation_response(invitation, name or email)
        for invitation, name, email in rows
    ]
    if not include_closed:
        items = [item for item in items if item["status"] == "pending"]
    return items


@router.post("/current/invitations", status_code=201)
def invite_member(
    payload: InvitationCreate,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    _require_manager(user)
    organization = db.get(Organization, user.organization_id)
    invitation, token = organization_service.create_invitation(db, user, str(payload.email), payload.role)
    db.add(AuditLog(user_id=user.id, action="member_invited", details={
        "organization_id": organization.id, "invitation_id": invitation.id, "role": invitation.role,
    }))
    db.commit()
    url = organization_service.invite_url(token)
    email_service.send_invitation(invitation.email, organization.name, user.full_name or user.email, invitation.role, url)
    return {
        **organization_service.invitation_response(invitation, user.full_name or user.email),
        # Returned to the inviter so the link can be shared directly when
        # email delivery isn't configured.
        "invite_url": url,
        "email_sent": email_service.email_configured(),
    }


@router.post("/current/invitations/{invitation_id}/resend")
def resend_invitation(invitation_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    _require_manager(user)
    existing = db.scalar(select(Invitation).where(
        Invitation.id == invitation_id, Invitation.organization_id == user.organization_id,
    ))
    if existing is None:
        raise HTTPException(status_code=404, detail="Invitation not found")
    if existing.accepted_at:
        raise HTTPException(status_code=409, detail="This invitation was already accepted")
    return invite_member(InvitationCreate(email=existing.email, role=existing.role), db, user)


@router.delete("/current/invitations/{invitation_id}", status_code=204)
def revoke_invitation(invitation_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    _require_manager(user)
    invitation = db.scalar(select(Invitation).where(
        Invitation.id == invitation_id, Invitation.organization_id == user.organization_id,
    ))
    if invitation is None:
        raise HTTPException(status_code=404, detail="Invitation not found")
    if invitation.accepted_at is None and invitation.revoked_at is None:
        invitation.revoked_at = datetime.now(timezone.utc)
        db.add(AuditLog(user_id=user.id, action="invitation_revoked", details={"invitation_id": invitation.id}))
        db.commit()


@router.get("/invitations/{token}", dependencies=[Depends(auth_rate_limit("invitation"))])
def preview_invitation(token: str, db: Session = Depends(get_db)):
    """Public: what an invitation link is for, so the page can offer sign-in or sign-up."""
    invitation = organization_service.find_pending_invitation(db, token)
    organization = db.get(Organization, invitation.organization_id)
    inviter = db.get(User, invitation.invited_by_id) if invitation.invited_by_id else None
    has_account = db.scalar(select(User.id).where(
        func.lower(User.email) == invitation.email.lower(), User.is_deleted.is_(False),
    )) is not None
    return {
        "organization": organization.name if organization else None,
        "email": invitation.email,
        "role": invitation.role,
        "invited_by": (inviter.full_name or inviter.email) if inviter else None,
        "expires_at": invitation.expires_at,
        "has_account": has_account,
    }


@router.post("/invitations/{token}/accept", dependencies=[Depends(auth_rate_limit("invitation"))])
def accept_invitation(token: str, db: Session = Depends(get_db), user=Depends(current_user)):
    from app.api.v1.endpoints.auth import announce_new_member

    invitation = organization_service.find_pending_invitation(db, token)
    organization = organization_service.accept_invitation(db, user, invitation)
    announce_new_member(db, user, invitation, organization.name)
    db.commit()
    return _organization_response(db, organization, user)
