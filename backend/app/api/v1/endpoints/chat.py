from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import re
import time

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from app.ai.embeddings.embedding_service import EmbeddingService
from app.ai.llm_provider import get_llm_provider
from app.ai.rag.citation_service import CitationService, Source
from app.ai.rag.rag_service import PreparedAnswer, RAGAnswer, RAGService, Turn
from app.api.deps import current_user
from app.core.config import settings
from app.core.database import get_db
from app.document_processing.pipeline.processing_pipeline import DocumentProcessingPipeline  # noqa: F401  (patched in tests)
from app.models.audit_log import AuditLog
from app.models.chat import ChatMessage, ChatSession
from app.models.document import Document
from app.models.knowledge_base import KnowledgeBase
from app.services import answer_cache, answer_freshness, usage_service
from app.services.authorization_service import require_workspace_access
from app.services.knowledge_scope import KnowledgeScope, authorized_documents_query, load_knowledge_scope

router = APIRouter(prefix="/chat", tags=["Chat"])
logger = logging.getLogger(__name__)


def _conversation(db: Session, session_id: int, current_message_id: int) -> tuple[list[Turn], list[int]]:
    """Turns before the current question, and the documents the last answer cited."""
    previous = list(reversed(db.scalars(
        select(ChatMessage).where(
            ChatMessage.session_id == session_id,
            ChatMessage.id < current_message_id,
        ).order_by(ChatMessage.id.desc()).limit(6)
    ).all()))
    history = [Turn(item.role, item.content) for item in previous]
    document_ids: list[int] = []
    last_answer = next((item for item in reversed(previous) if item.role == "assistant"), None)
    if last_answer is not None:
        for citation in (last_answer.citation_metadata or {}).get("citations", []) or []:
            document_id = citation.get("document_id") if isinstance(citation, dict) else None
            if isinstance(document_id, int) and document_id not in document_ids:
                document_ids.append(document_id)
    return history, document_ids


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=10000)
    session_id: int | None = None
    workspace_id: int | None = None
    knowledge_base_id: int | None = None
    # Documents attached to the question (1-3): the answer is about them only.
    document_ids: list[int] | None = Field(default=None, max_length=3)
    # Replace this assistant answer with a fresh one to the same question.
    regenerate_message_id: int | None = None
    # Deep research: plan several searches and answer across documents (more tokens).
    deep_research: bool = False


class FavoriteUpdate(BaseModel):
    is_favorite: bool


class SessionUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class FeedbackUpdate(BaseModel):
    rating: str | None = Field(default=None, pattern=r"^(up|down)$")  # None clears it
    comment: str | None = Field(default=None, max_length=2000)


@dataclass
class Turnstate:
    # Plain ids, not ORM objects: a streamed answer is saved after the
    # request's database session has gone.
    session_id: int
    question_message_id: int
    question: str
    workspace_id: int | None
    scope: KnowledgeScope
    rag: RAGService
    prepared: PreparedAnswer
    attachments: list[dict] | None = None
    cache_key: str | None = None  # store the answer under this key when it is generated


def _owned_session(db: Session, user, session_id: int) -> ChatSession:
    session = db.scalar(select(ChatSession).where(
        ChatSession.id == session_id,
        ChatSession.user_id == user.id,
    ))
    if not session:
        raise HTTPException(status_code=404, detail="Chat session not found")
    return session


def _conversation_attachments(db: Session, session_id: int, before_message_id: int) -> list[int]:
    """Documents attached to earlier questions in this chat, most recent first (at most 3)."""
    ids: list[int] = []
    for message in db.scalars(select(ChatMessage).where(
        ChatMessage.session_id == session_id,
        ChatMessage.role == "user",
        ChatMessage.id < before_message_id,
    ).order_by(ChatMessage.id.desc())).all():
        for item in (message.citation_metadata or {}).get("attachments") or []:
            if item.get("document_id") not in ids:
                ids.append(item["document_id"])
        if len(ids) >= settings.max_attached_documents:
            break
    return ids[: settings.max_attached_documents]


