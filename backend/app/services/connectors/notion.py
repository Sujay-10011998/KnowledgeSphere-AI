"""Notion: pages shared with an internal integration, converted to Markdown."""
from __future__ import annotations

from typing import Iterator

from app.services.connectors.base import FetchedFile, Field, Provider, RemoteItem, parse_time
from app.services.url_import import safe_filename

API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
MAX_DEPTH = 4
MAX_BLOCKS = 5000


def rich_text(items: list | None) -> str:
    return "".join(str(item.get("plain_text") or "") for item in items or [])


def page_title(page: dict) -> str:
    for prop in (page.get("properties") or {}).values():
        if prop.get("type") == "title":
            title = rich_text(prop.get("title"))
            if title.strip():
                return title.strip()
    return "Untitled"


def block_markdown(block: dict) -> str:
    kind = block.get("type", "")
    value = block.get(kind) or {}
    text = rich_text(value.get("rich_text"))
    if kind == "heading_1":
        return f"# {text}"
    if kind == "heading_2":
        return f"## {text}"
    if kind == "heading_3":
        return f"### {text}"
    if kind in {"bulleted_list_item", "toggle"}:
        return f"- {text}"
    if kind == "numbered_list_item":
        return f"1. {text}"
    if kind == "to_do":
        return f"- [{'x' if value.get('checked') else ' '}] {text}"
    if kind == "quote":
        return f"> {text}"
    if kind == "callout":
        return f"> {text}"
    if kind == "code":
        return f"```{value.get('language') or ''}\n{text}\n```"
    if kind == "divider":
        return "---"
    if kind == "table_row":
        return "| " + " | ".join(rich_text(cell) for cell in value.get("cells") or []) + " |"
    if kind == "child_page":
        return f"## {value.get('title') or ''}"
    if kind in {"bookmark", "embed", "link_preview"}:
        return value.get("url") or ""
    return text


class NotionProvider(Provider):
    kind = "notion"
    label = "Notion"
    description = "Pages shared with a Notion integration, as Markdown."
    help = (
        "Create an internal integration at notion.so/my-integrations (read content capability), copy its "
        "\"Internal Integration Secret\" (starts with ntn_ or secret_), then open each top-level page to import and "
        "choose ••• → Connections → add the integration; its sub-pages are included. Optionally limit the sync to "
        "some pages by listing their IDs (the 32-character code at the end of a page URL)."
    )
    config_fields = (
        Field("page_ids", "Only these pages (optional)", kind="textarea", placeholder="One page ID per line; empty = every shared page"),
        Field("max_items", "Maximum pages per sync", kind="number", default=500),
    )
    credential_fields = (
        Field("api_token", "Integration secret", kind="password", required=True, placeholder="ntn_…"),
    )

    def auth_headers(self) -> dict:
        return {"Authorization": f"Bearer {self.credentials.get('api_token', '')}", "Notion-Version": NOTION_VERSION}

    def _page_ids(self) -> list[str]:
        raw = str(self.config.get("page_ids") or "")
        ids = []
        for line in raw.replace(",", "\n").splitlines():
            line = line.strip().rstrip("/")
            if line:
                ids.append(line.rsplit("-", 1)[-1].rsplit("/", 1)[-1].split("?")[0])
        return ids

    def test(self) -> str:
        me = self.request("GET", f"{API}/users/me").json()
        name = me.get("name") or "integration"
        first = self.request("POST", f"{API}/search", json={"filter": {"property": "object", "value": "page"}, "page_size": 1}).json()
        shared = "pages are shared with it" if first.get("results") else "no pages are shared with it yet"
        return f"Connected as {name}; {shared}"

    def _pages(self) -> Iterator[dict]:
        ids = self._page_ids()
        if ids:
            for page_id in ids:
                yield self.request("GET", f"{API}/pages/{page_id}").json()
            return
        cursor = None
        while True:
            body = {"filter": {"property": "object", "value": "page"}, "page_size": 100}
            if cursor:
                body["start_cursor"] = cursor
            result = self.request("POST", f"{API}/search", json=body).json()
            yield from result.get("results", [])
            if not result.get("has_more"):
                return
            cursor = result.get("next_cursor")

    def list_items(self) -> Iterator[RemoteItem]:
        count = 0
        for page in self._pages():
            if page.get("archived") or page.get("in_trash"):
                continue
            yield RemoteItem(
                external_id=page["id"],
                name=safe_filename(page_title(page), ".md"),
                modified_at=parse_time(page.get("last_edited_time")),
                url=page.get("url"),
                extra={"title": page_title(page)},
            )
            count += 1
            if count >= self.max_items():
                return

    def _blocks(self, block_id: str, depth: int, lines: list[str]) -> None:
        cursor = None
        while len(lines) < MAX_BLOCKS:
            params = {"page_size": "100"}
            if cursor:
                params["start_cursor"] = cursor
            body = self.request("GET", f"{API}/blocks/{block_id}/children", params=params).json()
            for block in body.get("results", []):
                line = block_markdown(block)
                if line:
                    lines.append(("  " * depth if block.get("type", "").endswith("list_item") else "") + line)
                # Sub-pages are synced as their own documents.
                if block.get("has_children") and block.get("type") != "child_page" and depth < MAX_DEPTH:
                    self._blocks(block["id"], depth + 1, lines)
            if not body.get("has_more"):
                return
            cursor = body.get("next_cursor")

    def fetch(self, item: RemoteItem) -> FetchedFile:
        lines: list[str] = [f"# {item.extra.get('title') or item.name}"]
        self._blocks(item.external_id, 0, lines)
        return FetchedFile(item.name, "\n\n".join(lines).encode("utf-8"), "text/markdown")
