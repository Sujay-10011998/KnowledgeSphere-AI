"""Fetching web pages safely: URL import and the website connector.

Only http(s) URLs whose host resolves to public addresses are fetched (no
loopback, private, link-local, reserved or multicast addresses: a user must not
be able to make the server read internal services, SSRF). Redirects are
followed by hand so every hop is checked the same way, and bodies are read in a
stream so the size limit holds however large the remote file is.

``make_client`` and ``resolve_host`` are module-level so tests can replace them
(no test ever touches the network).
"""
from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from app.core.config import settings

USER_AGENT = "KnowledgeSphereBot/1.0 (+document import)"
MAX_REDIRECTS = 5
TIMEOUT = httpx.Timeout(30.0, connect=10.0)

# Content types that can be stored as a document, with the extension used.
CONTENT_TYPES = {
    "text/html": ".html",
    "application/xhtml+xml": ".html",
    "application/pdf": ".pdf",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/csv": ".csv",
    "application/json": ".json",
    "application/xml": ".xml",
    "text/xml": ".xml",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
}


class UrlImportError(ValueError):
    """The URL can't be imported; the message is safe to show the user."""


@dataclass
class FetchedPage:
    url: str  # as requested
    final_url: str  # after redirects
    content_type: str  # without parameters, lower case
    data: bytes
    title: str = ""

    @property
    def is_html(self) -> bool:
        return self.content_type in {"text/html", "application/xhtml+xml"}


def make_client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT, follow_redirects=False, headers={"User-Agent": USER_AGENT})


def resolve_host(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast)


def normalize_url(url: str) -> str:
    """Strip whitespace and the #fragment; add http(s) checks."""
    url = (url or "").strip()
    parts = urlsplit(url)
    if parts.scheme.lower() not in {"http", "https"}:
        raise UrlImportError("Only http:// and https:// URLs can be imported")
    if not parts.hostname:
        raise UrlImportError("The URL has no host name")
    if parts.username or parts.password:
        raise UrlImportError("URLs with a user name or password are not allowed")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))


def check_public_url(url: str) -> str:
    """The normalized URL, if its host resolves only to public addresses."""
    url = normalize_url(url)
    parts = urlsplit(url)
    host = parts.hostname or ""
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise UrlImportError("The URL has an invalid port") from exc
    try:
        ipaddress.ip_address(host.strip("[]"))
        addresses = [host.strip("[]")]
    except ValueError:
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            raise UrlImportError("Addresses on the local or internal network can't be imported") from None
        try:
            addresses = resolve_host(host, port)
        except (socket.gaierror, UnicodeError, OSError) as exc:
            raise UrlImportError(f"The host {host} could not be found") from exc
    if not addresses:
        raise UrlImportError(f"The host {host} could not be found")
    try:
        public = all(_is_public(address) for address in addresses)
    except ValueError as exc:
        raise UrlImportError("The host resolves to an invalid address") from exc
    if not public:
        raise UrlImportError("Addresses on the local or internal network can't be imported")
    return url


class _TitleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self._in_title = False
        self.done = False

    def handle_starttag(self, tag, attrs):
        if tag == "title" and not self.done:
            self._in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
            self.done = True

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def html_title(data: bytes) -> str:
    parser = _TitleParser()
    try:
        parser.feed(data[:200_000].decode("utf-8", errors="replace"))
    except Exception:
        return ""
    return re.sub(r"\s+", " ", parser.title).strip()[:200]


def fetch(url: str, max_bytes: int, client: httpx.Client | None = None, accept_html_only: bool = False) -> FetchedPage:
    """GET a public URL (redirects re-checked at every hop) with a size limit."""
    own_client = client is None
    client = client or make_client()
    try:
        current = check_public_url(url)
        for _ in range(MAX_REDIRECTS + 1):
            try:
                with client.stream("GET", current, follow_redirects=False) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise UrlImportError("The site redirected without a destination")
                        current = check_public_url(urljoin(current, location))
                        continue
                    if response.status_code >= 400:
                        raise UrlImportError(f"The site answered with HTTP {response.status_code}")
                    content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
                    if accept_html_only and content_type not in {"text/html", "application/xhtml+xml"}:
                        raise UrlImportError(f"Not a web page ({content_type or 'unknown type'})")
                    declared = response.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > max_bytes:
                        raise UrlImportError(f"The page is larger than the {max_bytes // (1024 * 1024)} MB limit")
                    data = bytearray()
                    for piece in response.iter_bytes():
                        data.extend(piece)
                        if len(data) > max_bytes:
                            raise UrlImportError(f"The page is larger than the {max_bytes // (1024 * 1024)} MB limit")
            except httpx.TimeoutException as exc:
                raise UrlImportError("The site took too long to answer") from exc
            except httpx.HTTPError as exc:
                raise UrlImportError(f"The page could not be fetched: {exc.__class__.__name__}") from exc
            page = FetchedPage(url=url, final_url=current, content_type=content_type, data=bytes(data))
            if page.is_html:
                page.title = html_title(page.data)
            return page
        raise UrlImportError("The site redirected too many times")
    finally:
        if own_client:
            client.close()


def safe_filename(name: str, suffix: str, fallback: str = "page") -> str:
    """A file name from a page title or URL path, with the given extension."""
    name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", " ", name or "")
    name = re.sub(r"\s+", " ", name).strip(" .")[:150] or fallback
    if name.lower().endswith(suffix):
        return name
    return f"{name}{suffix}"


def filename_for(page: FetchedPage) -> tuple[str, str]:
    """(filename, suffix) to store a fetched page under."""
    suffix = CONTENT_TYPES.get(page.content_type)
    path = urlsplit(page.final_url).path
    path_name = path.rstrip("/").rsplit("/", 1)[-1]
    if suffix is None:
        # Servers often send application/octet-stream: trust a known extension in the path.
        from app.document_processing.ingestion.file_registry import FILE_TYPES

        guessed = "." + path_name.rsplit(".", 1)[-1].lower() if "." in path_name else ""
        if guessed in FILE_TYPES:
            suffix = guessed
        else:
            raise UrlImportError(f"This kind of content ({page.content_type or 'unknown'}) can't be imported")
    if suffix == ".html":
        base = page.title or path_name or urlsplit(page.final_url).hostname or "page"
        if base.lower().endswith((".html", ".htm")):
            base = base.rsplit(".", 1)[0]
        return safe_filename(base, ".html"), ".html"
    base = path_name.rsplit(".", 1)[0] if "." in path_name else path_name
    return safe_filename(base or page.title or "download", suffix), suffix


def max_import_bytes() -> int:
    return max(1, settings.url_import_max_mb) * 1024 * 1024
