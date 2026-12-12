from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import re
import secrets
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

import httpx
from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.httpx_client._compat import httpx2 as authlib_httpx
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, EmailStr, Field, TypeAdapter, ValidationError
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.security import hash_password, verify_password
from app.core.jwt import create_access_token
from app.core.oauth import GITHUB_OAUTH_SCOPE, get_oauth_client
from app.models.user import User
from app.models.audit_log import AuditLog
from app.models.refresh_token import RefreshToken
from app.models.oauth import OAuthAccount, OAuthLoginCode
from app.api.deps import current_user
from app.core.config import settings
from app.core.rate_limit import auth_rate_limit, client_ip, enforce
from app.models.password_reset import PasswordResetToken
from app.services import email_service, notification_service, organization_service

router = APIRouter(prefix="/auth", tags=["Authentication"])
logger = logging.getLogger(__name__)
OAUTH_PROVIDERS = {"google", "microsoft", "github"}
email_adapter = TypeAdapter(EmailStr)
MAX_AVATAR_BYTES = 5 * 1024 * 1024
GITHUB_API_HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
}


class Register(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=8, max_length=128)
    invite_token: str | None = Field(default=None, min_length=20, max_length=200)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetTokenRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    new_password: str = Field(min_length=8, max_length=128)


class Login(BaseModel):
    email: EmailStr
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=20)


class OAuthExchangeRequest(BaseModel):
    code: str = Field(min_length=32, max_length=128)


class ProfileUpdate(BaseModel):
    full_name: str = Field(min_length=1, max_length=200)


class PasswordUpdate(BaseModel):
    current_password: str | None = Field(default=None, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class OAuthProfile(BaseModel):
    provider_user_id: str = Field(min_length=1, max_length=255)
    email: EmailStr
    full_name: str = Field(default="", max_length=200)
    email_verified: bool = False


class OAuthLoginError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _oauth_login_redirect(error: str, provider: str) -> RedirectResponse:
    query = urlencode({"oauth_error": error, "provider": provider})
    return RedirectResponse(
        url=f"{settings.frontend_url.rstrip('/')}/login?{query}",
        status_code=303,
    )


def _profile_response(user: User) -> dict:
    avatar_url = None
    if user.avatar_filename:
        avatar_url = f"/auth/me/avatar?v={user.avatar_filename}"
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "organization_id": user.organization_id,
        "created_at": user.created_at,
        "avatar_url": avatar_url,
        "has_password": user.password_auth_enabled,
    }


def _avatar_path(filename: str) -> Path:
    if re.fullmatch(r"[a-f0-9]{32}\.(?:jpg|png|webp)", filename) is None:
        raise HTTPException(status_code=404, detail="Profile photo not found")
    return Path(settings.upload_dir).resolve() / "avatars" / filename