def _attachments(db: Session, user, workspace_id, knowledge_base, document_ids: list[int]) -> list[dict]:
    """The attached documents, in the order given; 404 unless the user may read every one."""
    ids = list(dict.fromkeys(document_ids))
    if len(ids) > settings.max_attached_documents:
        raise HTTPException(status_code=422, detail=f"Attach at most {settings.max_attached_documents} documents")
    found = {
        document.id: document.filename
        for document in db.scalars(
            authorized_documents_query(user, workspace_id, knowledge_base).where(Document.id.in_(ids))
        ).all()
    }
    if len(found) != len(ids):
        raise HTTPException(status_code=404, detail="One or more attached documents are not available to you")
    return [{"document_id": item, "filename": found[item]} for item in ids]


def _start_turn(payload: ChatRequest, db: Session, user) -> Turnstate:
    """Authorize, record the question, and run retrieval (everything before generation)."""
    workspace_id = payload.workspace_id
    if workspace_id is not None:
        require_workspace_access(db, user, workspace_id)
    knowledge_base = None
    if payload.knowledge_base_id is not None:
        knowledge_base = db.scalar(select(KnowledgeBase).where(
            KnowledgeBase.id == payload.knowledge_base_id,
            (KnowledgeBase.organization_id == user.organization_id)
            if user.organization_id is not None
            else (KnowledgeBase.created_by == user.id),
        ))
        if not knowledge_base:
            raise HTTPException(status_code=404, detail="Knowledge base not found")
        if knowledge_base.workspace_id is not None:
            require_workspace_access(db, user, knowledge_base.workspace_id)
        if workspace_id and knowledge_base.workspace_id and workspace_id != knowledge_base.workspace_id:
            raise HTTPException(status_code=409, detail="Knowledge base belongs to another workspace")
        workspace_id = workspace_id or knowledge_base.workspace_id

    attachments = _attachments(db, user, workspace_id, knowledge_base, payload.document_ids) if payload.document_ids else None

    if payload.session_id:
        session = _owned_session(db, user, payload.session_id)
        if workspace_id is not None and session.workspace_id != workspace_id:
            raise HTTPException(status_code=403, detail="Chat session belongs to another workspace")
        workspace_id = workspace_id or session.workspace_id
    else:
        if payload.regenerate_message_id is not None:
            raise HTTPException(status_code=422, detail="session_id is required to regenerate an answer")
        session = ChatSession(
            organization_id=user.organization_id,
            workspace_id=workspace_id,
            user_id=user.id,
            title=payload.question[:200],
        )
        db.add(session)
        db.flush()

    if payload.regenerate_message_id is not None:
        answer = db.scalar(select(ChatMessage).where(
            ChatMessage.id == payload.regenerate_message_id,
            ChatMessage.session_id == session.id,
            ChatMessage.role == "assistant",
        ))
        if answer is None:
            raise HTTPException(status_code=404, detail="Answer to regenerate not found")
        question_message = db.scalar(select(ChatMessage).where(
            ChatMessage.session_id == session.id,
            ChatMessage.id < answer.id,
            ChatMessage.role == "user",
        ).order_by(ChatMessage.id.desc()).limit(1))
        if question_message is None:
            raise HTTPException(status_code=409, detail="The question for this answer no longer exists")
        if attachments is None:
            # Regenerate against the same attached documents, if they are still readable.
            stored = [item["document_id"] for item in (question_message.citation_metadata or {}).get("attachments") or []]
            if stored:
                attachments = _attachments(db, user, workspace_id, knowledge_base, stored)
        db.delete(answer)
        db.flush()
    else:
        question_message = ChatMessage(
            session_id=session.id, role="user", content=payload.question,
            citation_metadata={"attachments": attachments} if attachments else {},
        )
        db.add(question_message)
        db.flush()

    history, previous_document_ids = _conversation(db, session.id, question_message.id)
    attached_ids = [item["document_id"] for item in attachments] if attachments else None
    # No attachment on this question: documents attached earlier in the chat stay
    # in context (readable ones only: the scope below holds just those).
    conversation_ids = None if attached_ids else _conversation_attachments(db, session.id, question_message.id)
    scope = load_knowledge_scope(db, user, workspace_id, knowledge_base, document_ids=attached_ids)
    rag = RAGService(db, llm_provider_factory=get_llm_provider, embedding_service_factory=EmbeddingService)
    question = question_message.content
    started = time.perf_counter()
    fresh_question = not history and not conversation_ids and payload.regenerate_message_id is None
    key = answer_cache.cache_key(
        user.id, question, workspace_id=workspace_id, knowledge_base_id=payload.knowledge_base_id,
        attached_ids=attached_ids, deep=payload.deep_research, documents=scope.documents,
    ) if fresh_question else None
    early = (
        _approved_answer(db, user, question, payload, started) if fresh_question and not attachments else None
    ) or _table_answer(db, user, question, attachments, scope, started) \
        or (answer_cache.lookup(db, key) if key else None)
    if early is not None:
        prepared = PreparedAnswer(
            question=question, intent=early.retrieval.get("intent", "question"), sources=early.sources,
            retrieval=early.retrieval, limitations=early.evidence_limitations, started=started, early=early,
        )
        key = None  # nothing new to cache
    else:
        prepared = rag.prepare(
            question,
            scope.chunks,
            scope.filenames,
            history=history,
            previous_document_ids=previous_document_ids,
            documents=scope.documents,
            attached_document_ids=attached_ids,
            conversation_document_ids=conversation_ids,
            scope_name=knowledge_base.name if knowledge_base is not None and not attachments else None,
            deep=payload.deep_research,
        )
        if prepared.early is not None:
            key = None  # inventory lists and refusals are not cached
    return Turnstate(session.id, question_message.id, question, workspace_id, scope, rag, prepared, attachments, key)


def _approved_answer(db: Session, user, question: str, payload: "ChatRequest", started: float) -> RAGAnswer | None:
    """An approved FAQ answer matching the question, served before any search or AI call."""
    from app.services.faq_service import find_approved_answer

    try:
        entry = find_approved_answer(db, user, question, payload.knowledge_base_id)
    except Exception:
        logger.warning("FAQ lookup failed", exc_info=True)
        return None
    if entry is None:
        return None
    from app.services.collaboration_access import readable_document_ids

    pinned = [item for item in (entry.sources or []) if isinstance(item, dict)]
    # Sources the asker may not open are named but neither linked nor quoted.
    readable = readable_document_ids(db, user, {item.get("document_id") for item in pinned if item.get("document_id")})

    def _source(number: int, item: dict) -> Source:
        allowed = (item.get("document_id") or 0) in readable
        return Source(
            index=item.get("index") or number, document_id=item.get("document_id") if allowed else 0,
            filename=item.get("filename") or "document", page_number=item.get("page_number"),
            chunk_indexes=[item["chunk_index"]] if allowed and item.get("chunk_index") is not None else [],
            text=(item.get("excerpt") or "") if allowed else "", relevance=item.get("relevance") or "high",
            cited=item.get("cited", True), highlight=item.get("highlight") if allowed else None,
        )

    sources = [_source(number, item) for number, item in enumerate(pinned, start=1)]
    retrieval = {
        "intent": "faq", "mode": "faq", "query": question, "rewritten": False, "faq_id": entry.id,
        "documents_searched": len({source.document_id for source in sources}), "candidates": 0,
        "passages_used": len(sources), "duration_ms": int((time.perf_counter() - started) * 1000),
    }
    return RAGAnswer(entry.answer, sources, "high", [], retrieval, {"faq": {"id": entry.id, "question": entry.question}})


TABULAR_SUFFIXES = (".csv", ".tsv", ".xlsx", ".xlsm", ".xls")


def _table_answer(db: Session, user, question: str, attachments, scope: KnowledgeScope, started: float) -> RAGAnswer | None:
    """An exact calculation over the spreadsheets in scope, when the question asks for one."""
    documents = [document for document in scope.documents if document.filename.lower().endswith(TABULAR_SUFFIXES)]
    if not documents:
        return None
    from app.services.tabular_service import answer_table_question

    try:
        result = answer_table_question(db, user, question, documents, get_llm_provider)
    except Exception:
        logger.warning("Spreadsheet calculation failed; answering from text instead", exc_info=True)
        return None
    if not result:
        return None
    sources = [
        Source(
            index=number, document_id=item["document_id"], filename=item["filename"], page_number=None,
            chunk_indexes=[], text=(f"Sheet {item['sheet']}, " if item.get("sheet") else "") + f"{item.get('rows_scanned', 0)} rows calculated",
            relevance="high", cited=True,
        )
        for number, item in enumerate(result.get("sources") or [], start=1)
    ]
    retrieval = {
        "intent": "tabular", "mode": "tabular", "query": question, "rewritten": False,
        "documents_searched": len(documents), "candidates": len(documents), "passages_used": 0,
        "duration_ms": int((time.perf_counter() - started) * 1000),
    }
    return RAGAnswer(result.get("answer") or "", sources, "high", [], retrieval, {"tabular": result})


