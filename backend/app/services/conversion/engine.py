"""Converts one file to another format.

For each route it picks the best available way: an office suite for the
conversions it does exactly (layout, fonts, slide design), the built-in
converters otherwise. The result says which was used, and a note explains any
simplification so the person knows what to expect.
"""
from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import PurePath
import re
import time

from app.services.conversion import documents, images, office, presentations, spreadsheets
from app.services.conversion.formats import FORMATS, OFFICE_ONLY, OFFICE_PREFERRED, ROUTES

logger = logging.getLogger(__name__)

BUILT_IN = "Built-in converter"
SIMPLIFIED_NOTE = {
    "presentation": "Slides were rebuilt from their text, tables and pictures; the original design and layout are not kept. Install LibreOffice for exact slides.",
    "document": "Text, headings, lists, tables and pictures are kept; exact page layout and fonts may differ. Install LibreOffice for an exact copy.",
    "spreadsheet": "Cell values are kept; formatting, formulas and charts are not. Install LibreOffice for an exact copy.",
}


class ConversionError(ValueError):
    """The file could not be converted; the message is safe to show to the person."""


@dataclass
class Converted:
    filename: str
    data: bytes
    media_type: str
    target: str  # format key, or "zip"
    engine: str
    note: str | None
    seconds: float


@dataclass(frozen=True)
class RouteInfo:
    target: str
    available: bool
    exact: bool  # converted by an office suite (or a lossless built-in path)
    engine: str | None


def route_info(source: str, target: str) -> RouteInfo:
    if (source, target) in OFFICE_PREFERRED and office.can_convert(source, target):
        return RouteInfo(target, True, True, office.engine_name())
    if (source, target) in OFFICE_ONLY:
        return RouteInfo(target, False, False, None)
    exact = (source, target) not in OFFICE_PREFERRED and (source, target) not in _LOSSY_BUILT_IN
    return RouteInfo(target, True, exact, BUILT_IN)


# Built-in routes that lose more than formatting nuance (shown as "Simplified").
_LOSSY_BUILT_IN = {("pdf", "docx"), ("pdf", "html")}


def _stem(filename: str) -> str:
    stem = PurePath(filename.replace("\\", "/")).stem.strip() or "converted"
    stem = re.sub(r"[\x00-\x1f<>:\"/\\|?*]+", "_", stem).strip(" .")
    return stem[:150] or "converted"


def convert(data: bytes, filename: str, source: str, target: str) -> Converted:
    if target not in ROUTES.get(source, ()):
        raise ConversionError(f"{source.upper()} files can't be converted to {target.upper()}")
    info = route_info(source, target)
    if not info.available:
        raise ConversionError(
            f"Converting {source.upper()} to {target.upper()} needs LibreOffice or Microsoft Office on the server"
        )
    started = time.perf_counter()
    stem = _stem(filename)
    note = None
    engine = BUILT_IN
    output: bytes | None = None
    is_zip = False

    if info.engine not in (None, BUILT_IN):
        try:
            output, is_zip = _with_office(data, source, target, stem)
            engine = info.engine
        except office.OfficeError as exc:
            if (source, target) in OFFICE_ONLY or source in {"ppt"}:
                raise ConversionError(str(exc)) from exc
            logger.warning("Office conversion %s -> %s failed (%s); using the built-in converter", source, target, exc)
    if output is None:
        try:
            output, is_zip = _built_in(data, source, target, stem)
        except ConversionError:
            raise
        except spreadsheets.TooLarge as exc:
            raise ConversionError(str(exc)) from exc
        except Exception as exc:  # malformed input: report it, never a 500
            logger.info("Conversion %s -> %s failed: %r", source, target, exc)
            raise ConversionError(f"This {source.upper()} file could not be read. It may be damaged, encrypted or not really a {source.upper()} file.") from exc
        if (source, target) in OFFICE_PREFERRED or (source, target) in _LOSSY_BUILT_IN:
            note = SIMPLIFIED_NOTE[FORMATS[source].category]
            if (source, target) in _LOSSY_BUILT_IN:
                note = "Text, headings and pictures are kept; the exact page layout of the PDF is not."
            if source == "doc":
                note = "Only the text of this Word 97-2003 file could be recovered; install LibreOffice for an exact copy."

    if is_zip:
        name, media_type, kind = f"{stem}-{target}.zip", "application/zip", "zip"
        note = (note + " " if note else "") + _zip_note(source, target)
    else:
        fmt = FORMATS[target]
        name, media_type, kind = f"{stem}{fmt.extension}", fmt.media_type, target
    return Converted(name, output, media_type, kind, engine, note, round(time.perf_counter() - started, 2))


