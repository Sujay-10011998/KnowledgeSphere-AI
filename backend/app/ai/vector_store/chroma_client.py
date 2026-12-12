"""ChromaDB vector store for document chunk embeddings.

One persistent collection per embedding model (vectors of different models
are not comparable, and usually differ in dimension), using cosine distance.
Chroma holds vectors for retrieval; the SQL database stays the source of truth
for text, permissions and the embeddings themselves, so the index can always
be rebuilt from it.

Authorization is never delegated to the vector store: callers resolve the set
of documents the user may read in SQL and Chroma only searches within it.
"""
from __future__ import annotations

import time

from hashlib import sha1
import logging
import re
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def collection_name_for(base: str, model_name: str) -> str:
    # Chroma names: 3-512 chars of [A-Za-z0-9._-], starting/ending alphanumeric.
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", model_name).strip("-._")[:60] or "model"
    digest = sha1(model_name.encode("utf-8")).hexdigest()[:8]
    return f"{re.sub(r'[^A-Za-z0-9._-]+', '-', base).strip('-._') or 'ks'}-{slug}-{digest}"


class ChromaClient:
    """Embedded (files under persist_directory) or a Chroma server (mode="http")."""

    def __init__(
        self,
        persist_directory: str,
        collection_name: str = "knowledge_documents",
        *,
        mode: str = "embedded",
        host: str = "localhost",
        port: int = 8000,
        ssl: bool = False,
    ) -> None:
        self.persist_directory = Path(persist_directory)
        self.collection_name = collection_name
        self.mode = mode.strip().lower()
        self.host, self.port, self.ssl = host, port, ssl
        self._client = None
        self._collections: dict[str, Any] = {}
        self._lock = threading.RLock()

    def _connect(self):
        if self._client is None:
            try:
                import chromadb
                from chromadb.config import Settings as ChromaSettings
            except ImportError as exc:
                raise RuntimeError("ChromaDB is not installed (pip install chromadb)") from exc
            if self.mode == "http":
                self._client = chromadb.HttpClient(
                    host=self.host,
                    port=self.port,
                    ssl=self.ssl,
                    settings=ChromaSettings(anonymized_telemetry=False),
                )
            else:
                self.persist_directory.mkdir(parents=True, exist_ok=True)
                self._client = chromadb.PersistentClient(
                    path=str(self.persist_directory),
                    settings=ChromaSettings(anonymized_telemetry=False),
                )
        return self._client

    def heartbeat(self) -> int:
        with self._lock:
            return self._connect().heartbeat()

    def collection(self, model_name: str):
        name = collection_name_for(self.collection_name, model_name)
        with self._lock:
            collection = self._collections.get(name)
            if collection is None:
                collection = self._connect().get_or_create_collection(
                    name=name,
                    metadata={"hnsw:space": "cosine", "embedding_model": model_name},
                    embedding_function=None,  # vectors are always supplied by us
                )
                self._collections[name] = collection
            return collection

    def upsert(
        self,
        model_name: str,
        ids: list[str],
        embeddings: list[list[float]],
        documents: list[str],
        metadatas: list[dict],
        batch_size: int = 500,
    ) -> None:
        collection = self.collection(model_name)
        with self._lock:
            for start in range(0, len(ids), batch_size):
                end = start + batch_size
                collection.upsert(
                    ids=ids[start:end],
                    embeddings=embeddings[start:end],
                    documents=documents[start:end],
                    metadatas=[
                        {key: value for key, value in metadata.items() if value is not None}
                        for metadata in metadatas[start:end]
                    ],
                )

    def delete_documents(self, model_name: str, document_ids: list[int]) -> None:
        if not document_ids:
            return
        collection = self.collection(model_name)
        with self._lock:
            collection.delete(where={"document_id": {"$in": list(document_ids)}})

    def chunk_counts(self, model_name: str, document_ids: list[int]) -> dict[int, int]:
        if not document_ids:
            return {}
        collection = self.collection(model_name)
        with self._lock:
            found = collection.get(where={"document_id": {"$in": list(document_ids)}}, include=["metadatas"])
        counts: dict[int, int] = {}
        for metadata in found.get("metadatas") or []:
            document_id = int(metadata["document_id"])
            counts[document_id] = counts.get(document_id, 0) + 1
        return counts

    def query(
        self,
        model_name: str,
        query_embedding: list[float],
        document_ids: list[int],
        n_results: int,
    ) -> list[tuple[int, float]]:
        """Nearest chunks among `document_ids`, as (chunk_id, cosine similarity)."""
        if not document_ids or n_results <= 0:
            return []
        def run(collection):
            with self._lock:
                return collection.query(
                    query_embeddings=[query_embedding],
                    n_results=n_results,
                    where={"document_id": {"$in": list(document_ids)}},
                    include=["distances", "metadatas"],
                )

        try:
            result = run(self.collection(model_name))
        except Exception as exc:
            # Chroma can briefly report a fresh index segment as missing ("Nothing found
            # on disk") while it is being written; reload the collection and retry once.
            if "Nothing found on disk" not in str(exc):
                raise
            time.sleep(0.2)
            with self._lock:
                self._collections.pop(collection_name_for(self.collection_name, model_name), None)
            result = run(self.collection(model_name))
        metadatas = (result.get("metadatas") or [[]])[0]
        distances = (result.get("distances") or [[]])[0]
        return [
            (int(metadata["chunk_id"]), 1.0 - float(distance))
            for metadata, distance in zip(metadatas, distances)
        ]


def get_chroma_client() -> ChromaClient:
    """The process-wide client (the one the index manager uses)."""
    from app.ai.vector_store.index_manager import get_index_manager

    return get_index_manager().client
