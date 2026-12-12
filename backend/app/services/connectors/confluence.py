"""Confluence Cloud: the pages of a space, stored as HTML (REST API v1 with an API token)."""
from __future__ import annotations

import base64
import html
from typing import Iterator
from urllib.parse import urljoin

from app.services.connectors.base import ConnectorError, FetchedFile, Field, Provider, RemoteItem, parse_time
from app.services.url_import import safe_filename


class ConfluenceProvider(Provider):
    kind = "confluence"
    label = "Confluence"
    description = "Pages of a Confluence Cloud space."
    help = (
        "Create an API token at id.atlassian.com/manage-profile/security/api-tokens and enter it with the email "
        "address of that Atlassian account. The site URL is https://<your-domain>.atlassian.net; the space key is shown "
        "in the space's URL (…/wiki/spaces/<KEY>/…). The connector sees only pages that account can read."
    )
    config_fields = (
        Field("base_url", "Site URL", kind="url", required=True, placeholder="https://your-domain.atlassian.net"),
        Field("space_key", "Space key", required=True, placeholder="ENG"),
        Field("max_items", "Maximum pages per sync", kind="number", default=500),
    )
    credential_fields = (
        Field("email", "Atlassian account email", required=True, placeholder="you@company.com"),
        Field("api_token", "API token", kind="password", required=True),
    )

    @classmethod
    def clean_config(cls, config: dict) -> dict:
        cleaned = super().clean_config(config)
        base = str(cleaned.get("base_url", "")).rstrip("/")
        if base.endswith("/wiki"):
            base = base[:-5]
        if not base.startswith("https://"):
            raise ConnectorError("The site URL must start with https://")
        cleaned["base_url"] = base
        return cleaned

    def auth_headers(self) -> dict:
        pair = f"{self.credentials.get('email', '')}:{self.credentials.get('api_token', '')}".encode()
        return {"Authorization": "Basic " + base64.b64encode(pair).decode(), "Accept": "application/json"}

    @property
    def _api(self) -> str:
        return f"{self.config['base_url']}/wiki/rest/api"

    def test(self) -> str:
        space = self.request("GET", f"{self._api}/space/{self.config['space_key']}").json()
        return f"Connected to space “{space.get('name') or self.config['space_key']}”"

    def list_items(self) -> Iterator[RemoteItem]:
        url: str | None = f"{self._api}/content"
        params: dict | None = {"spaceKey": self.config["space_key"], "type": "page", "limit": "50", "expand": "version"}
        count = 0
        while url:
            body = self.request("GET", url, params=params).json()
            for page in body.get("results", []):
                links = page.get("_links", {})
                yield RemoteItem(
                    external_id=str(page["id"]),
                    name=safe_filename(page.get("title") or f"Page {page['id']}", ".html"),
                    modified_at=parse_time((page.get("version") or {}).get("when")),
                    url=urljoin(self.config["base_url"] + "/wiki/", links["webui"].lstrip("/")) if links.get("webui") else None,
                )
                count += 1
                if count >= self.max_items():
                    return
            following = (body.get("_links") or {}).get("next")
            url = urljoin(self.config["base_url"] + "/wiki/", following.lstrip("/")) if following else None
            params = None  # the next link carries them

    def fetch(self, item: RemoteItem) -> FetchedFile:
        page = self.request("GET", f"{self._api}/content/{item.external_id}", params={"expand": "body.storage,version"}).json()
        title = html.escape(page.get("title") or item.name)
        body = ((page.get("body") or {}).get("storage") or {}).get("value", "")
        document = f"<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>{title}</title></head><body><h1>{title}</h1>{body}</body></html>"
        return FetchedFile(item.name, document.encode("utf-8"), "text/html")