def _zip_note(source: str, target: str) -> str:
    if FORMATS[source].category == "spreadsheet":
        return f"The workbook has several sheets, so you get a ZIP with one {target.upper()} file per sheet."
    if source == "tiff":
        return f"The TIFF has several pages, so you get a ZIP with one {target.upper()} image per page."
    return f"You get a ZIP with one {target.upper()} image per {'slide' if source in {'pptx', 'ppt', 'odp'} else 'page'}."


def _with_office(data: bytes, source: str, target: str, stem: str) -> tuple[bytes, bool]:
    if target in {"png", "jpg"}:  # slides -> images: export a PDF, then render its pages
        pdf = office.convert(data, source, "pdf")
        output, is_zip = images.pdf_to_images(pdf, target, stem)
        return output, is_zip
    return office.convert(data, source, target), False


def _built_in(data: bytes, source: str, target: str, stem: str) -> tuple[bytes, bool]:
    category = FORMATS[source].category
    if category == "image":
        if source == "svg":
            return images.convert_svg(data, target), False
        return images.convert_raster(data, target, stem)

    if category == "spreadsheet":
        sheets = spreadsheets.READERS[source](data)
        if target == "csv":
            return spreadsheets.write_csv(sheets)
        writer = {
            "xlsx": spreadsheets.write_xlsx, "xls": spreadsheets.write_xls, "ods": spreadsheets.write_ods,
            "json": spreadsheets.write_json, "pdf": spreadsheets.write_pdf,
        }[target]
        return writer(sheets), False

    if category == "presentation":
        slides = presentations.read_pptx(data) if source == "pptx" else presentations.read_odp(data)
        if target == "pptx":
            return presentations.slides_to_pptx(slides), False
        pdf = presentations.slides_to_pdf(slides)
        if target == "pdf":
            return pdf, False
        return images.pdf_to_images(pdf, target, stem)

    # Documents.
    if source == "pdf" and target in {"png", "jpg"}:
        return images.pdf_to_images(data, target, stem)
    if source == "pdf" and target == "txt":
        return documents.pdf_to_text(data).encode("utf-8"), False
    if source == "txt" and target == "md":
        text = documents.decode_text(data).replace("\r\n", "\n")
        return text.encode("utf-8"), False
    if source in {"txt", "rtf", "doc"} and target == "txt":
        reader = {"txt": documents.decode_text, "rtf": documents.rtf_to_text, "doc": documents.doc_to_text}[source]
        return (reader(data).replace("\r\n", "\n").strip() + "\n").encode("utf-8"), False
    if source == "md" and target == "txt":
        return documents.decode_text(data).replace("\r\n", "\n").encode("utf-8"), False

    markup = documents.read_html(data, source)
    if target == "pdf":
        return documents.html_to_pdf(markup), False
    if target == "docx":
        return documents.html_to_docx(markup), False
    if target == "txt":
        return documents.html_to_text(markup).encode("utf-8"), False
    if target == "html":
        return documents.html_document(markup, documents.title_from(markup, stem)).encode("utf-8"), False
    if target == "rtf":
        return documents.html_to_rtf(markup).encode("ascii", errors="replace"), False
    raise ConversionError(f"{source.upper()} files can't be converted to {target.upper()}")
