"""Which file types convert into which, and how each type is recognized.

Every route here is implemented by the engine; the API publishes this table so
the UI only ever offers conversions that exist.
"""
from __future__ import annotations

from dataclasses import dataclass

ZIP = b"PK\x03\x04"
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


@dataclass(frozen=True)
class Format:
    key: str
    label: str
    category: str  # document | spreadsheet | presentation | image
    extension: str  # the extension of files written in this format
    media_type: str


FORMATS: dict[str, Format] = {f.key: f for f in [
    Format("pdf", "PDF", "document", ".pdf", "application/pdf"),
    Format("docx", "Word (DOCX)", "document", ".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    Format("doc", "Word 97-2003 (DOC)", "document", ".doc", "application/msword"),
    Format("txt", "Plain text (TXT)", "document", ".txt", "text/plain; charset=utf-8"),
    Format("rtf", "Rich Text (RTF)", "document", ".rtf", "application/rtf"),
    Format("odt", "OpenDocument Text (ODT)", "document", ".odt", "application/vnd.oasis.opendocument.text"),
    Format("md", "Markdown (MD)", "document", ".md", "text/markdown; charset=utf-8"),
    Format("html", "Web page (HTML)", "document", ".html", "text/html; charset=utf-8"),
    Format("xlsx", "Excel (XLSX)", "spreadsheet", ".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    Format("xls", "Excel 97-2003 (XLS)", "spreadsheet", ".xls", "application/vnd.ms-excel"),
    Format("csv", "CSV", "spreadsheet", ".csv", "text/csv; charset=utf-8"),
    Format("ods", "OpenDocument Spreadsheet (ODS)", "spreadsheet", ".ods", "application/vnd.oasis.opendocument.spreadsheet"),
    Format("json", "JSON", "spreadsheet", ".json", "application/json"),
    Format("pptx", "PowerPoint (PPTX)", "presentation", ".pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    Format("ppt", "PowerPoint 97-2003 (PPT)", "presentation", ".ppt", "application/vnd.ms-powerpoint"),
    Format("odp", "OpenDocument Presentation (ODP)", "presentation", ".odp", "application/vnd.oasis.opendocument.presentation"),
    Format("png", "PNG image", "image", ".png", "image/png"),
    Format("jpg", "JPG image", "image", ".jpg", "image/jpeg"),
    Format("webp", "WebP image", "image", ".webp", "image/webp"),
    Format("bmp", "BMP image", "image", ".bmp", "image/bmp"),
    Format("tiff", "TIFF image", "image", ".tiff", "image/tiff"),
    Format("svg", "SVG image", "image", ".svg", "image/svg+xml"),
]}

# Source format -> the formats it converts to.
ROUTES: dict[str, tuple[str, ...]] = {
    "pdf": ("docx", "txt", "html", "png", "jpg"),
    "docx": ("pdf", "txt", "html", "rtf"),
    "doc": ("pdf", "docx", "txt"),
    "txt": ("pdf", "docx", "html", "md"),
    "rtf": ("pdf", "docx", "txt"),
    "odt": ("pdf", "docx", "txt"),
    "md": ("pdf", "docx", "html", "txt"),
    "html": ("pdf", "docx", "txt"),
    "xlsx": ("csv", "pdf", "xls", "ods"),
    "xls": ("xlsx", "csv", "pdf"),
    "csv": ("xlsx", "pdf", "json"),
    "ods": ("xlsx", "csv", "pdf"),
    "json": ("xlsx", "csv"),
    "pptx": ("pdf", "ppt", "png", "jpg"),
    "ppt": ("pptx", "pdf"),
    "odp": ("pdf", "pptx"),
    "png": ("jpg", "webp", "bmp", "tiff", "pdf"),
    "jpg": ("png", "webp", "bmp", "tiff", "pdf"),
    "webp": ("png", "jpg", "pdf"),
    "bmp": ("png", "jpg", "pdf"),
    "tiff": ("png", "jpg", "pdf"),
    "svg": ("png", "jpg", "pdf"),
}

# File extensions accepted as each source format.
EXTENSIONS: dict[str, str] = {
    **{f".{key}": key for key in ROUTES},
    ".jpeg": "jpg",
    ".htm": "html",
    ".tif": "tiff",
    ".markdown": "md",
}

# Conversions an office suite does far better than a rebuild from the content
# (exact layout, fonts, charts, slide design). They use LibreOffice or Microsoft
# Office when one is available, and the built-in converter otherwise.
OFFICE_PREFERRED: frozenset[tuple[str, str]] = frozenset({
    ("docx", "pdf"), ("docx", "rtf"),
    ("doc", "pdf"), ("doc", "docx"), ("doc", "txt"),
    ("rtf", "pdf"), ("rtf", "docx"), ("rtf", "txt"),
    ("odt", "pdf"), ("odt", "docx"), ("odt", "txt"),
    ("xlsx", "pdf"), ("xlsx", "xls"), ("xlsx", "ods"),
    ("xls", "xlsx"), ("xls", "pdf"),
    ("ods", "xlsx"), ("ods", "pdf"),
    ("pptx", "pdf"), ("pptx", "ppt"), ("pptx", "png"), ("pptx", "jpg"),
    ("ppt", "pptx"), ("ppt", "pdf"),
    ("odp", "pdf"), ("odp", "pptx"),
})

# Conversions that only an office suite can do (no built-in converter).
OFFICE_ONLY: frozenset[tuple[str, str]] = frozenset({
    ("pptx", "ppt"), ("ppt", "pptx"), ("ppt", "pdf"),
})


def _is_text(data: bytes) -> bool:
    head = data[:8192]
    return head.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" not in head


def _is_svg(data: bytes) -> bool:
    head = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return _is_text(data) and b"<svg" in head


SIGNATURES = {
    "pdf": lambda d: d.startswith(b"%PDF") or b"%PDF" in d[:1024],
    "docx": lambda d: d.startswith(ZIP),
    "doc": lambda d: d.startswith(OLE),
    "txt": _is_text,
    "rtf": lambda d: d.lstrip(b"\xef\xbb\xbf \r\n").startswith(b"{\\rtf"),
    "odt": lambda d: d.startswith(ZIP),
    "md": _is_text,
    "html": _is_text,
    "xlsx": lambda d: d.startswith(ZIP),
    "xls": lambda d: d.startswith(OLE),
    "csv": _is_text,
    "ods": lambda d: d.startswith(ZIP),
    "json": _is_text,
    "pptx": lambda d: d.startswith(ZIP),
    "ppt": lambda d: d.startswith(OLE),
    "odp": lambda d: d.startswith(ZIP),
    "png": lambda d: d.startswith(b"\x89PNG\r\n\x1a\n"),
    "jpg": lambda d: d.startswith(b"\xff\xd8\xff"),
    "webp": lambda d: len(d) >= 12 and d.startswith(b"RIFF") and d[8:12] == b"WEBP",
    "bmp": lambda d: d.startswith(b"BM"),
    "tiff": lambda d: d.startswith((b"II*\x00", b"MM\x00*")),
    "svg": _is_svg,
}


def source_format(filename: str) -> str | None:
    """The source format for a file name, or None if it can't be converted."""
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return EXTENSIONS.get(suffix)


def looks_valid(data: bytes, fmt: str) -> bool:
    check = SIGNATURES.get(fmt)
    return bool(check and check(data))