def _avatar_extension(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    return None


def _delete_avatar_file(filename: str | None) -> None:
    if not filename:
        return
    try:
        _avatar_path(filename).unlink(missing_ok=True)
    except OSError:
        logger.exception("Could not remove a replaced user avatar")


def _make_oauth_profile(
    provider_user_id: object,
    email: object,
    full_name: object,
    email_verified: bool,
) -> OAuthProfile:
    if not isinstance(provider_user_id, (str, int)) or not str(provider_user_id):
        raise OAuthLoginError("profile_unavailable")
    if not isinstance(email, str) or not email.strip():
        raise OAuthLoginError("email_unavailable")
    try:
        normalized_email = str(email_adapter.validate_python(email.strip())).lower()
    except ValidationError as error:
        raise OAuthLoginError("email_unavailable") from error
    safe_name = full_name.strip() if isinstance(full_name, str) else ""
    return OAuthProfile(
        provider_user_id=str(provider_user_id),
        email=normalized_email,
        full_name=safe_name[:200],
        email_verified=email_verified,
    )


def _parse_github_scopes(value: object) -> set[str]:
    if not isinstance(value, str):
        return set()
    return {scope for scope in value.replace(",", " ").split() if scope}


def _log_github_api_error(
    error: authlib_httpx.HTTPStatusError,
    token: Mapping[str, object],
) -> str:
    response = error.response
    headers = response.headers
    path = error.request.url.path
    status_code = response.status_code
    if "X-OAuth-Scopes" in headers:
        granted_scopes = _parse_github_scopes(headers.get("X-OAuth-Scopes"))
        scope_evidence_available = True
    elif "scope" in token:
        granted_scopes = _parse_github_scopes(token.get("scope"))
        scope_evidence_available = True
    else:
        granted_scopes = set()
        scope_evidence_available = False
    accepted_scopes = _parse_github_scopes(
        headers.get("X-Accepted-OAuth-Scopes")
    )
    remaining = headers.get("X-RateLimit-Remaining", "")
    retry_after = headers.get("Retry-After", "")
    sso_required = bool(headers.get("X-GitHub-SSO"))

    logger.warning(
        "GitHub API request failed "
        "(path=%s, status=%s, granted_scopes=%s, accepted_scopes=%s, "
        "rate_limit_remaining=%s, retry_after_set=%s, sso_required=%s, "
        "request_id=%s)",
        path,
        status_code,
        ",".join(sorted(granted_scopes)) or "unknown",
        ",".join(sorted(accepted_scopes)) or "unknown",
        remaining if remaining.isdigit() else "unknown",
        bool(retry_after),
        sso_required,
        headers.get("X-GitHub-Request-Id", "unknown"),
    )

    if status_code == 429:
        return "github_rate_limited"
    if status_code == 401:
        return "github_auth_failed"
    if status_code == 403:
        if remaining == "0" or retry_after:
            return "github_rate_limited"
        if sso_required:
            return "github_sso_required"
        required_scope = (
            "user:email" if path.rstrip("/").endswith("/user/emails") else "read:user"
        )
        if scope_evidence_available and required_scope not in granted_scopes:
            return "github_permission_required"
        return "github_forbidden"
    return "provider_error"


async def _fetch_oauth_profile(
    provider: str,
    client,
    token: Mapping[str, object],
) -> OAuthProfile:
    if provider == "github":
        access_token = token.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise OAuthLoginError("provider_token_unavailable")
        logger.info(
            "GitHub OAuth token received (present=%s, token_type=%s, "
            "granted_scopes=%s)",
            True,
            token.get("token_type") or "unknown",
            ",".join(sorted(_parse_github_scopes(token.get("scope")))) or "unknown",
        )

        user_response = await client.get(
            "https://api.github.com/user",
            token=token,
            headers=GITHUB_API_HEADERS,
        )
        logger.info(
            "GitHub profile request completed (status=%s, granted_scopes=%s)",
            user_response.status_code,
            user_response.headers.get("X-OAuth-Scopes", "unknown"),
        )
        user_response.raise_for_status()
        github_user = user_response.json()
        if not isinstance(github_user, dict):
            raise OAuthLoginError("profile_unavailable")

        emails_response = await client.get(
            "https://api.github.com/user/emails",
            token=token,
            headers=GITHUB_API_HEADERS,
        )
        emails_response.raise_for_status()
        emails = emails_response.json()
        if not isinstance(emails, list):
            raise OAuthLoginError("email_unavailable")
        verified_emails = [
            item for item in emails
            if isinstance(item, dict)
            and item.get("verified") is True
            and isinstance(item.get("email"), str)
            and item["email"].strip()
        ]
        if not verified_emails:
            if not emails:
                raise OAuthLoginError("email_unavailable")
            raise OAuthLoginError("email_unverified")
        selected_email = next(
            (item for item in verified_emails if item.get("primary") is True),
            verified_emails[0],
        )
        return _make_oauth_profile(
            github_user.get("id"),
            selected_email.get("email"),
            github_user.get("name") or github_user.get("login"),
            True,
        )

    userinfo = token.get("userinfo")
    if not isinstance(userinfo, Mapping):
        raise OAuthLoginError("profile_unavailable")
    return _make_oauth_profile(
        userinfo.get("sub"),
        userinfo.get("email") or userinfo.get("preferred_username"),
        userinfo.get("name") or userinfo.get("preferred_username"),
        userinfo.get("email_verified") is True,
    )


def _get_or_create_oauth_user(
    db: Session,
    provider: str,
    profile: OAuthProfile,
) -> User:
    account = db.scalar(select(OAuthAccount).where(
        OAuthAccount.provider == provider,
        OAuthAccount.provider_user_id == profile.provider_user_id,
    ))
    if account:
        user = db.get(User, account.user_id)
        if user and user.is_active and not user.is_deleted:
            return user
        raise OAuthLoginError("account_disabled")

    email = str(profile.email).lower()
    user = db.scalar(select(User).where(User.email == email))
    if user:
        if not user.is_active or user.is_deleted:
            raise OAuthLoginError("account_disabled")
        if not profile.email_verified:
            raise OAuthLoginError("email_unverified")
    else:
        user = User(
            email=email,
            full_name=profile.full_name or email.split("@", 1)[0],
            hashed_password=hash_password(secrets.token_urlsafe(48)),
            password_auth_enabled=False,
        )
        db.add(user)
        db.flush()

    db.add(OAuthAccount(
        user_id=user.id,
        provider=provider,
        provider_user_id=profile.provider_user_id,
    ))
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        account = db.scalar(select(OAuthAccount).where(
            OAuthAccount.provider == provider,
            OAuthAccount.provider_user_id == profile.provider_user_id,
        ))
        if account:
            concurrent_user = db.get(User, account.user_id)
            if concurrent_user and concurrent_user.is_active and not concurrent_user.is_deleted:
                return concurrent_user
        raise OAuthLoginError("account_conflict") from error
    return user


def _issue_session_tokens(
    db: Session,
    user: User,
    action: str,
    details: dict | None = None,
) -> dict[str, str]:
    refresh_token = secrets.token_urlsafe(48)
    db.add(RefreshToken(
        user_id=user.id,
        token_hash=hashlib.sha256(refresh_token.encode("utf-8")).hexdigest(),
        expires_at=datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days),
    ))
    db.add(AuditLog(user_id=user.id, action=action, details=details or {}))
    db.commit()
    return {
        "access_token": create_access_token(str(user.id)),
        "refresh_token": refresh_token,
        "token_type": "bearer",
    }


def _password_error(password: str) -> str | None:
    if not any(character.islower() for character in password):
        return "Password must contain a lowercase letter"
    if not any(character.isupper() for character in password):
        return "Password must contain an uppercase letter"
    if not any(character.isdigit() for character in password):
        return "Password must contain a digit"
    return None

def _aware(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _mask_email(email: str) -> str:
    name, _, domain = email.partition("@")
    visible = name[:2] if len(name) > 2 else name[:1]
    return f"{visible}{'*' * max(1, len(name) - len(visible))}@{domain}"


@router.post("/register", status_code=201, dependencies=[Depends(auth_rate_limit("register"))])
def register(payload: Register, db: Session = Depends(get_db)):
    password_error = _password_error(payload.password)
    if password_error:
        raise HTTPException(status_code=422, detail=password_error)
    email = payload.email.lower()
    invitation = None
    if payload.invite_token:
        invitation = organization_service.find_pending_invitation(db, payload.invite_token)
        if invitation.email.lower() != email:
            raise HTTPException(status_code=403, detail="This invitation was sent to a different email address")
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "Email already registered")
    user = User(email=email, full_name=payload.full_name.strip(), hashed_password=hash_password(payload.password))
    db.add(user)
    db.flush()
    db.add(AuditLog(user_id=user.id, action="register", details={"invited": invitation is not None}))
    if invitation is not None:
        organization = organization_service.accept_invitation(db, user, invitation)
        announce_new_member(db, user, invitation, organization.name)
    db.commit()
    db.refresh(user)
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "organization_id": user.organization_id,
        "role": user.role,
    }


def announce_new_member(db: Session, user: User, invitation, organization_name: str) -> None:
    db.add(AuditLog(user_id=user.id, action="invitation_accepted", details={
        "invitation_id": invitation.id, "organization_id": invitation.organization_id,
    }))
    who = user.full_name or user.email
    inviter = db.get(User, invitation.invited_by_id) if invitation.invited_by_id else None
    if inviter is not None and inviter.id != user.id:
        notification_service.notify(
            db, inviter, "invitation_accepted", f"{who} joined {organization_name}",
            f"{user.email} accepted your invitation as {invitation.role.lower()}.", "/admin",
        )
    notification_service.notify_admins(
        db, invitation.organization_id, "member_joined", f"{who} joined {organization_name}",
        f"{user.email} joined as {invitation.role.lower()}.", "/admin",
        exclude_user_ids={user.id, inviter.id if inviter is not None else None},
    )


