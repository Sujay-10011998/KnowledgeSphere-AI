"""Structured extraction: the same fields pulled out of many documents into one table.

One LLM call per document. Short documents are sent whole (with page markers);
long ones are reduced to the passages most relevant to each field, found with
the shared retrieval pipeline. Every value comes back with the page and a
short quote it was taken from, so the table can link to the source.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import io
import json
import logging
import re
import threading

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.retrieval.relevance import retrieve
from app.models.ai_outputs import Extraction
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.services import usage_service
from app.services.tabular_service import parse_date, parse_json_object, parse_number

logger = logging.getLogger(__name__)

FIELD_TYPES = ("text", "number", "date", "money", "list")
MAX_DOCUMENTS = 25
MAX_FIELDS = 20
TEXT_BUDGET = 10_000
STALE_AFTER = timedelta(minutes=30)
# Tests set this to True to run the extraction inside the request.
RUN_INLINE = False

PRESETS: dict[str, dict] = {
    "contract": {
        "label": "Contract",
        "fields": [
            {"name": "Parties", "description": "The legal names of all parties to the agreement", "type": "list"},
            {"name": "Effective date", "description": "The date the agreement takes effect", "type": "date"},
            {"name": "Term", "description": "How long the agreement lasts (initial term)", "type": "text"},
            {"name": "Renewal terms", "description": "Whether and how the agreement renews (automatic renewal, renewal periods)", "type": "text"},
            {"name": "Termination notice", "description": "Notice period required to terminate or prevent renewal", "type": "text"},
            {"name": "Governing law", "description": "The jurisdiction whose law governs the agreement", "type": "text"},
            {"name": "Total value", "description": "Total contract value or fees payable", "type": "money"},
        ],
    },
    "invoice": {
        "label": "Invoice",
        "fields": [
            {"name": "Vendor", "description": "The company issuing the invoice", "type": "text"},
            {"name": "Invoice number", "description": "The invoice number or ID", "type": "text"},
            {"name": "Invoice date", "description": "The date the invoice was issued", "type": "date"},
            {"name": "Due date", "description": "The payment due date", "type": "date"},
            {"name": "Total", "description": "The total amount due, including tax", "type": "money"},
            {"name": "Currency", "description": "The currency of the amounts (ISO code such as USD, EUR)", "type": "text"},
            {"name": "Line items", "description": "Each billed item with its amount", "type": "list"},
        ],
    },
}

SYSTEM_PROMPT = """You extract fields from a document. Use only the document text. Reply with JSON only:
{"fields":{"<field name>":{"value":<value or null>,"page":<page number or null>,"quote":"<short exact quote (max 200 chars) the value comes from>"}}}
Types: text -> string; number -> number; date -> "YYYY-MM-DD"; money -> string with amount and currency, e.g. "USD 12,500.00"; list -> array of strings.
If a field is not in the text, use null for value, page and quote. Never guess."""


class ExtractionError(Exception):
    pass


def normalize_fields(fields: list[dict]) -> list[dict]:
    """Validate the requested fields: unique non-empty names, known types."""
    cleaned: list[dict] = []
    seen: set[str] = set()
    for item in fields[:MAX_FIELDS]:
        name = re.sub(r"\s+", " ", str(item.get("name") or "")).strip()[:80]
        if not name:
            continue
        if name.lower() in seen:
            raise ExtractionError(f"The field name {name!r} is used twice.")
        seen.add(name.lower())
        kind = str(item.get("type") or "text").lower()
        if kind not in FIELD_TYPES:
            raise ExtractionError(f"Unknown field type {kind!r}.")
        cleaned.append({"name": name, "description": str(item.get("description") or "").strip()[:300], "type": kind})
    if not cleaned:
        raise ExtractionError("Add at least one field to extract.")
    return cleaned


# ------------------------------------------------------------------ document text

def _chunks(db: Session, document_id: int) -> list:
    return list(db.scalars(
        select(DocumentChunk).where(DocumentChunk.document_id == document_id).order_by(DocumentChunk.chunk_index)
    ).all())


def _with_pages(chunks: list) -> str:
    parts, page = [], None
    for chunk in chunks:
        if chunk.page_number and chunk.page_number != page:
            page = chunk.page_number
            parts.append(f"[Page {page}]")
        parts.append((chunk.chunk_text or "").strip())
    return "\n".join(parts)


def document_context(db: Session, document: Document, fields: list[dict], embedding_service_factory=None) -> tuple[str, list]:
    """The text sent to the model (≤ TEXT_BUDGET chars) and the chunks it came from."""
    chunks = _chunks(db, document.id)
    if not chunks:
        text = (document.extracted_text or "").strip()
        return text[:TEXT_BUDGET], []
    if sum(len(chunk.chunk_text or "") for chunk in chunks) <= TEXT_BUDGET:
        return _with_pages(chunks), chunks
    # Too long: the most relevant passages for each field, plus the opening
    # (titles, parties and dates are usually there), within the budget.
    filenames = {document.id: document.filename}
    selected: dict[int, object] = {chunks[0].id: chunks[0]}
    per_field = max(2, min(4, 12 // max(1, len(fields))))
    for item in fields:
        query = f"{item['name']}: {item['description']}" if item["description"] else item["name"]
        try:
            found = retrieve(db, query, chunks, filenames=filenames, limit=per_field,
                             embedding_service_factory=embedding_service_factory, rerank=False)
        except Exception:
            logger.warning("Retrieval failed for extraction field %s", item["name"], exc_info=True)
            continue
        for scored in found.chunks:
            selected.setdefault(scored.chunk.id, scored.chunk)
    ordered = sorted(selected.values(), key=lambda chunk: chunk.chunk_index)
    kept, size = [], 0
    for chunk in ordered:
        length = len(chunk.chunk_text or "")
        if size + length > TEXT_BUDGET and kept:
            continue
        kept.append(chunk)
        size += length
    return _with_pages(kept), kept


# ------------------------------------------------------------------ values

def coerce_value(value, kind: str):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, str) and value.strip().lower() in {"null", "none", "n/a", "not found", "not specified"}:
        return None
    if kind == "list":
        if isinstance(value, list):
            items = [str(item).strip() for item in value if item is not None and str(item).strip()]
        else:
            items = [part.strip() for part in re.split(r"[;\n]", str(value)) if part.strip()]
        return items or None
    if isinstance(value, (list, dict)):
        value = "; ".join(str(item) for item in value) if isinstance(value, list) else json.dumps(value)
    if kind == "number":
        number = parse_number(value)
        if number is None:
            return str(value).strip()
        return int(number) if number.is_integer() else number
    if kind == "date":
        parsed = parse_date(str(value))
        return parsed.isoformat() if parsed else str(value).strip()
    return str(value).strip()


def _locate(quote: str | None, chunks: list) -> tuple[int | None, int | None]:
    """(page, chunk_index) of the chunk that contains the quote."""
    if not quote or not chunks:
        return None, None
    needle = re.sub(r"\s+", " ", quote).strip().lower()[:80]
    if len(needle) < 4:
        return None, None
    for chunk in chunks:
        if needle in re.sub(r"\s+", " ", chunk.chunk_text or "").lower():
            return chunk.page_number, chunk.chunk_index
    return None, None


def _page(value) -> int | None:
    try:
        page = int(value)
    except (TypeError, ValueError):
        return None
    return page if page > 0 else None


def extract_document(db: Session, user, document: Document, fields: list[dict], provider, embedding_service_factory=None) -> dict:
    """One row of the result table: {document_id, filename, status, error, values}."""
    text, chunks = document_context(db, document, fields, embedding_service_factory)
    row = {"document_id": document.id, "filename": document.filename, "status": "completed", "error": None, "values": {}}
    if not text.strip():
        row.update(status="failed", error="The document has no readable text.")
        return row
    field_lines = "\n".join(f"- {item['name']} ({item['type']}){': ' + item['description'] if item['description'] else ''}" for item in fields)
    prompt = f"Fields:\n{field_lines}\n\nDocument: {document.filename}\n\"\"\"\n{text}\n\"\"\""

    def call(user_prompt: str) -> str:
        try:
            return provider.generate(SYSTEM_PROMPT, user_prompt)
        finally:
            usage = getattr(provider, "last_usage", None)
            if usage:
                usage_service.record(db, user, "extraction", usage)
                provider.last_usage = None

    reply = call(prompt)
    try:
        data = parse_json_object(reply)
    except (ValueError, json.JSONDecodeError):
        data = parse_json_object(call(prompt + "\n\nYour previous reply was not valid JSON. Reply with the JSON object only."))
    found = data.get("fields") if isinstance(data.get("fields"), dict) else data
    lowered = {str(key).strip().lower(): value for key, value in found.items()}
    for item in fields:
        entry = lowered.get(item["name"].lower())
        if not isinstance(entry, dict):
            entry = {"value": entry}
        value = coerce_value(entry.get("value"), item["type"])
        quote = entry.get("quote") if value is not None else None
        quote = str(quote).strip()[:300] if quote else None
        page, chunk_index = _locate(quote, chunks)
        row["values"][item["name"]] = {
            "value": value,
            "page": page or (_page(entry.get("page")) if value is not None else None),
            "quote": quote,
            "chunk_index": chunk_index,
        }
    return row


# ------------------------------------------------------------------ the job

def run_extraction(session_factory, extraction_id: int, user_id: int, llm_factory, embedding_service_factory=None) -> None:
    """Extract every document of an extraction, saving progress after each one."""
    from app.ai.llm_provider import provider_error_detail
    from app.models.user import User

    db = session_factory()
    try:
        extraction = db.get(Extraction, extraction_id)
        user = db.get(User, user_id)
        if extraction is None or user is None:
            return
        documents = {document.id: document for document in db.scalars(
            select(Document).where(Document.id.in_(extraction.document_ids or []))
        )}
        provider = llm_factory()
        rows: list[dict] = []
        for document_id in extraction.document_ids or []:
            document = documents.get(document_id)
            if document is None or document.is_deleted:
                rows.append({"document_id": document_id, "filename": "(deleted)", "status": "failed",
                             "error": "The document is no longer available.", "values": {}})
            else:
                try:
                    rows.append(extract_document(db, user, document, extraction.fields, provider, embedding_service_factory))
                except Exception as exc:
                    logger.warning("Extraction %s failed for document %s", extraction_id, document_id, exc_info=True)
                    detail = provider_error_detail(exc) if not isinstance(exc, (ValueError, json.JSONDecodeError)) else "The AI reply could not be read."
                    rows.append({"document_id": document_id, "filename": document.filename, "status": "failed",
                                 "error": detail, "values": {}})
            extraction.rows = list(rows)  # a new list so the JSON column is saved
            db.commit()
        failed = [row for row in rows if row["status"] == "failed"]
        if rows and len(failed) == len(rows):
            extraction.status = "failed"
            extraction.error = failed[0]["error"]
        else:
            extraction.status = "completed"
            extraction.error = f"{len(failed)} of {len(rows)} documents could not be read." if failed else None
        db.commit()
    except Exception as exc:
        logger.exception("Extraction %s failed", extraction_id)
        db.rollback()
        extraction = db.get(Extraction, extraction_id)
        if extraction is not None:
            extraction.status = "failed"
            extraction.error = str(exc)[:500] or "The extraction failed."
            db.commit()
    finally:
        db.close()


def start(db: Session, extraction: Extraction, user_id: int, llm_factory, embedding_service_factory=None) -> None:
    """Run the extraction in a background thread (inline when RUN_INLINE)."""
    session_factory = sessionmaker(bind=db.get_bind(), autoflush=False, autocommit=False)
    args = (session_factory, extraction.id, user_id, llm_factory, embedding_service_factory)
    if RUN_INLINE:
        run_extraction(*args)
        return
    threading.Thread(target=run_extraction, args=args, name=f"extraction-{extraction.id}", daemon=True).start()


def mark_if_stale(db: Session, extraction: Extraction) -> None:
    """A run interrupted by a server restart never finishes: report it as failed."""
    created = extraction.created_at
    if created is not None and created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    if extraction.status in {"queued", "running"} and created and datetime.now(timezone.utc) - created > STALE_AFTER:
        extraction.status = "failed"
        extraction.error = "The extraction was interrupted. Run it again."
        db.commit()


def to_dict(extraction: Extraction, *, rows: bool = True) -> dict:
    data = {
        "id": extraction.id,
        "name": extraction.name,
        "fields": extraction.fields or [],
        "document_ids": extraction.document_ids or [],
        "status": extraction.status,
        "error": extraction.error,
        "created_at": extraction.created_at.isoformat() if extraction.created_at else None,
        "documents_done": len(extraction.rows or []),
    }
    if rows:
        data["rows"] = extraction.rows or []
    return data


# ------------------------------------------------------------------ Excel

def _cell(value) -> str | float | int | None:
    if isinstance(value, list):
        return "; ".join(str(item) for item in value)
    if isinstance(value, (int, float)) or value is None:
        return value
    return str(value)


def export_xlsx(extraction: Extraction) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    fields = [item["name"] for item in extraction.fields or []]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Extraction"
    header = ["Document"] + fields
    sheet.append(header)
    for row in extraction.rows or []:
        values = row.get("values") or {}
        line = [row.get("filename")] + [_cell((values.get(name) or {}).get("value")) for name in fields]
        if row.get("status") == "failed":
            line = [row.get("filename"), f"Not extracted: {row.get('error') or 'failed'}"] + [None] * (len(fields) - 1)
        sheet.append(line)

    sources = workbook.create_sheet("Sources")
    sources.append(["Document", "Field", "Value", "Page", "Quote"])
    for row in extraction.rows or []:
        for name in fields:
            entry = (row.get("values") or {}).get(name) or {}
            if entry.get("value") is None:
                continue
            sources.append([row.get("filename"), name, _cell(entry.get("value")), entry.get("page"), entry.get("quote")])

    fill = PatternFill("solid", fgColor="EEF0FF")
    for worksheet, widths in ((sheet, [36] + [28] * len(fields)), (sources, [36, 24, 32, 8, 70])):
        for cell in worksheet[1]:
            cell.font = Font(bold=True)
            cell.fill = fill
        for index, width in enumerate(widths, start=1):
            worksheet.column_dimensions[get_column_letter(index)].width = width
        for line in worksheet.iter_rows(min_row=2):
            for cell in line:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        worksheet.freeze_panes = "B2" if worksheet is sheet else "A2"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
