"""Encryption at rest for credentials the app stores (connector tokens).

Fernet (AES-128-CBC + HMAC-SHA256) with the key from SECRETS_ENCRYPTION_KEY.
That setting may be a Fernet key (32 url-safe base64 bytes) or any passphrase;
when it is empty the key is derived from JWT_SECRET_KEY, so rotating the JWT
secret without setting SECRETS_ENCRYPTION_KEY makes stored tokens unreadable
(the admin pastes them again).
"""
from __future__ import annotations

import base64
from hashlib import sha256
import json

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


class SecretDecryptionError(RuntimeError):
    """The stored secret cannot be decrypted with the current key."""


def _key() -> bytes:
    configured = (settings.secrets_encryption_key or "").strip()
    if configured:
        try:
            raw = base64.urlsafe_b64decode(configured.encode())
            if len(raw) == 32:
                return configured.encode()
        except (ValueError, TypeError):
            pass
        material = configured
    else:
        material = f"knowledgesphere-secrets:{settings.jwt_secret_key}"
    return base64.urlsafe_b64encode(sha256(material.encode("utf-8")).digest())


def encrypt(value: str) -> str:
    return Fernet(_key()).encrypt(value.encode("utf-8")).decode("ascii")


def decrypt(token: str) -> str:
    try:
        return Fernet(_key()).decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise SecretDecryptionError(
            "Stored credentials can't be decrypted (the encryption key changed). Enter the credentials again."
        ) from exc


def encrypt_json(values: dict) -> str:
    return encrypt(json.dumps(values, separators=(",", ":")))


def decrypt_json(token: str | None) -> dict:
    if not token:
        return {}
    value = json.loads(decrypt(token))
    return value if isinstance(value, dict) else {}


def mask(value: str | None) -> str:
    """A hint that shows a secret is set without revealing it: '••••abcd'."""
    if not value:
        return ""
    value = str(value)
    return "••••" + value[-4:] if len(value) > 8 else "••••"
