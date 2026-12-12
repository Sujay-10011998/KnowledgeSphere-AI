"""Cross-encoder reranking.

Bi-encoder (embedding) search compares query and passage vectors computed
independently; a cross-encoder reads the question and the passage together and
judges how well the passage answers it. It is too slow to run over a whole
corpus, so it reorders the few candidates that survived retrieval.

Failure-tolerant: if the model cannot be loaded, retrieval keeps its own order.
"""
from __future__ import annotations

from functools import lru_cache
import logging
import threading

from app.core.config import settings

logger = logging.getLogger(__name__)
_load_lock = threading.Lock()
_failed_models: set[str] = set()


@lru_cache(maxsize=2)
def _load_cross_encoder(model_name: str):
    from sentence_transformers import CrossEncoder

    return CrossEncoder(model_name, max_length=512)


def reranker_available() -> bool:
    return settings.reranker_enabled and settings.reranker_model not in _failed_models


def get_cross_encoder():
    if not reranker_available():
        return None
    model_name = settings.reranker_model
    with _load_lock:
        try:
            return _load_cross_encoder(model_name)
        except Exception:
            _failed_models.add(model_name)
            logger.warning("Reranker %s could not be loaded; using retrieval order", model_name, exc_info=True)
            return None


def rerank_scores(query: str, passages: list[str]) -> list[float] | None:
    """Relevance logits for each passage, or None when reranking is unavailable."""
    if not passages:
        return []
    model = get_cross_encoder()
    if model is None:
        return None
    try:
        scores = model.predict([(query, passage[:2000]) for passage in passages], show_progress_bar=False)
        return [float(score) for score in scores]
    except Exception:
        logger.warning("Reranking failed; using retrieval order", exc_info=True)
        return None


def warm_up() -> None:
    if reranker_available():
        if get_cross_encoder() is not None:
            logger.info("Reranker %s is ready", settings.reranker_model)
