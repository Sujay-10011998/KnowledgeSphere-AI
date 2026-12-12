"""Website: pages of one site, crawled from a start URL (same host, depth and page limits, robots.txt)."""
from __future__ import annotations

from html.parser import HTMLParser
from typing import Iterator
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from app.services import url_import
from app.services.connectors.base import ConnectorError, FetchedFile, Field, Provider, RemoteItem
from app.services.url_import import UrlImportError

HARD_MAX_PAGES = 500
HARD_MAX_DEPTH = 5
SKIP_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".css", ".js", ".zip", ".gz", ".tar", ".exe", ".dmg",
    ".mp3", ".mp4", ".mov", ".avi", ".woff", ".woff2", ".ttf",
)


class _LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.nofollow = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "a" and values.get("href"):
            if "nofollow" not in (values.get("rel") or ""):
                self.links.append(values["href"])
        elif tag == "meta" and (values.get("name") or "").lower() == "robots" and "nofollow" in (values.get("content") or "").lower():
            self.nofollow = True


def page_links(html: bytes, base_url: str) -> list[str]:
    parser = _LinkParser()
    try:
        parser.feed(html.decode("utf-8", errors="replace"))
    except Exception:
        return []
    if parser.nofollow:
        return []
    links = []
    for href in parser.links:
        href = href.strip()
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        try:
            links.append(url_import.normalize_url(urljoin(base_url, href)))
        except UrlImportError:
            continue
    return links


class WebsiteProvider(Provider):
    kind = "website"
    label = "Website"
    description = "Pages of one website, followed from a start URL (same host only)."
    help = (
        "No token needed: enter the page to start from. Links are followed only on the same host and below the "
        "start path (optional), up to the depth and page limits; robots.txt is respected. Only public sites can be "
        "crawled (internal network addresses are blocked)."
    )
    config_fields = (
        Field("start_url", "Start URL", kind="url", required=True, placeholder="https://docs.example.com/handbook/"),
        Field("max_pages", "Maximum pages", kind="number", default=50),
        Field("max_depth", "Link depth", kind="number", default=2, help="0 = only the start page"),
        Field("same_path_only", "Stay under the start path", kind="boolean", default=True),
    )
    credential_fields = ()

    def __init__(self, config: dict, credentials: dict, client=None) -> None:
        # Pages are fetched with the URL-import client: redirects are checked hop by hop (SSRF).
        super().__init__(config, credentials, client or url_import.make_client())
        self._pages: dict[str, url_import.FetchedPage] = {}
        self._robots: RobotFileParser | None = None

    @classmethod
    def clean_config(cls, config: dict) -> dict:
        cleaned = super().clean_config(config)
        try:
            cleaned["start_url"] = url_import.normalize_url(cleaned["start_url"])
        except UrlImportError as exc:
            raise ConnectorError(str(exc)) from exc
        cleaned["max_pages"] = max(1, min(int(cleaned.get("max_pages") or 50), HARD_MAX_PAGES))
        cleaned["max_depth"] = max(0, min(int(cleaned.get("max_depth") if cleaned.get("max_depth") is not None else 2), HARD_MAX_DEPTH))
        return cleaned

    def _max_bytes(self) -> int:
        return url_import.max_import_bytes()

    def _get(self, url: str) -> url_import.FetchedPage:
        try:
            return url_import.fetch(url, self._max_bytes(), client=self.client)
        except UrlImportError as exc:
            raise ConnectorError(f"{url}: {exc}") from exc

    def _allowed(self, url: str) -> bool:
        if self._robots is None:
            parts = urlsplit(self.config["start_url"])
            robots = RobotFileParser()
            try:
                page = url_import.fetch(f"{parts.scheme}://{parts.netloc}/robots.txt", 512 * 1024, client=self.client)
                robots.parse(page.data.decode("utf-8", errors="replace").splitlines())
            except UrlImportError:
                robots.parse([])  # no robots.txt: everything allowed
            self._robots = robots
        return self._robots.can_fetch(url_import.USER_AGENT, url)

    def _in_scope(self, url: str) -> bool:
        start = urlsplit(self.config["start_url"])
        target = urlsplit(url)
        if target.netloc != start.netloc or target.path.lower().endswith(SKIP_SUFFIXES):
            return False
        if self.config.get("same_path_only", True):
            prefix = start.path if start.path.endswith("/") else start.path.rsplit("/", 1)[0] + "/"
            return target.path.startswith(prefix) or target.path == start.path
        return True

    def test(self) -> str:
        page = self._get(self.config["start_url"])
        if not page.is_html:
            raise ConnectorError(f"The start URL is not a web page ({page.content_type})")
        return f"Reached “{page.title or page.final_url}”"

    def list_items(self) -> Iterator[RemoteItem]:
        limit = min(int(self.config.get("max_pages") or 50), self.max_items())
        depth_limit = int(self.config.get("max_depth") if self.config.get("max_depth") is not None else 2)
        queue: list[tuple[str, int]] = [(self.config["start_url"], 0)]
        seen = {self.config["start_url"]}
        found = 0
        while queue and found < limit:
            url, depth = queue.pop(0)
            if not self._allowed(url):
                continue
            try:
                page = url_import.fetch(url, self._max_bytes(), client=self.client)
            except UrlImportError:
                if depth == 0:
                    raise ConnectorError(f"The start page could not be fetched: {url}") from None
                continue
            final = url_import.normalize_url(page.final_url)
            if final != url and final in self._pages:
                continue  # a redirect to a page already collected
            try:
                filename, _suffix = url_import.filename_for(page)
            except UrlImportError:
                continue
            self._pages[url] = page
            found += 1
            yield RemoteItem(external_id=url, name=filename, modified_at=None, url=final)
            if page.is_html and depth < depth_limit:
                for link in page_links(page.data, page.final_url):
                    if link not in seen and self._in_scope(link):
                        seen.add(link)
                        queue.append((link, depth + 1))

    def fetch(self, item: RemoteItem) -> FetchedFile:
        page = self._pages.get(item.external_id) or self._get(item.external_id)
        return FetchedFile(item.name, page.data, page.content_type)
