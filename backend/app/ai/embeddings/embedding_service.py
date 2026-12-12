from __future__ import annotations

from abc import ABC, abstractmethod
from functools import lru_cache
import threading

import httpx

from app.ai.embeddings.embedding_provider import EmbeddingProvider
from app.core.config import settings


class OllamaEmbeddingProvider(EmbeddingProvider):
    @property
    def model(self) -> str:
        return settings.ollama_embedding_model

    @property
    def dimensions(self) -> int:
        return 0

    def embed(self, texts: list[str]) -> list[list[float]]:
        response = httpx.post(
            f"{settings.ollama_base_url.rstrip('/')}/api/embed",
            json={"model": settings.ollama_embedding_model, "input": texts},
            timeout=120,
        )
        response.raise_for_status()
        vectors = response.json().get("embeddings", [])
        if len(vectors) != len(texts) or not vectors:
            raise RuntimeError("Ollama returned an unexpected embedding batch size")
        if len({len(vector) for vector in vectors}) != 1:
            raise RuntimeError("Ollama returned incompatible vector dimensions")
        return vectors


class SentenceTransformerEmbeddingProvider(EmbeddingProvider):
    def __init__(self) -> None:
        try:
            self._model = _load_sentence_transformer(settings.embedding_model)
        except ImportError as exc:
            raise RuntimeError(
                "Install sentence-transformers to use the sentence_transformers embedding provider"
            ) from exc
        get_dimension = getattr(self._model, "get_embedding_dimension", None)
        if get_dimension is None:
            get_dimension = self._model.get_sentence_embedding_dimension
        self._dimensions = int(get_dimension())

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = self._model.encode(texts, normalize_embeddings=True)
        return vectors.tolist()


_model_load_lock = threading.Lock()


@lru_cache(maxsize=2)
def _load_sentence_transformer_unlocked(model_name: str):
    import os

    from sentence_transformers import SentenceTransformer
    import torch

    # PyTorch defaults to the physical-core count; using every logical core
    # embeds about 30% faster on CPU (measured with bge-large on 4 cores / 8 threads).
    torch.set_num_threads(max(1, os.cpu_count() or 1))
    return SentenceTransformer(model_name)


def _load_sentence_transformer(model_name: str):
    # lru_cache alone is not thread-safe on a miss: two concurrent requests
    # (e.g. the processing worker and a search) would each load the
    # ~1.3 GB model. The lock makes the first load happen exactly once.
    with _model_load_lock:
        return _load_sentence_transformer_unlocked(model_name)


def create_embedding_provider() -> EmbeddingProvider:
    provider = settings.embedding_provider.strip().lower()
    if provider == "openai":
        raise RuntimeError(
            "EMBEDDING_PROVIDER=openai is no longer supported (Groq has no embeddings API). "
            "Use sentence_transformers (local) or ollama."
        )
    if provider == "ollama":
        return OllamaEmbeddingProvider()
    if provider in {"sentence_transformers", "sentence-transformers"}:
        return SentenceTransformerEmbeddingProvider()
    raise RuntimeError(f"Unsupported embedding provider: {provider}")


class EmbeddingService:
    def __init__(self, provider: EmbeddingProvider | None = None) -> None:
        self.provider = provider or create_embedding_provider()

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = self.provider.embed(texts)
        if len(vectors) != len(texts):
            raise RuntimeError("Embedding provider returned an unexpected batch size")
        dimensions = {len(vector) for vector in vectors}
        if len(dimensions) != 1 or not next(iter(dimensions), 0):
            raise RuntimeError("Embedding provider returned invalid vector dimensions")
        return vectors

    @property
    def model_name(self) -> str:
        return str(
            getattr(self.provider, "model", None)
            or getattr(self.provider, "model_name", None)
            or settings.embedding_model
        )