def _limitations(result: RAGAnswer, scope: KnowledgeScope, extra: list[str] | None = None) -> list[str]:
    limitations = list(result.evidence_limitations) + list(extra or [])
    if scope.processing_errors:
        limitations.append("Some authorized documents could not be processed: " + ", ".join(scope.processing_errors))
    if scope.pending_documents:
        limitations.append("Still processing, not searched yet: " + ", ".join(scope.pending_documents))
    return limitations


def _finish_turn(db: Session, user, turn: Turnstate, payload: ChatRequest, result: RAGAnswer, extra_limitations=None) -> dict:
    """Persist the answer (and its usage), and build the API response."""
    limitations = _limitations(result, turn.scope, extra_limitations)
    usage = usage_service.record_all(db, user, turn.rag.usage_calls)
    if turn.cache_key and not extra_limitations:
        answer_cache.store(db, turn.cache_key, user.id, result)
    metadata = result.to_metadata()
    metadata["evidence_limitations"] = limitations
    answer_message = ChatMessage(
        session_id=turn.session_id,
        role="assistant",
        content=result.answer,
        citation_metadata=metadata,
        model=usage[-1]["model"] if usage else None,
        token_usage={
            "input_tokens": sum(item["input_tokens"] for item in usage),
            "output_tokens": sum(item["output_tokens"] for item in usage),
            "cost_usd": round(sum(item["cost_usd"] for item in usage), 6),
            "calls": usage,
        } if usage else {},
    )
    db.add(answer_message)
    session = db.get(ChatSession, turn.session_id)
    session.updated_at = datetime.now(timezone.utc)
    db.add(AuditLog(
        user_id=user.id,
        action="chat_regenerated" if payload.regenerate_message_id else "chat_query",
        details={
            "session_id": turn.session_id,
            "workspace_id": turn.workspace_id,
            "knowledge_base_id": payload.knowledge_base_id,
            "document_ids": [item["document_id"] for item in turn.attachments] if turn.attachments else None,
        },
    ))
    db.commit()
    _emit_answered(user, turn, answer_message.id, result)
    cited = result.cited_sources
    return {
        "session_id": turn.session_id,
        "user_message_id": turn.question_message_id,
        "assistant_message_id": answer_message.id,
        "answer": result.answer,
        "citations": metadata["citations"],
        "sources": metadata["sources"],
        "supporting_excerpts": [source.text for source in cited[:3]],
        "confidence": result.confidence,
        "confidence_indicator": "evidence-found" if result.sources else "limited",
        "evidence_limitations": limitations,
        "retrieval": result.retrieval,
        "usage": answer_message.token_usage or None,
        "follow_ups": result.extra.get("follow_ups") or [],
        "tabular": result.extra.get("tabular"),
        "faq": result.extra.get("faq"),
    }


def _emit_answered(user, turn: Turnstate, message_id: int, result: RAGAnswer) -> None:
    """Webhook event "chat.answered" (when the webhook service is available)."""
    try:
        from app.services.webhook_service import emit_event
    except ImportError:
        return
    try:
        emit_event(user.organization_id, user.id, "chat.answered", {
            "session_id": turn.session_id,
            "message_id": message_id,
            "question": turn.question,
            "confidence": result.confidence,
            "documents": CitationService.document_citations(result.cited_sources),
        })
    except Exception:
        logger.warning("Could not emit the chat.answered webhook", exc_info=True)


@router.post("/")
def chat(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    turn = _start_turn(payload, db, user)
    if turn.prepared.early is not None:
        result = turn.prepared.early
    else:
        try:
            result = turn.rag.finalize(turn.prepared, turn.rag.generate(turn.prepared))
        except Exception as exc:
            result = turn.rag.failure(turn.prepared, exc)
    return _finish_turn(db, user, turn, payload, result)


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str, ensure_ascii=False)}\n\n"