@router.post("/login", dependencies=[Depends(auth_rate_limit("login"))])
def login(payload: Login, db: Session = Depends(get_db)):
    email = payload.email.lower()
    # Per-account limit too, so one account can't be guessed from many IPs.
    enforce(f"login:email:{email}", limit=settings.auth_rate_limit_per_minute * 2, window_seconds=300)
    user = db.scalar(select(User).where(User.email == email))
    now = datetime.now(timezone.utc)
    locked_until = _aware(user.locked_until) if user else None
    if user and locked_until and locked_until > now:
        minutes = max(1, int((locked_until - now).total_seconds() // 60) + 1)
        raise HTTPException(
            status_code=423,
            detail=f"Too many failed sign-in attempts. This account is locked for {minutes} more minute"
                   f"{'s' if minutes != 1 else ''}; reset your password to unlock it now.",
        )
    if not user or not verify_password(payload.password, user.hashed_password):
        if user is not None:
            _record_failed_login(db, user, now)
        raise HTTPException(401, "Invalid email or password")
    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    return _issue_session_tokens(db, user, "login")


def _record_failed_login(db: Session, user: User, now: datetime) -> None:
    user.failed_login_attempts = (user.failed_login_attempts or 0) + 1
    if user.failed_login_attempts >= settings.login_max_failed_attempts:
        user.failed_login_attempts = 0
        user.locked_until = now + timedelta(minutes=settings.login_lockout_minutes)
        db.add(AuditLog(user_id=user.id, action="account_locked", details={
            "minutes": settings.login_lockout_minutes,
        }))
        notification_service.notify(
            db, user, "security", "Your account was temporarily locked",
            f"After {settings.login_max_failed_attempts} failed sign-in attempts, password sign-in is paused for "
            f"{settings.login_lockout_minutes} minutes. If this wasn't you, reset your password.",
            "/forgot-password",
        )
    else:
        db.add(AuditLog(user_id=user.id, action="login_failed", details={
            "attempt": user.failed_login_attempts,
        }))
    db.commit()


@router.post("/forgot-password", dependencies=[Depends(auth_rate_limit("forgot-password"))])
def forgot_password(payload: ForgotPasswordRequest, request: Request, db: Session = Depends(get_db)):
    email = payload.email.lower()
    response = {
        "detail": "If an account exists for this email, a reset link is on its way. It expires in "
                  f"{settings.password_reset_token_minutes} minutes.",
    }
    try:
        enforce(f"forgot-password:email:{email}", limit=3, window_seconds=900)
    except HTTPException:
        return response  # same answer: don't reveal that the address is being throttled
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not user.is_active or user.is_deleted:
        return response
    now = datetime.now(timezone.utc)
    db.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.user_id == user.id, PasswordResetToken.used_at.is_(None))
        .values(used_at=now)
        .execution_options(synchronize_session=False)
    )
    token = secrets.token_urlsafe(32)
    db.add(PasswordResetToken(
        user_id=user.id,
        token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
        expires_at=now + timedelta(minutes=settings.password_reset_token_minutes),
        requested_ip=client_ip(request),
    ))
    db.add(AuditLog(user_id=user.id, action="password_reset_requested", details={}))
    db.commit()
    reset_url = f"{settings.frontend_url.rstrip('/')}/reset-password?{urlencode({'token': token})}"
    email_service.send_password_reset(user.email, user.full_name, reset_url)
    return response


def _valid_reset_token(db: Session, token: str) -> tuple[PasswordResetToken, User]:
    invalid = HTTPException(status_code=400, detail="This reset link is invalid or has expired. Request a new one.")
    stored = db.scalar(select(PasswordResetToken).where(
        PasswordResetToken.token_hash == hashlib.sha256(token.encode("utf-8")).hexdigest(),
    ))
    if stored is None or stored.used_at is not None or _aware(stored.expires_at) <= datetime.now(timezone.utc):
        raise invalid
    user = db.get(User, stored.user_id)
    if user is None or not user.is_active or user.is_deleted:
        raise invalid
    return stored, user


