"""Approved FAQ answers: pinned answers served first when a later question matches."""
from __future__ import annotations

import json
import logging
import math
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings.embedding_service import EmbeddingService
from app.core.config import settings
from app.models.collaboration import FaqEntry
from app.models.knowledge_base import KnowledgeBase
from app.models.workspace import WorkspaceMember

logger = logging.getLogger(__name__)

_NON_WORD = re.compile(r"[^\w\s]+", re.UNICODE)
_SPACES = re.compile(r"\s+")


def normalize_question(text: str) -> str:
    """Lowercase, no punctuation, single spaces: "What's  the VPN?" -> "whats the vpn"."""
    text = (text or "").lower().replace("’", "'").replace("'", "")
    return _SPACES.sub(" ", _NON_WORD.sub(" ", text)).strip()


def embed_question(question: str, service=None) -> str | None:
    """JSON {"model", "vector"} for the question, or None when embeddings are unavailable."""
    try:
        service = service or EmbeddingService()
        vector = service.embed([question])[0]
        return json.dumps({"model": getattr(service, "model_name", None), "vector": [float(value) for value in vector]})
    except Exception:
        logger.warning("Could not embed an FAQ question; keyword matching only", exc_info=True)
        return None


def _vector(stored: str | None) -> tuple[str | None, list[float]] | None:
    if not stored:
        return None
    try:
        data = json.loads(stored)
        if isinstance(data, list):
            return None, [float(value) for value in data]
        return data.get("model"), [float(value) for value in data.get("vector") or []]
    except (ValueError, TypeError, AttributeError):
        return None


def cosine(left: list[float], right: list[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return dot / norm if norm else 0.0


def visible_knowledge_base_ids(db: Session, user) -> set[int]:
    """Knowledge bases the user may use (same rules as the knowledge-bases API)."""
    query = select(KnowledgeBase.id)
    if user.organization_id is not None:
        query = query.where(KnowledgeBase.organization_id == user.organization_id)
        if user.role != "ADMIN":
            query = query.where(
                KnowledgeBase.workspace_id.is_(None)
                | KnowledgeBase.workspace_id.in_(select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user.id))
            )
    else:
        query = query.where(KnowledgeBase.created_by == user.id)
    return set(db.scalars(query).all())


def scoped_entries_query(db: Session, user, knowledge_base_id: int | None, active_only: bool = True):
    """FAQ entries that apply to the user's question: the organization's (or the user's own
    without an organization); for a knowledge base its entries and the global ones,
    otherwise the global ones and those of knowledge bases the user can use."""
    query = select(FaqEntry)
    if active_only:
        query = query.where(FaqEntry.is_active.is_(True))
    if user.organization_id is not None:
        query = query.where(FaqEntry.organization_id == user.organization_id)
    else:
        query = query.where(FaqEntry.organization_id.is_(None), FaqEntry.created_by == user.id)
    if knowledge_base_id is not None:
        query = query.where(FaqEntry.knowledge_base_id.is_(None) | (FaqEntry.knowledge_base_id == knowledge_base_id))
    else:
        visible = visible_knowledge_base_ids(db, user)
        query = query.where(FaqEntry.knowledge_base_id.is_(None) | FaqEntry.knowledge_base_id.in_(visible or {-1}))
    return query


def find_approved_answer(db, user, question: str, knowledge_base_id: int | None, embedding_service=None):
    """The active FaqEntry the user may see that matches the question, or None.

    Cosine similarity of the question embeddings >= settings.faq_match_threshold
    wins; without embeddings (or no close match) an exact normalized-text match
    does. The match's use_count is incremented: the caller commits.
    """
    try:
        entries = list(db.scalars(scoped_entries_query(db, user, knowledge_base_id)).all())
    except Exception:
        logger.warning("Could not read FAQ entries", exc_info=True)
        return None
    if not entries or not (question or "").strip():
        return None
    # Entries of the selected knowledge base come before global ones.
    entries.sort(key=lambda item: (item.knowledge_base_id is None, -(item.use_count or 0), item.id))

    best = None
    stored = [(entry, _vector(entry.embedding_json)) for entry in entries]
    if any(vector for _entry, vector in stored):
        try:
            service = embedding_service or EmbeddingService()
            query_vector = [float(value) for value in service.embed([question])[0]]
            model = getattr(service, "model_name", None)
            best_score = settings.faq_match_threshold
            for entry, vector in stored:
                if not vector or (vector[0] and model and vector[0] != model):
                    continue
                score = cosine(query_vector, vector[1])
                if score >= best_score and (best is None or score > best_score):
                    best, best_score = entry, score
        except Exception:
            logger.warning("FAQ semantic match unavailable; using exact matching", exc_info=True)
            best = None
    if best is None:
        wanted = normalize_question(question)
        best = next((entry for entry in entries if wanted and normalize_question(entry.question) == wanted), None)
    if best is not None:
        best.use_count = (best.use_count or 0) + 1
    return best