@router.post("/stream")
def chat_stream(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """Server-sent events: `meta` (sources found), `token` (answer text as it is
    written, citations unresolved), then `done` (the final answer, exactly as
    POST /chat/ returns it) or `error`."""
    turn = _start_turn(payload, db, user)
    # The question (and a new session) must exist even if the client drops
    # the stream before the answer is saved.
    db.commit()
    user_id = user.id
    bind = db.get_bind()
    meta = {
        "session_id": turn.session_id,
        "user_message_id": turn.question_message_id,
        "sources": [source.to_dict() for source in turn.prepared.sources],
        "retrieval": turn.prepared.retrieval,
    }

    def events():
        yield _sse("meta", meta)
        pieces: list[str] = []
        finished = False
        # The request's session may already be closed while this streams;
        # persist the answer with a session of our own.
        with Session(bind=bind) as stream_db:
            stream_user = stream_db.get(type(user), user_id)
            try:
                if turn.prepared.early is not None:
                    result = turn.prepared.early
                else:
                    try:
                        for piece in turn.rag.stream(turn.prepared):
                            pieces.append(piece)
                            yield _sse("token", {"text": piece})
                        result = turn.rag.finalize(turn.prepared, "".join(pieces))
                    except GeneratorExit:
                        raise
                    except Exception as exc:
                        result = turn.rag.failure(turn.prepared, exc)
                body = _finish_turn(stream_db, stream_user, turn, payload, result)
                finished = True
                yield _sse("done", body)
            except GeneratorExit:
                # Client went away mid-answer: keep what was written so far.
                if not finished and pieces:
                    try:
                        partial = turn.rag.finalize(turn.prepared, "".join(pieces))
                        _finish_turn(stream_db, stream_user, turn, payload, partial,
                                     ["Generation was stopped before the answer was complete."])
                    except Exception:
                        logger.warning("Could not save a partial streamed answer", exc_info=True)
                raise
            except Exception:
                logger.exception("Streaming chat failed")
                stream_db.rollback()
                yield _sse("error", {"detail": "The answer could not be completed. Please try again."})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@router.get("/sessions")
def list_sessions(
    q: str | None = Query(default=None, max_length=200, description="Search titles and message text"),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    query = select(ChatSession).where(ChatSession.user_id == user.id)
    if q and q.strip():
        term = f"%{q.strip()}%"
        query = query.where(
            ChatSession.title.ilike(term)
            | exists().where(ChatMessage.session_id == ChatSession.id, ChatMessage.content.ilike(term))
        )
    sessions = db.scalars(
        query.order_by(ChatSession.is_favorite.desc(), ChatSession.updated_at.desc()).offset(offset).limit(limit)
    ).all()
    counts = dict(db.execute(
        select(ChatMessage.session_id, func.count(ChatMessage.id))
        .where(ChatMessage.session_id.in_([item.id for item in sessions]))
        .group_by(ChatMessage.session_id)
    ).all()) if sessions else {}
    return [
        {
            "id": item.id,
            "title": item.title,
            "is_favorite": item.is_favorite,
            "workspace_id": item.workspace_id,
            "message_count": counts.get(item.id, 0),
            "created_at": item.created_at,
            "updated_at": item.updated_at,
        }
        for item in sessions
    ]


@router.patch("/sessions/{session_id}")
def rename_session(
    session_id: int,
    payload: SessionUpdate,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    session = _owned_session(db, user, session_id)
    title = re.sub(r"\s+", " ", payload.title).strip()
    if not title:
        raise HTTPException(status_code=422, detail="Title cannot be empty")
    session.title = title
    db.commit()
    return {"id": session.id, "title": session.title}


def _message_response(item: ChatMessage, stale: list[dict] | None = None) -> dict:
    return {
        "id": item.id,
        "role": item.role,
        "content": item.content,
        "is_favorite": item.is_favorite,
        "citations": item.citation_metadata,
        "feedback": item.feedback,
        "feedback_comment": item.feedback_comment,
        "model": item.model,
        "usage": item.token_usage or None,
        # Cited documents changed (new version) or deleted since this answer.
        "stale_sources": stale or [],
        "created_at": item.created_at,
    }


@router.get("/sessions/{session_id}/messages")
def get_messages(
    session_id: int,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    _owned_session(db, user, session_id)
    messages = db.scalars(select(ChatMessage).where(
        ChatMessage.session_id == session_id
    ).order_by(ChatMessage.id)).all()
    stale = answer_freshness.stale_sources(db, messages)
    return [_message_response(item, stale.get(item.id)) for item in messages]


@router.get("/sessions/{session_id}/export")
def export_session(
    session_id: int,
    format: str = Query(default="markdown", pattern=r"^(markdown|json)$"),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    session = _owned_session(db, user, session_id)
    messages = db.scalars(select(ChatMessage).where(ChatMessage.session_id == session_id).order_by(ChatMessage.id)).all()
    safe_title = re.sub(r"[^A-Za-z0-9._-]+", "-", session.title).strip("-")[:60] or f"conversation-{session.id}"
    if format == "json":
        body = json.dumps({
            "id": session.id,
            "title": session.title,
            "created_at": session.created_at,
            "messages": [_message_response(item) for item in messages],
        }, default=str, indent=2, ensure_ascii=False)
        return Response(body, media_type="application/json", headers={
            "Content-Disposition": f'attachment; filename="{safe_title}.json"',
        })
    lines = [f"# {session.title}", "", f"_Exported {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC_", ""]
    for item in messages:
        if item.role == "user":
            lines += ["## Question", "", item.content, ""]
            continue
        lines += ["## Answer", "", item.content, ""]
        sources = (item.citation_metadata or {}).get("sources") or []
        cited = [source for source in sources if source.get("cited")] or sources
        if cited:
            lines += ["**Sources**", ""]
            for source in cited:
                page = f", page {source['page_number']}" if source.get("page_number") else ""
                lines.append(f"- [{source.get('index')}] {source.get('filename')}{page}")
            lines.append("")
    return Response("\n".join(lines), media_type="text/markdown; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{safe_title}.md"',
    })


@router.put("/sessions/{session_id}/messages/{message_id}/feedback")
def set_feedback(
    session_id: int,
    message_id: int,
    payload: FeedbackUpdate,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    _owned_session(db, user, session_id)
    message = db.scalar(select(ChatMessage).where(
        ChatMessage.id == message_id,
        ChatMessage.session_id == session_id,
        ChatMessage.role == "assistant",
    ))
    if not message:
        raise HTTPException(status_code=404, detail="Answer not found")
    message.feedback = payload.rating
    message.feedback_comment = (payload.comment or "").strip() or None if payload.rating else None
    message.feedback_at = datetime.now(timezone.utc) if payload.rating else None
    db.add(AuditLog(user_id=user.id, action="answer_feedback", details={
        "message_id": message.id, "rating": payload.rating,
    }))
    db.commit()
    return {"id": message.id, "feedback": message.feedback, "feedback_comment": message.feedback_comment}


@router.patch("/sessions/{session_id}/favorite")
def update_session_favorite(
    session_id: int,
    payload: FavoriteUpdate,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    session = _owned_session(db, user, session_id)
    session.is_favorite = payload.is_favorite
    db.commit()
    return {"id": session.id, "is_favorite": session.is_favorite}


@router.patch("/sessions/{session_id}/messages/{message_id}/favorite")
def update_message_favorite(
    session_id: int,
    message_id: int,
    payload: FavoriteUpdate,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    session = _owned_session(db, user, session_id)
    message = db.scalar(select(ChatMessage).where(
        ChatMessage.id == message_id,
        ChatMessage.session_id == session.id,
    ))
    if not message:
        raise HTTPException(status_code=404, detail="Chat message not found")
    message.is_favorite = payload.is_favorite
    db.commit()
    return {"id": message.id, "is_favorite": message.is_favorite}


@router.delete("/sessions/{session_id}/messages/{message_id}", status_code=204)
def delete_message(
    session_id: int,
    message_id: int,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    session = _owned_session(db, user, session_id)
    messages = db.scalars(select(ChatMessage).where(
        ChatMessage.session_id == session.id,
    ).order_by(ChatMessage.id)).all()
    message_index = next(
        (index for index, item in enumerate(messages) if item.id == message_id),
        None,
    )
    if message_index is None:
        raise HTTPException(status_code=404, detail="Chat message not found")
    message = messages[message_index]
    if message.role != "user":
        raise HTTPException(status_code=422, detail="Only user questions can be deleted")
    db.delete(message)
    if (
        message_index + 1 < len(messages)
        and messages[message_index + 1].role == "assistant"
    ):
        db.delete(messages[message_index + 1])
    db.commit()
    return None


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session(
    session_id: int,
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    session = _owned_session(db, user, session_id)
    db.delete(session)
    db.commit()