@router.post("/reset-password/verify", dependencies=[Depends(auth_rate_limit("reset-password"))])
def verify_reset_token(payload: ResetTokenRequest, db: Session = Depends(get_db)):
    _stored, user = _valid_reset_token(db, payload.token)
    return {"valid": True, "email": _mask_email(user.email)}


@router.post("/reset-password", dependencies=[Depends(auth_rate_limit("reset-password"))])
def reset_password(payload: ResetPasswordRequest, db: Session = Depends(get_db)):
    stored, user = _valid_reset_token(db, payload.token)
    password_error = _password_error(payload.new_password)
    if password_error:
        raise HTTPException(status_code=422, detail=password_error)
    now = datetime.now(timezone.utc)
    stored.used_at = now
    user.hashed_password = hash_password(payload.new_password)
    user.password_auth_enabled = True
    user.failed_login_attempts = 0
    user.locked_until = None
    # Sign out every existing session: whoever knew the old password is out.
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked.is_(False))
        .values(revoked=True)
        .execution_options(synchronize_session=False)
    )
    db.add(AuditLog(user_id=user.id, action="password_reset", details={}))
    notification_service.notify(
        db, user, "security", "Your password was reset",
        "Your password was changed with a reset link and other sessions were signed out. "
        "If this wasn't you, contact your administrator.",
    )
    db.commit()
    return {"detail": "Your password has been reset. You can sign in with the new password."}


@router.post("/refresh", dependencies=[Depends(auth_rate_limit("refresh", limit=30))])
def refresh(payload: RefreshRequest, db: Session = Depends(get_db)):
    token_hash = hashlib.sha256(payload.refresh_token.encode("utf-8")).hexdigest()
    stored = db.scalar(select(RefreshToken).where(
        RefreshToken.token_hash == token_hash,
        RefreshToken.revoked.is_(False),
    ))
    if not stored or stored.expires_at.replace(tzinfo=timezone.utc) <= datetime.now(timezone.utc):
        raise HTTPException(status_code=401, detail="Refresh token is invalid or expired")
    user = db.scalar(select(User).where(User.id == stored.user_id, User.is_active.is_(True)))
    if not user:
        raise HTTPException(status_code=401, detail="User is inactive or missing")

    stored.revoked = True
    replacement = secrets.token_urlsafe(48)
    db.add(RefreshToken(
        user_id=user.id,
        token_hash=hashlib.sha256(replacement.encode("utf-8")).hexdigest(),
        expires_at=datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days),
    ))
    db.add(AuditLog(user_id=user.id, action="refresh", details={}))
    db.commit()
    return {
        "access_token": create_access_token(str(user.id)),
        "refresh_token": replacement,
        "token_type": "bearer",
    }


@router.post("/logout", status_code=204)
def logout(payload: RefreshRequest | None = None, db: Session = Depends(get_db), user=Depends(current_user)):
    if payload:
        token_hash = hashlib.sha256(payload.refresh_token.encode("utf-8")).hexdigest()
        stored = db.scalar(select(RefreshToken).where(
            RefreshToken.token_hash == token_hash,
            RefreshToken.user_id == user.id,
        ))
        if stored:
            stored.revoked = True
    db.add(AuditLog(user_id=user.id, action="logout", details={}))
    db.commit()


@router.get("/me")
def me(user=Depends(current_user)):
    return _profile_response(user)


