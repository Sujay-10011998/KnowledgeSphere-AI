"""The provider interface every connector implements.

A provider lists the items of a source (files, pages, channels...) as
``RemoteItem`` (stable external id, file name, modified time) and fetches one
item's content as bytes under a supported file name. Syncing (documents,
versions, knowledge bases) is the same for every provider: see ``sync.py``.

All HTTP goes through ``make_client`` so tests can swap in an
``httpx.MockTransport``; no provider opens its own connection.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterator

import httpx

USER_AGENT = "KnowledgeSphere-Connector/1.0"
TIMEOUT = httpx.Timeout(60.0, connect=15.0)
DEFAULT_MAX_ITEMS = 500
HARD_MAX_ITEMS = 5000


class ConnectorError(RuntimeError):
    """A problem the admin can act on (bad token, missing folder...); the message is shown as is."""


def make_client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT, follow_redirects=True, headers={"User-Agent": USER_AGENT})


@dataclass(frozen=True)
class Field:
    """One setting in the connector form (rendered by the frontend from /connectors/kinds)."""

    key: str
    label: str
    kind: str = "text"  # text | password | number | textarea | boolean | url
    required: bool = False
    placeholder: str = ""
    help: str = ""
    default: Any = None

    def to_dict(self) -> dict:
        return {
            "key": self.key, "label": self.label, "kind": self.kind, "required": self.required,
            "placeholder": self.placeholder, "help": self.help, "default": self.default,
        }


@dataclass
class RemoteItem:
    external_id: str
    name: str  # file name with a supported extension
    modified_at: datetime | None = None
    url: str | None = None
    size: int | None = None
    extra: dict = field(default_factory=dict)


@dataclass
class FetchedFile:
    filename: str
    data: bytes
    content_type: str | None = None


def parse_time(value: str | float | int | None) -> datetime | None:
    """ISO 8601 strings (with Z or offset) or Unix seconds → aware UTC datetime."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)) or str(value).replace(".", "", 1).isdigit():
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        text = str(value).strip().replace("Z", "+00:00")
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError, OSError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


class Provider(ABC):
    kind: str = ""
    label: str = ""
    description: str = ""
    # How to get the token, shown in the connector form (no OAuth redirect: the admin pastes tokens).
    help: str = ""
    config_fields: tuple[Field, ...] = ()
    credential_fields: tuple[Field, ...] = ()

    def __init__(self, config: dict, credentials: dict, client: httpx.Client | None = None) -> None:
        self.config = config or {}
        self.credentials = credentials or {}
        self.client = client or make_client()
        # Set when a token was refreshed during the run, so the new one can be stored.
        self.updated_credentials: dict | None = None

    # ------------------------------------------------------------ settings

    @classmethod
    def describe(cls) -> dict:
        return {
            "kind": cls.kind,
            "label": cls.label,
            "description": cls.description,
            "help": cls.help,
            "config_fields": [item.to_dict() for item in cls.config_fields],
            "credential_fields": [item.to_dict() for item in cls.credential_fields],
        }

    @classmethod
    def clean_config(cls, config: dict) -> dict:
        """Keep known keys, coerce types, check required ones."""
        cleaned: dict = {}
        for item in cls.config_fields:
            value = (config or {}).get(item.key, item.default)
            if isinstance(value, str):
                value = value.strip()
            if item.kind == "number" and value not in (None, ""):
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    raise ConnectorError(f"{item.label} must be a whole number") from None
            if item.kind == "boolean":
                value = bool(value) and str(value).lower() not in {"false", "0", "no"}
            if item.required and value in (None, ""):
                raise ConnectorError(f"{item.label} is required")
            if value not in (None, ""):
                cleaned[item.key] = value
        return cleaned

    @classmethod
    def check_credentials(cls, credentials: dict) -> None:
        for item in cls.credential_fields:
            if item.required and not str(credentials.get(item.key) or "").strip():
                raise ConnectorError(f"{item.label} is required")

    def max_items(self) -> int:
        try:
            value = int(self.config.get("max_items") or DEFAULT_MAX_ITEMS)
        except (TypeError, ValueError):
            value = DEFAULT_MAX_ITEMS
        return max(1, min(value, HARD_MAX_ITEMS))

    # ------------------------------------------------------------- HTTP

    def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        """One API call with the provider's auth; a refreshed token is retried once."""
        response = self._send(method, url, **kwargs)
        if response.status_code == 401 and self.refresh_token():
            response = self._send(method, url, **kwargs)
        self.raise_for_status(response)
        return response

    def _send(self, method: str, url: str, **kwargs) -> httpx.Response:
        headers = {**self.auth_headers(), **kwargs.pop("headers", {})}
        try:
            return self.client.request(method, url, headers=headers, **kwargs)
        except httpx.TimeoutException as exc:
            raise ConnectorError(f"{self.label} did not answer in time") from exc
        except httpx.HTTPError as exc:
            raise ConnectorError(f"Could not reach {self.label}: {exc.__class__.__name__}") from exc

    def raise_for_status(self, response: httpx.Response) -> None:
        if response.status_code < 400:
            return
        if response.status_code in {401, 403}:
            raise ConnectorError(
                f"{self.label} refused the credentials (HTTP {response.status_code}). "
                "The token may have expired or lack permission; paste a new one."
            )
        if response.status_code == 404:
            raise ConnectorError(f"{self.label} could not find the configured item (HTTP 404). Check the settings.")
        if response.status_code == 429:
            raise ConnectorError(f"{self.label} is rate limiting requests (HTTP 429). The next sync will retry.")
        raise ConnectorError(f"{self.label} answered with HTTP {response.status_code}: {response.text[:200]}")

    def auth_headers(self) -> dict:
        return {}

    def refresh_token(self) -> bool:
        """Get a new access token with a refresh token; True when one was obtained."""
        return False

    # ----------------------------------------------------------- contract

    @abstractmethod
    def test(self) -> str:
        """Check the credentials and settings; return a short description (account, folder...)."""

    @abstractmethod
    def list_items(self) -> Iterator[RemoteItem]:
        """Every item to sync (at most max_items)."""

    @abstractmethod
    def fetch(self, item: RemoteItem) -> FetchedFile:
        """The item's content as a file the document pipeline can read."""

    def close(self) -> None:
        self.client.close()
