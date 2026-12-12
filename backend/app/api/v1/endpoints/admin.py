from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.database import get_db
from app.models.document import Document
from app.models.user import User
from app.models.audit_log import AuditLog
from app.models.chat import ChatMessage, ChatSession
from app.models.llm_usage import LLMUsage

router = APIRouter(prefix="/admin", tags=["Admin"])


@router.get("/analytics")
def analytics(db: Session = Depends(get_db), user=Depends(current_user)):
    if user.role != "ADMIN":
        raise HTTPException(status_code=403, detail="Administrator role required")
    user_count = db.scalar(select(func.count(User.id)).where(
        User.organization_id == user.organization_id,
        User.is_deleted.is_(False),
    ))
    document_count = db.scalar(select(func.count(Document.id)).where(
        Document.organization_id == user.organization_id,
        Document.is_deleted.is_(False),
    ))
    return {"organization_id": user.organization_id, "users": user_count, "documents": document_count}


def _require_admin(user) -> None:
    if user.role != "ADMIN":
        raise HTTPException(status_code=403, detail="Administrator role required")


def _usage_scope(user):
    """Usage rows of the admin's organization (or, without one, their own)."""
    if user.organization_id is not None:
        return LLMUsage.organization_id == user.organization_id
    return LLMUsage.user_id == user.id


@router.get("/usage")
def usage_report(
    days: int = Query(default=30, ge=1, le=365),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """LLM tokens and estimated cost, by model, operation, day and user."""
    _require_admin(user)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    scope = (_usage_scope(user), LLMUsage.created_at >= since)

    def grouped(*columns):
        return db.execute(
            select(
                *columns,
                func.count(LLMUsage.id),
                func.coalesce(func.sum(LLMUsage.input_tokens), 0),
                func.coalesce(func.sum(LLMUsage.output_tokens), 0),
                func.coalesce(func.sum(LLMUsage.cost_usd), 0.0),
            ).where(*scope).group_by(*columns)
        ).all()

    def row(keys, values):
        calls, input_tokens, output_tokens, cost = values
        return {**keys, "calls": calls, "input_tokens": int(input_tokens), "output_tokens": int(output_tokens),
                "cost_usd": round(float(cost), 4)}

    totals = db.execute(select(
        func.count(LLMUsage.id),
        func.coalesce(func.sum(LLMUsage.input_tokens), 0),
        func.coalesce(func.sum(LLMUsage.output_tokens), 0),
        func.coalesce(func.sum(LLMUsage.cost_usd), 0.0),
        func.coalesce(func.avg(LLMUsage.latency_ms), 0),
    ).where(*scope)).one()
    day = func.date(LLMUsage.created_at)
    by_user = db.execute(
        select(User.id, User.full_name, User.email, func.count(LLMUsage.id), func.coalesce(func.sum(LLMUsage.cost_usd), 0.0))
        .join(User, User.id == LLMUsage.user_id)
        .where(*scope)
        .group_by(User.id, User.full_name, User.email)
        .order_by(func.sum(LLMUsage.cost_usd).desc())
        .limit(10)
    ).all()
    return {
        "days": days,
        "totals": {
            **row({}, totals[:4]),
            "avg_latency_ms": int(totals[4] or 0),
        },
        "by_model": sorted(
            (row({"provider": provider, "model": model}, rest) for provider, model, *rest in grouped(LLMUsage.provider, LLMUsage.model)),
            key=lambda item: item["cost_usd"], reverse=True,
        ),
        "by_operation": [row({"operation": operation}, rest) for operation, *rest in grouped(LLMUsage.operation)],
        "by_day": sorted(
            (row({"day": str(value)}, rest) for value, *rest in grouped(day)),
            key=lambda item: item["day"],
        ),
        "top_users": [
            {"id": uid, "name": name or email, "calls": calls, "cost_usd": round(float(cost), 4)}
            for uid, name, email, calls, cost in by_user
        ],
    }


def feedback_conditions(user, since: datetime) -> tuple:
    """Rated answers in the admin's organization (or, without one, their own chats) since `since`."""
    sessions = select(ChatSession.id).where(
        (ChatSession.organization_id == user.organization_id)
        if user.organization_id is not None else (ChatSession.user_id == user.id)
    )
    return (ChatMessage.session_id.in_(sessions), ChatMessage.feedback.is_not(None), ChatMessage.feedback_at >= since)


def negative_feedback(db: Session, user, since: datetime, limit: int, *, include_sources: bool = False) -> list[dict]:
    """The most recent thumbs-down answers with the question that was asked."""
    negatives = db.scalars(
        select(ChatMessage).where(*feedback_conditions(user, since), ChatMessage.feedback == "down")
        .order_by(ChatMessage.feedback_at.desc()).limit(limit)
    ).all()
    items = []
    for answer in negatives:
        question = db.scalar(select(ChatMessage.content).where(
            ChatMessage.session_id == answer.session_id, ChatMessage.id < answer.id, ChatMessage.role == "user",
        ).order_by(ChatMessage.id.desc()).limit(1))
        item = {
            "message_id": answer.id,
            "session_id": answer.session_id,
            "question": question,
            "answer": answer.content[:1500],
            "comment": answer.feedback_comment,
            "confidence": (answer.citation_metadata or {}).get("confidence"),
            "created_at": answer.feedback_at,
        }
        if include_sources:
            sources = (answer.citation_metadata or {}).get("sources") or []
            cited = [source for source in sources if isinstance(source, dict) and source.get("cited")] or [
                source for source in sources if isinstance(source, dict)
            ]
            item["sources"] = [
                {"document_id": source.get("document_id"), "filename": source.get("filename"), "page_number": source.get("page_number")}
                for source in cited[:5]
            ]
            item["model"] = answer.model
        items.append(item)
    return items


@router.get("/feedback")
def feedback_report(
    days: int = Query(default=30, ge=1, le=365),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """Answer ratings, and the most recent poorly rated answers with their questions."""
    _require_admin(user)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    base = feedback_conditions(user, since)
    counts = dict(db.execute(select(ChatMessage.feedback, func.count(ChatMessage.id)).where(*base).group_by(ChatMessage.feedback)).all())
    items = negative_feedback(db, user, since, limit)
    up, down = counts.get("up", 0), counts.get("down", 0)
    return {
        "days": days,
        "up": up,
        "down": down,
        "satisfaction": round(up / (up + down), 3) if up + down else None,
        "recent_negative": items,
    }


@router.get("/audit")
def audit_logs(
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    if user.role != "ADMIN":
        raise HTTPException(status_code=403, detail="Administrator role required")
    logs = db.scalars(select(AuditLog).where(
        (AuditLog.user_id == None) | (AuditLog.user_id.in_(select(User.id).where(User.organization_id == user.organization_id)))
    ).order_by(AuditLog.id.desc()).limit(limit)).all()
    return [
        {
            "id": item.id,
            "user_id": item.user_id,
            "action": item.action,
            "details": item.details,
            "created_at": item.created_at,
        }
        for item in logs
    ]


@router.get("/llm-status")
def llm_status(user=Depends(current_user)):
    """Which LLM providers (primary and fallbacks) are configured. Never returns credentials."""
    _require_admin(user)
    from app.ai.llm_provider import llm_status as describe
    from app.core.config import settings
    from app.core.tracing import tracing_enabled

    return {
        **describe(),
        "tracing": {
            "enabled": tracing_enabled(),
            "exporter": ("otlp" if settings.otel_exporter_otlp_endpoint.strip() else "console") if settings.otel_enabled else None,
            "service_name": settings.otel_service_name,
        },
    }