@router.patch("/me")
def update_profile(
    payload: ProfileUpdate,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    full_name = payload.full_name.strip()
    if not full_name:
        raise HTTPException(status_code=422, detail="Full name cannot be empty")
    user.full_name = full_name
    db.add(AuditLog(
        user_id=user.id,
        action="profile_updated",
        details={"fields": ["full_name"]},
    ))
    db.commit()
    db.refresh(user)
    return _profile_response(user)


@router.post("/me/password")
def update_password(
    payload: PasswordUpdate,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    password_error = _password_error(payload.new_password)
    if password_error:
        raise HTTPException(status_code=422, detail=password_error)
    if user.password_auth_enabled and (
        not payload.current_password
        or not verify_password(payload.current_password, user.hashed_password)
    ):
        raise HTTPException(status_code=401, detail="Current password is incorrect")

    action = "password_changed" if user.password_auth_enabled else "password_set"
    user.hashed_password = hash_password(payload.new_password)
    user.password_auth_enabled = True
    db.add(AuditLog(user_id=user.id, action=action, details={}))
    notification_service.notify(
        db, user, "security",
        "Your password was changed" if action == "password_changed" else "A password was added to your account",
        "If this wasn't you, reset your password right away.", "/settings",
    )
    db.commit()
    db.refresh(user)
    return _profile_response(user)


@router.get("/me/avatar", include_in_schema=False)
def get_profile_avatar(user=Depends(current_user)):
    if not user.avatar_filename:
        raise HTTPException(status_code=404, detail="Profile photo not found")
    path = _avatar_path(user.avatar_filename)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Profile photo not found")
    media_types = {
        ".jpg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }
    return FileResponse(
        path,
        media_type=media_types[path.suffix],
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/me/avatar")
def upload_profile_avatar(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    # Sync endpoint so the blocking DB/file work runs in the threadpool
    # instead of on the event loop.
    data = file.file.read(MAX_AVATAR_BYTES + 1)
    file.file.close()
    if len(data) > MAX_AVATAR_BYTES:
        raise HTTPException(status_code=413, detail="Profile photo must be 5 MB or smaller")
    extension = _avatar_extension(data)
    if extension is None:
        raise HTTPException(
            status_code=415,
            detail="Profile photo must be a valid PNG, JPEG, or WebP image",
        )

    directory = Path(settings.upload_dir) / "avatars"
    filename = f"{uuid4().hex}{extension}"
    target = directory / filename
    try:
        directory.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    except OSError as error:
        logger.exception("Could not save profile photo for user %s", user.id)
        raise HTTPException(status_code=500, detail="Could not save profile photo") from error

    old_filename = user.avatar_filename
    user.avatar_filename = filename
    db.add(AuditLog(
        user_id=user.id,
        action="profile_photo_updated",
        details={},
    ))
    try:
        db.commit()
    except SQLAlchemyError as error:
        db.rollback()
        try:
            target.unlink(missing_ok=True)
        except OSError:
            logger.exception("Could not clean up an uncommitted profile photo")
        raise HTTPException(status_code=500, detail="Could not update profile photo") from error

    _delete_avatar_file(old_filename)
    db.refresh(user)
    return _profile_response(user)


@router.delete("/me/avatar", status_code=204)
def delete_profile_avatar(
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    old_filename = user.avatar_filename
    if old_filename:
        user.avatar_filename = None
        db.add(AuditLog(
            user_id=user.id,
            action="profile_photo_removed",
            details={},
        ))
        db.commit()
        _delete_avatar_file(old_filename)


@router.get("/oauth/{provider}/start", include_in_schema=False)
async def oauth_start(provider: str, request: Request):
    if provider not in OAUTH_PROVIDERS:
        return _oauth_login_redirect("unsupported_provider", "unknown")
    client = get_oauth_client(provider)
    if client is None:
        return _oauth_login_redirect("not_configured", provider)

    callback_url = (
        f"{settings.backend_url.rstrip('/')}/api/v1/auth/oauth/"
        f"{provider}/callback"
    )
    if provider == "github" and settings.github_redirect_uri.strip():
        callback_url = settings.github_redirect_uri.strip()
    try:
        redirect_options = (
            {"scope": GITHUB_OAUTH_SCOPE} if provider == "github" else {}
        )
        return await client.authorize_redirect(
            request,
            callback_url,
            **redirect_options,
        )
    except (OAuthError, httpx.HTTPError, authlib_httpx.HTTPError):
        logger.exception("Could not start OAuth sign-in for provider %s", provider)
        return _oauth_login_redirect("provider_error", provider)


@router.get("/oauth/{provider}/callback", include_in_schema=False)
async def oauth_callback(
    provider: str,
    request: Request,
    db: Session = Depends(get_db),
):
    if provider not in OAUTH_PROVIDERS:
        return _oauth_login_redirect("unsupported_provider", "unknown")
    client = get_oauth_client(provider)
    if client is None:
        return _oauth_login_redirect("not_configured", provider)

    stage = "token_exchange"
    token: Mapping[str, object] = {}
    try:
        token = await client.authorize_access_token(request)
        stage = "profile_fetch"
        profile = await _fetch_oauth_profile(provider, client, token)
        stage = "user_persistence"
        user = _get_or_create_oauth_user(db, provider, profile)
    except OAuthLoginError as error:
        return _oauth_login_redirect(error.code, provider)
    except OAuthError as error:
        if error.error == "access_denied":
            return _oauth_login_redirect("cancelled", provider)
        logger.warning(
            "OAuth callback failed for provider %s during %s "
            "(exception=%s, oauth_error=%s)",
            provider,
            stage,
            type(error).__name__,
            error.error,
        )
        return _oauth_login_redirect("provider_error", provider)
    except (httpx.HTTPStatusError, authlib_httpx.HTTPStatusError) as error:
        if (
            provider == "github"
            and stage == "profile_fetch"
            and error.request.url.host == "api.github.com"
        ):
            error_code = _log_github_api_error(error, token)
            return _oauth_login_redirect(error_code, provider)

        status_code = (
            error.response.status_code
            if isinstance(
                error,
                (httpx.HTTPStatusError, authlib_httpx.HTTPStatusError),
            )
            else None
        )
        logger.exception(
            "OAuth callback HTTP failure for provider %s during %s "
            "(status=%s)",
            provider,
            stage,
            status_code,
        )
        return _oauth_login_redirect("provider_error", provider)
    except (httpx.HTTPError, authlib_httpx.HTTPError):
        logger.exception(
            "OAuth callback HTTP failure for provider %s during %s",
            provider,
            stage,
        )
        return _oauth_login_redirect("provider_error", provider)

    now = datetime.now(timezone.utc)
    db.execute(delete(OAuthLoginCode).where(
        (OAuthLoginCode.expires_at <= now)
        | OAuthLoginCode.consumed_at.is_not(None)
    ))
    code = secrets.token_urlsafe(32)
    db.add(OAuthLoginCode(
        code_hash=hashlib.sha256(code.encode("utf-8")).hexdigest(),
        user_id=user.id,
        provider=provider,
        expires_at=now + timedelta(minutes=5),
    ))
    db.commit()
    query = urlencode({"code": code})
    return RedirectResponse(
        url=f"{settings.frontend_url.rstrip('/')}/oauth/callback?{query}",
        status_code=303,
    )


@router.post("/oauth/exchange")
def oauth_exchange(
    payload: OAuthExchangeRequest,
    db: Session = Depends(get_db),
):
    code_hash = hashlib.sha256(payload.code.encode("utf-8")).hexdigest()
    login_code = db.scalar(
        select(OAuthLoginCode)
        .where(
            OAuthLoginCode.code_hash == code_hash,
            OAuthLoginCode.consumed_at.is_(None),
        )
        .with_for_update()
    )
    if login_code is None:
        raise HTTPException(status_code=401, detail="OAuth sign-in code is invalid or already used")

    now = datetime.now(timezone.utc)
    expires_at = login_code.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        raise HTTPException(status_code=401, detail="OAuth sign-in code has expired")

    user = db.get(User, login_code.user_id)
    if user is None or not user.is_active or user.is_deleted:
        raise HTTPException(status_code=401, detail="User account is inactive or unavailable")

    claimed_code = db.execute(
        update(OAuthLoginCode)
        .execution_options(synchronize_session=False)
        .where(
            OAuthLoginCode.id == login_code.id,
            OAuthLoginCode.consumed_at.is_(None),
            OAuthLoginCode.expires_at > now,
        )
        .values(consumed_at=now)
    )
    if claimed_code.rowcount != 1:
        raise HTTPException(
            status_code=401,
            detail="OAuth sign-in code is invalid, expired, or already used",
        )

    user.last_login_at = now
    return _issue_session_tokens(
        db,
        user,
        "oauth_login",
        details={"provider": login_code.provider},
    )
