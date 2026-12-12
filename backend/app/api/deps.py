"""Authentication dependencies.

`current_user` accepts either a JWT access token (`Authorization: Bearer <jwt>`)
or a personal API key (`Authorization: Bearer ks_...` or `X-API-Key: ks_...`),
see app/api/v1/endpoints/api_keys.py. API keys act as the user who created them.
"""
from datetime import datetime, timedelta, timezone
import hashlib

from fastapi import Depends, HTTPException
from fastapi.security import APIKeyHeader, OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.jwt import decode_token
from app.models.user import User

API_KEY_PREFIX = "ks_"
# last_used_at is written at most this often per key (avoids a write per request).
LAST_USED_RESOLUTION = timedelta(minutes=1)

oauth2 = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False, description="Personal API key (ks_...)")


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _as_utc(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _user_from_api_key(db: Session, key: str) -> User:
    from app.models.platform import ApiKey

    record = db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_api_key(key.strip())))
    if record is None:
        raise HTTPException(401, "Invalid API key", headers={"WWW-Authenticate": "Bearer"})
    if record.revoked_at is not None:
        raise HTTPException(401, "This API key has been revoked", headers={"WWW-Authenticate": "Bearer"})
    user = db.scalar(select(User).where(User.id == record.user_id, User.is_active.is_(True)))
    if not user:
        raise HTTPException(401, "User inactive or missing")
    now = datetime.now(timezone.utc)
    last_used = _as_utc(record.last_used_at)
    if last_used is None or now - last_used >= LAST_USED_RESOLUTION:
        record.last_used_at = now
        db.commit()
    return user


def current_user(
    token: str | None = Depends(oauth2),
    api_key: str | None = Depends(api_key_header),
    db: Session = Depends(get_db),
):
    if api_key and api_key.strip():
        return _user_from_api_key(db, api_key)
    if token and token.startswith(API_KEY_PREFIX):
        return _user_from_api_key(db, token)
    if not token:
        raise HTTPException(401, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})
    try:
        uid = int(decode_token(token)["sub"])
    except Exception:
        raise HTTPException(401, "Invalid or expired token")
    user = db.scalar(select(User).where(User.id == uid, User.is_active.is_(True)))
    if not user:
        raise HTTPException(401, "User inactive or missing")
    return user
