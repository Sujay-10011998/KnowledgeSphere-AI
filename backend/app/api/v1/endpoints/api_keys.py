"""Personal API keys for the public API.

A key is shown in full once, when it is created; only its SHA-256 hash and a
short prefix (to recognise it in the list) are stored. Send it as
`Authorization: Bearer ks_...` or `X-API-Key: ks_...`; it acts as its owner.
"""
from datetime import datetime, timezone
import secrets

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import API_KEY_PREFIX, current_user, hash_api_key
from app.core.database import get_db
from app.models.audit_log import AuditLog
from app.models.platform import ApiKey

router = APIRouter(prefix="/api-keys", tags=["API keys"])

MAX_ACTIVE_KEYS = 25
PREFIX_LENGTH = len(API_KEY_PREFIX) + 8  # "ks_" + 8 characters, shown in the list


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


def generate_api_key() -> str:
    return API_KEY_PREFIX + secrets.token_urlsafe(32)


def _out(key: ApiKey) -> dict:
    return {
        "id": key.id,
        "name": key.name,
        "prefix": key.prefix,
        "scopes": key.scopes or [],
        "created_at": key.created_at,
        "last_used_at": key.last_used_at,
        "revoked_at": key.revoked_at,
        "active": key.revoked_at is None,
    }


@router.get("")
def list_api_keys(db: Session = Depends(get_db), user=Depends(current_user)):
    keys = db.scalars(select(ApiKey).where(ApiKey.user_id == user.id).order_by(ApiKey.id.desc())).all()
    return [_out(key) for key in keys]


@router.post("", status_code=201)
def create_api_key(payload: ApiKeyCreate, db: Session = Depends(get_db), user=Depends(current_user)):
    """Create a key. The response's `key` is the only time the full key is shown."""
    active = db.scalar(select(func.count(ApiKey.id)).where(ApiKey.user_id == user.id, ApiKey.revoked_at.is_(None))) or 0
    if active >= MAX_ACTIVE_KEYS:
        raise HTTPException(409, f"You already have {MAX_ACTIVE_KEYS} active API keys; revoke one first")
    key = generate_api_key()
    record = ApiKey(
        user_id=user.id,
        organization_id=user.organization_id,
        name=payload.name.strip(),
        prefix=key[:PREFIX_LENGTH],
        key_hash=hash_api_key(key),
        scopes=["read", "write"],
    )
    db.add(record)
    db.flush()
    db.add(AuditLog(user_id=user.id, action="api_key_created", details={"api_key_id": record.id, "prefix": record.prefix}))
    db.commit()
    db.refresh(record)
    return {**_out(record), "key": key}


@router.delete("/{key_id}", status_code=204)
def revoke_api_key(key_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    record = db.get(ApiKey, key_id)
    if record is None or record.user_id != user.id:
        raise HTTPException(404, "API key not found")
    if record.revoked_at is None:
        record.revoked_at = datetime.now(timezone.utc)
        db.add(AuditLog(user_id=user.id, action="api_key_revoked", details={"api_key_id": record.id, "prefix": record.prefix}))
        db.commit()
    return Response(status_code=204)
