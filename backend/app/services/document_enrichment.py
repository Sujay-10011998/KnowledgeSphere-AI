"""After a document is processed: near-duplicate detection and AI tags/category/summary/entities.

``enrich_document`` runs from app.services.post_processing with its own
session and never raises.

* Near-duplicates (always): a 64-bit SimHash of the normalized text is stored
  in ``Document.simhash``; the closest older document the owner can read whose
  hash differs by at most NEAR_DUPLICATE_MAX_DISTANCE bits (and is not a
  byte-identical copy, which upload already reports) becomes
  ``near_duplicate_of_id``.
* Tagging (AUTO_TAGGING_ENABLED): one LLM call on the first ~6000 characters
  returns category, tags, a short summary and entities. The category is only
  set while it is still "uncategorized", and tags only while there are none,
  so what a user chose is never overwritten.
"""
from __future__ import annotations

from hashlib import blake2b
import json
import logging
import re

from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.document import Document
from app.models.user import User

logger = logging.getLogger(__name__)

TAGGING_CHARS = 6000
MAX_TAGS = 8
MAX_ENTITIES = 20
MIN_WORDS_FOR_SIMHASH = 8
SHINGLE = 3
_PAGE_MARKER = re.compile(r"^\[(?:Page \d+|Sheet: [^\]]+)\]\s*$", re.MULTILINE)
_TIMESTAMP = re.compile(r"\[\d{2}:\d{2}:\d{2}\]")
_WORD = re.compile(r"\w+", re.UNICODE)

SYSTEM_PROMPT = (
    "You classify business documents. Reply with one JSON object only, no prose, with these keys:\n"
    '"category": one short noun phrase (1-3 words, Title Case) for the kind of document, e.g. "Policy", '
    '"Contract", "Meeting Notes", "Invoice", "Technical Guide", "Report";\n'
    '"tags": up to 8 short lowercase topic keywords;\n'
    '"summary": 2-3 sentences saying what the document is about;\n'
    '"entities": {"people": [...], "organizations": [...], "dates": [...]} as they appear in the text.\n'
    "Use only information in the document. Write the summary in the document's language."
)


# ------------------------------------------------------------------ simhash

def normalize_for_hash(text: str) -> list[str]:
    text = _PAGE_MARKER.sub(" ", text or "")
    text = _TIMESTAMP.sub(" ", text)
    return _WORD.findall(text.lower())


def simhash(text: str) -> str | None:
    """64-bit SimHash over word 3-grams, as 16 hex characters (None for very short texts)."""
    words = normalize_for_hash(text)
    if len(words) < MIN_WORDS_FOR_SIMHASH:
        return None
    weights = [0] * 64
    for index in range(len(words) - SHINGLE + 1):
        feature = " ".join(words[index:index + SHINGLE]).encode("utf-8")
        value = int.from_bytes(blake2b(feature, digest_size=8).digest(), "big")
        for bit in range(64):
            weights[bit] += 1 if value >> bit & 1 else -1
    result = 0
    for bit in range(64):
        if weights[bit] > 0:
            result |= 1 << bit
    return f"{result:016x}"


def hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def find_near_duplicate(db, document: Document, owner) -> int | None:
    from app.services.knowledge_scope import authorized_documents_query

    rows = db.execute(
        authorized_documents_query(owner, None, None)
        .with_only_columns(Document.id, Document.simhash, Document.checksum, Document.created_at)
        .where(Document.simhash.isnot(None), Document.id != document.id)
    ).all()
    best: tuple[int, int] | None = None
    for row in rows:
        if document.checksum and row.checksum == document.checksum:
            continue
        older = row.id < document.id if (row.created_at is None or document.created_at is None) else (
            (row.created_at.replace(tzinfo=None), row.id) < (document.created_at.replace(tzinfo=None), document.id)
        )
        if not older:
            continue
        try:
            distance = hamming(row.simhash, document.simhash)
        except ValueError:
            continue
        if distance <= settings.near_duplicate_max_distance and (best is None or (distance, -row.id) < (best[0], -best[1])):
            best = (distance, row.id)
    return best[1] if best else None


# ------------------------------------------------------------------ tagging

def _parse_json(raw: str) -> dict:
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("No JSON object in the reply")
    value = json.loads(raw[start:end + 1])
    if not isinstance(value, dict):
        raise ValueError("The reply is not a JSON object")
    return value


def _strings(values, limit: int, length: int) -> list[str]:
    if isinstance(values, str):
        values = [values]
    seen: list[str] = []
    for value in values or []:
        if not isinstance(value, (str, int, float)):
            continue
        text = re.sub(r"\s+", " ", str(value)).strip()[:length]
        if text and text.lower() not in {item.lower() for item in seen}:
            seen.append(text)
        if len(seen) >= limit:
            break
    return seen


def clean_tags(values) -> list[str]:
    return [tag.lower().lstrip("#") for tag in _strings(values, MAX_TAGS, 40)]


def parse_enrichment(raw: str) -> dict:
    data = _parse_json(raw)
    entities = data.get("entities") if isinstance(data.get("entities"), dict) else {}
    category = re.sub(r"\s+", " ", str(data.get("category") or "")).strip()[:100]
    summary = re.sub(r"[ \t]+", " ", str(data.get("summary") or "")).strip()[:1500]
    return {
        "category": category,
        "tags": clean_tags(data.get("tags")),
        "summary": summary,
        "entities": {
            key: _strings(entities.get(key), MAX_ENTITIES, 120) for key in ("people", "organizations", "dates")
        },
    }


def _tag(db, document: Document, owner) -> None:
    from app.ai.llm_provider import get_llm_provider
    from app.services import usage_service

    excerpt = (document.extracted_text or "")[:TAGGING_CHARS]
    if not excerpt.strip():
        return
    provider = get_llm_provider(max_retries=1)
    raw = provider.generate(SYSTEM_PROMPT, f"File name: {document.filename}\n\nDocument text (beginning):\n{excerpt}")
    usage_service.record(db, owner, "auto_tagging", provider.last_usage)
    db.commit()
    result = parse_enrichment(raw)
    if result["category"] and (document.category or "uncategorized") == "uncategorized":
        document.category = result["category"]
    if result["tags"] and not document.tags:
        document.tags = result["tags"]
    if result["summary"]:
        document.ai_summary = result["summary"]
    if any(result["entities"].values()):
        document.entities = result["entities"]
    db.commit()


# ------------------------------------------------------------------ hook

def enrich_document(document_id: int) -> None:
    try:
        _enrich(document_id)
    except Exception:
        logger.exception("Enrichment failed for document %s", document_id)


def _enrich(document_id: int) -> None:
    db = SessionLocal()
    try:
        document = db.get(Document, document_id)
        if document is None or document.is_deleted or not (document.extracted_text or "").strip():
            return
        owner = db.get(User, document.owner_id)
        if owner is None:
            return
        document.simhash = simhash(document.extracted_text)
        document.near_duplicate_of_id = find_near_duplicate(db, document, owner) if document.simhash else None
        db.commit()
        if settings.auto_tagging_enabled:
            try:
                _tag(db, document, owner)
            except Exception:
                db.rollback()
                logger.warning("Automatic tagging failed for document %s", document_id, exc_info=True)
    finally:
        db.close()
