"""Document comparison.

Every comparison combines:

* an exact analysis that needs no AI (``app.services.comparison``): paragraph
  diff, matched sections, extracted values, similarity scores;
* an AI comparison from the RAG pipeline, which for two versions of one
  document is given the exact list of changes to explain.

Comparisons are saved for their owner, who can reopen, share (with colleagues
who can read every compared document), export or delete them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timezone
import json
import logging
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.embeddings.embedding_service import EmbeddingService
from app.ai.llm_provider import get_llm_provider
from app.ai.rag.prompt_templates import VERSION_COMPARISON_INSTRUCTIONS
from app.ai.rag.rag_service import RAGAnswer, RAGService
from app.api.deps import current_user
from app.api.v1.endpoints.summaries import authorized_scope, rag_response
from app.core.database import get_db
from app.document_processing.chunking.chunking_service import ChunkingService
from app.document_processing.ingestion.ingestion_service import IngestionService
from app.document_processing.normalization.text_normalizer import normalize_text
from app.models.audit_log import AuditLog
from app.models.comparison import Comparison
from app.models.document import Document
from app.services.comparison.analysis import ComparedText, analyze_many, analyze_pair, changes_digest, same_content
from app.services.comparison.export import export
from app.services.comparison.similarity import meaning_similarity
from app.services.document_storage import read_upload
from app.services.knowledge_scope import authorized_documents_query

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/comparison", tags=["Comparison"])

MAX_DOCUMENTS = 5
# The id given to a file compared without uploading it (real ids start at 1).
UPLOAD_ID = 0
MAX_UPLOAD_CHUNKS = 400
SAME_DOCUMENTS = "Both files are the same. Choose different files to compare."


class ComparisonRequest(BaseModel):
    left_document_id: int | None = None
    right_document_id: int | None = None
    document_ids: list[int] | None = Field(default=None, max_length=MAX_DOCUMENTS)
    focus: str | None = Field(default=None, max_length=500)
    mode: Literal["auto", "versions", "topics"] = "auto"

    def ids(self) -> list[int]:
        if self.document_ids:
            return list(self.document_ids)
        return [item for item in (self.left_document_id, self.right_document_id) if item is not None]


class ComparisonUpdate(BaseModel):
    is_shared: bool | None = None
    title: str | None = Field(default=None, min_length=1, max_length=600)


@dataclass
class Plan:
    texts: list[ComparedText]
    chunks: list
    filenames: dict[int, str]
    analysis: dict
    question: str
    instructions: str | None
    extra_context: str
    focus: str | None
    upload_filename: str | None = None
    rag: RAGService | None = None
    prepared: object = None
    documents: list[dict] = field(default_factory=list)

    @property
    def document_ids(self) -> list[int]:
        return [item.document_id for item in self.texts if item.document_id is not None]


class _Rejected(Exception):
    def __init__(self, response: JSONResponse):
        self.response = response


def _same_documents(names: list[str]) -> _Rejected:
    return _Rejected(JSONResponse(status_code=422, content={
        "detail": SAME_DOCUMENTS,
        "code": "same_documents",
        "filenames": names,
    }))


def _clean_focus(focus: str | None) -> str | None:
    focus = re.sub(r"\s+", " ", focus or "").strip()
    return focus or None


def _question(names: list[str], mode: str, focus: str | None) -> tuple[str, str | None]:
    if mode == "versions":
        question = (
            f"What changed from {names[0]} (first version) to {names[1]} (second version)? "
            "Explain the important changes, what was added and what was removed."
        )
        instructions = VERSION_COMPARISON_INSTRUCTIONS
    else:
        listed = ", ".join(names[:-1]) + f" and {names[-1]}"
        table = "a table" if len(names) == 2 else "a table with one column per document"
        question = (
            f"Compare the documents {listed}: what they have in common, where they differ "
            f"(present the differences as {table} when that helps), and what appears in only one of them."
        )
        instructions = None
    if focus:
        question += f" Focus on: {focus}"
    return question, instructions


def _build_plan(texts: list[ComparedText], chunks: list, filenames: dict[int, str], meaning, mode: str, focus: str | None) -> Plan:
    for i in range(len(texts)):
        for j in range(i + 1, len(texts)):
            if same_content(texts[i], texts[j]):
                raise _same_documents([texts[i].filename, texts[j].filename])
    if len(texts) == 2:
        analysis = analyze_pair(texts[0], texts[1], meaning.get((0, 1)), mode)
    else:
        analysis = analyze_many(texts, meaning)
    names = [item.filename for item in texts]
    question, instructions = _question(names, analysis["mode"], focus)
    # The exact diff only helps when the files are versions of one document.
    digest_source = analysis if analysis["mode"] == "versions" else {"facts": analysis.get("facts", [])}
    return Plan(
        texts=texts,
        chunks=chunks,
        filenames=filenames,
        analysis=analysis,
        question=question,
        instructions=instructions,
        extra_context=changes_digest(digest_source, names),
        focus=focus,
        documents=[{"key": item.key, "document_id": item.document_id, "filename": item.filename} for item in texts],
    )


def _plan_for_documents(db: Session, user, payload: ComparisonRequest) -> Plan:
    ids = payload.ids()
    if len(ids) < 2:
        raise HTTPException(status_code=422, detail="Choose at least two documents to compare")
    if len(ids) > MAX_DOCUMENTS:
        raise HTTPException(status_code=422, detail=f"Compare at most {MAX_DOCUMENTS} documents at once")
    if len(set(ids)) != len(ids):
        scope = authorized_scope(db, user, sorted(set(ids)))
        repeated = next(item for item in ids if ids.count(item) > 1)
        name = scope.filenames.get(repeated, "the document")
        raise _same_documents([name, name])
    scope = authorized_scope(db, user, ids)
    by_id = {document.id: document for document in scope.documents}
    texts = [
        ComparedText(f"document:{item}", item, by_id[item].filename, by_id[item].extracted_text or "", by_id[item].checksum)
        for item in ids
    ]
    meaning = {}
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            meaning[(i, j)] = meaning_similarity(db, ids[i], ids[j])
    return _build_plan(texts, scope.chunks, scope.filenames, meaning, payload.mode, _clean_focus(payload.focus))


def _read_uploaded_text(upload) -> str:
    with tempfile.TemporaryDirectory(prefix="ks-compare-") as folder:
        path = Path(folder) / f"upload{upload.suffix}"
        path.write_bytes(upload.data)
        try:
            text = IngestionService().extract(path)
        except Exception as exc:
            logger.info("Could not read uploaded file for comparison", exc_info=True)
            raise HTTPException(status_code=422, detail=f"Could not read {upload.filename}: {exc}") from exc
    return normalize_text(text or "")


def _plan_for_upload(db: Session, user, file: UploadFile, document_id: int, mode: str, focus: str | None) -> Plan:
    upload = read_upload(file)
    scope = authorized_scope(db, user, [document_id])
    document = scope.documents[0]
    text = _read_uploaded_text(upload)
    if not text.strip():
        raise HTTPException(status_code=422, detail=f"No text could be read from {upload.filename}")
    label = upload.filename if upload.filename != document.filename else f"{upload.filename} (uploaded)"
    chunks = [
        SimpleNamespace(
            id=f"upload:{chunk.index}", document_id=UPLOAD_ID, chunk_index=chunk.index, chunk_text=chunk.text,
            page_number=chunk.page_number, embedding_json=None, embedding_model=None,
        )
        for chunk in ChunkingService().chunk(text)[:MAX_UPLOAD_CHUNKS]
    ]
    texts = [
        ComparedText(f"document:{document.id}", document.id, document.filename, document.extracted_text or "", document.checksum),
        ComparedText("upload", None, label, text, upload.checksum),
    ]
    filenames = {**scope.filenames, UPLOAD_ID: label}
    plan = _build_plan(texts, list(scope.chunks) + chunks, filenames, {(0, 1): None}, mode, _clean_focus(focus))
    plan.upload_filename = upload.filename
    return plan


def _focus_ids(plan: Plan) -> list[int]:
    return [item.document_id if item.document_id is not None else UPLOAD_ID for item in plan.texts]


def _new_rag(db: Session) -> RAGService:
    return RAGService(db, llm_provider_factory=get_llm_provider, embedding_service_factory=EmbeddingService)


def _prepare(db: Session, plan: Plan) -> None:
    plan.rag = _new_rag(db)
    plan.prepared = plan.rag.prepare(
        plan.question, plan.chunks, plan.filenames, intent="comparison", focus_document_ids=_focus_ids(plan),
        instructions=plan.instructions, extra_context=plan.extra_context,
    )


def _base_body(plan: Plan) -> dict:
    names = [item.filename for item in plan.texts]
    first, second = plan.texts[0], plan.texts[1]
    return {
        "title": " vs ".join(names),
        "documents": plan.documents,
        "mode": plan.analysis["mode"],
        "focus": plan.focus,
        "upload_filename": plan.upload_filename,
        "analysis": plan.analysis,
        # Fields kept for older clients.
        "left_document_id": first.document_id,
        "right_document_id": second.document_id,
        "left_filename": first.filename,
        "right_filename": second.filename,
        "similarity_score": plan.analysis.get("scores", {}).get("vocabulary", 0.0),
    }


def _saved_fields(row: Comparison, user) -> dict:
    created = row.created_at
    if created is not None and created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return {
        "id": row.id,
        "title": row.title,
        "is_shared": row.is_shared,
        "is_owner": row.owner_id == user.id,
        "created_at": created.isoformat() if created else None,
    }


def _save(db: Session, user, plan: Plan, result: RAGAnswer, rag: RAGService) -> dict:
    body = {**_base_body(plan), **rag_response(result, rag, db, user)}
    row = Comparison(
        organization_id=user.organization_id,
        owner_id=user.id,
        title=body["title"][:600],
        document_ids=json.dumps(plan.document_ids),
        mode=plan.analysis["mode"],
        focus=plan.focus,
        upload_filename=plan.upload_filename,
        result_json=json.dumps(body, default=str, ensure_ascii=False),
    )
    db.add(row)
    db.add(AuditLog(user_id=user.id, action="documents_compared", details={
        "document_ids": plan.document_ids, "mode": plan.analysis["mode"], "uploaded_file": plan.upload_filename,
    }))
    db.flush()
    body.update(_saved_fields(row, user))
    db.commit()
    return body


def _run(db: Session, user, plan: Plan) -> dict:
    _prepare(db, plan)
    rag, prepared = plan.rag, plan.prepared
    if prepared.early is not None:
        result = prepared.early
    else:
        try:
            result = rag.finalize(prepared, rag.generate(prepared))
        except Exception as exc:
            result = rag.failure(prepared, exc)
    return _save(db, user, plan, result, rag)


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str, ensure_ascii=False)}\n\n"


def _stream(db: Session, user, plan: Plan) -> StreamingResponse:
    """Server-sent events: `analysis` (exact results, at once), `meta` (sources),
    `token` (AI text as written), then `done` (the saved comparison) or `error`."""
    _prepare(db, plan)
    rag, prepared = plan.rag, plan.prepared
    user_id = user.id
    bind = db.get_bind()
    analysis_event = {**_base_body(plan)}
    meta = {"sources": [source.to_dict() for source in prepared.sources], "retrieval": prepared.retrieval}

    def events():
        yield _sse("analysis", analysis_event)
        yield _sse("meta", meta)
        pieces: list[str] = []
        # The request's session may be closed while this streams.
        with Session(bind=bind) as stream_db:
            stream_user = stream_db.get(type(user), user_id)
            try:
                if prepared.early is not None:
                    result = prepared.early
                else:
                    try:
                        for piece in rag.stream(prepared):
                            pieces.append(piece)
                            yield _sse("token", {"text": piece})
                        result = rag.finalize(prepared, "".join(pieces))
                    except GeneratorExit:
                        raise
                    except Exception as exc:
                        result = rag.failure(prepared, exc)
                yield _sse("done", _save(stream_db, stream_user, plan, result, rag))
            except GeneratorExit:
                raise
            except Exception:
                logger.exception("Streaming comparison failed")
                stream_db.rollback()
                yield _sse("error", {"detail": "The comparison could not be completed. Please try again."})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


# ---------------------------------------------------------------- endpoints

@router.post("/")
def compare_documents(payload: ComparisonRequest, db: Session = Depends(get_db), user=Depends(current_user)):
    try:
        return _run(db, user, _plan_for_documents(db, user, payload))
    except _Rejected as rejected:
        return rejected.response


@router.post("/stream")
def compare_documents_stream(payload: ComparisonRequest, db: Session = Depends(get_db), user=Depends(current_user)):
    try:
        return _stream(db, user, _plan_for_documents(db, user, payload))
    except _Rejected as rejected:
        return rejected.response


@router.post("/file")
def compare_uploaded_file(
    file: UploadFile = File(...),
    document_id: int = Form(...),
    focus: str | None = Form(default=None, max_length=500),
    mode: Literal["auto", "versions", "topics"] = Form(default="auto"),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """Compare a file with an indexed document without adding the file to documents."""
    try:
        return _run(db, user, _plan_for_upload(db, user, file, document_id, mode, focus))
    except _Rejected as rejected:
        return rejected.response


@router.post("/file/stream")
def compare_uploaded_file_stream(
    file: UploadFile = File(...),
    document_id: int = Form(...),
    focus: str | None = Form(default=None, max_length=500),
    mode: Literal["auto", "versions", "topics"] = Form(default="auto"),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    try:
        return _stream(db, user, _plan_for_upload(db, user, file, document_id, mode, focus))
    except _Rejected as rejected:
        return rejected.response


# ------------------------------------------------------- saved comparisons

def _readable(db: Session, user, row: Comparison) -> bool:
    """Owners always; others only for a shared comparison in their organization
    when they can read every compared document."""
    if row.owner_id == user.id:
        return True
    if not row.is_shared or row.organization_id is None or row.organization_id != user.organization_id:
        return False
    ids = json.loads(row.document_ids or "[]")
    if not ids:
        return False
    query = authorized_documents_query(user, None, None).where(Document.id.in_(ids))
    readable = db.scalar(select(func.count()).select_from(query.subquery()))
    return readable == len(set(ids))


def _load(db: Session, user, comparison_id: int, *, owner: bool = False) -> Comparison:
    row = db.get(Comparison, comparison_id)
    if row is None or not _readable(db, user, row) or (owner and row.owner_id != user.id):
        raise HTTPException(status_code=404, detail="Comparison not found")
    return row


def _full(row: Comparison, user) -> dict:
    body = json.loads(row.result_json or "{}")
    body.update(_saved_fields(row, user))
    return body


@router.get("/saved")
def list_saved(limit: int = Query(default=30, ge=1, le=100), db: Session = Depends(get_db), user=Depends(current_user)):
    rows = db.scalars(
        select(Comparison).where(Comparison.owner_id == user.id).order_by(Comparison.created_at.desc(), Comparison.id.desc()).limit(limit)
    ).all()
    return [
        {
            **_saved_fields(row, user),
            "mode": row.mode,
            "focus": row.focus,
            "document_count": len(json.loads(row.document_ids or "[]")) + (1 if row.upload_filename else 0),
            "upload_filename": row.upload_filename,
        }
        for row in rows
    ]


@router.get("/saved/{comparison_id}")
def get_saved(comparison_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    return _full(_load(db, user, comparison_id), user)


@router.patch("/saved/{comparison_id}")
def update_saved(comparison_id: int, payload: ComparisonUpdate, db: Session = Depends(get_db), user=Depends(current_user)):
    row = _load(db, user, comparison_id, owner=True)
    if payload.is_shared is not None:
        if payload.is_shared and row.organization_id is None:
            raise HTTPException(status_code=422, detail="Sharing needs an organization: join or create one to share comparisons.")
        row.is_shared = payload.is_shared
    if payload.title is not None:
        row.title = payload.title.strip()
    db.commit()
    return _full(row, user)


@router.delete("/saved/{comparison_id}", status_code=204)
def delete_saved(comparison_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    row = _load(db, user, comparison_id, owner=True)
    db.delete(row)
    db.commit()
    return Response(status_code=204)


@router.get("/saved/{comparison_id}/export")
def export_saved(
    comparison_id: int,
    format: Literal["pdf", "docx", "md"] = Query(default="pdf"),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    row = _load(db, user, comparison_id)
    body = _full(row, user)
    body["title"] = row.title
    content, media_type, extension = export(body, format)
    name = re.sub(r"[^\w.-]+", "-", row.title).strip("-")[:120] or "comparison"
    filename = f"{name}.{extension}"
    ascii_name = filename.encode("ascii", "replace").decode().replace("?", "_").replace('"', "_")
    return Response(content, media_type=media_type, headers={
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })
