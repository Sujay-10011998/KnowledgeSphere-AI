"""Similarity scores: vocabulary overlap, and meaning similarity from the
embeddings already stored for each chunk (no new embedding calls)."""
from __future__ import annotations

from collections import Counter
import json
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.retrieval.relevance import content_terms, semantic_thresholds
from app.models.document_chunk import DocumentChunk

logger = logging.getLogger(__name__)

MAX_CHUNKS = 300


def vocabulary_overlap(left: str, right: str) -> float:
    """Share of distinctive terms the two documents have in common (0..1)."""
    left_terms = set(content_terms(left[:200_000]))
    right_terms = set(content_terms(right[:200_000]))
    if not left_terms and not right_terms:
        return 1.0
    if not left_terms or not right_terms:
        return 0.0
    return len(left_terms & right_terms) / len(left_terms | right_terms)


def _calibrate(raw: float, model_name: str | None) -> float:
    """Map a raw cosine score onto 0..1 so unrelated text lands near 0.

    Embedding models give unrelated text a cosine well above 0 (bge: about
    0.4-0.5), so the raw value would make every pair look half-similar. The
    model's own relevance thresholds anchor the scale.
    """
    thresholds = semantic_thresholds(model_name)
    points = [(0.0, 0.0), (thresholds.weak, 0.15), (thresholds.strong, 0.6), (1.0, 1.0)]
    raw = max(0.0, min(1.0, raw))
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if raw <= x1:
            return y0 + (raw - x0) / (x1 - x0) * (y1 - y0) if x1 > x0 else y1
    return 1.0


def _vectors(db: Session, document_id: int) -> dict[str, list[list[float]]]:
    rows = db.execute(
        select(DocumentChunk.chunk_index, DocumentChunk.embedding_model, DocumentChunk.embedding_json)
        .where(DocumentChunk.document_id == document_id, DocumentChunk.embedding_json.is_not(None))
        .order_by(DocumentChunk.chunk_index)
    ).all()
    by_model: dict[str, list[list[float]]] = {}
    for _, model, raw in rows:
        try:
            by_model.setdefault(model or "", []).append(json.loads(raw))
        except (TypeError, ValueError):
            continue
    for model, vectors in by_model.items():
        if len(vectors) > MAX_CHUNKS:
            step = len(vectors) / MAX_CHUNKS
            by_model[model] = [vectors[int(position * step)] for position in range(MAX_CHUNKS)]
    return by_model


def meaning_similarity(db: Session, left_id: int, right_id: int) -> float | None:
    """Average best-match cosine between the two documents' chunks, both ways.

    None when the documents have no stored embeddings from a common model.
    """
    try:
        import numpy as np

        left, right = _vectors(db, left_id), _vectors(db, right_id)
        shared = Counter({model: min(len(left[model]), len(right[model])) for model in set(left) & set(right)})
        if not shared:
            return None
        model = shared.most_common(1)[0][0]
        a = np.asarray(left[model], dtype=np.float32)
        b = np.asarray(right[model], dtype=np.float32)
        if a.ndim != 2 or b.ndim != 2 or a.shape[1] != b.shape[1]:
            return None
        a /= np.linalg.norm(a, axis=1, keepdims=True).clip(min=1e-9)
        b /= np.linalg.norm(b, axis=1, keepdims=True).clip(min=1e-9)
        scores = a @ b.T
        raw = (float(scores.max(axis=1).mean()) + float(scores.max(axis=0).mean())) / 2
        return round(_calibrate(raw, model or None), 4)
    except Exception:
        logger.warning("Meaning similarity unavailable for documents %s and %s", left_id, right_id, exc_info=True)
        return None
