"""Search and chat must only surface (and send the LLM) relevant documents."""
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (registers all tables)
from app.ai.retrieval.relevance import content_terms, rank_relevant_chunks
from app.core.database import Base, get_db
from app.main import app as fastapi_app
from app.models.document import Document
from app.models.document_chunk import DocumentChunk

DOCKER_TEXT = (
    "Docker commands cheat sheet. docker ps -a lists all containers. "
    "docker run -d -p 8080:80 nginx starts a container. docker build -t app . builds an image."
)
LOREM_TEXT = (
    "Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do eiusmod tempor incididunt "
    "ut labore et dolore magna aliqua. Where the quick brown fox jumps over the lazy dog."
)


class TopicEmbeddingService:
    """Deterministic embeddings: one axis per topic, so docker text and docker
    questions point the same way and lorem ipsum points elsewhere."""

    model_name = "topic-test-model"

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            lowered = text.lower()
            vectors.append([
                1.0 if ("docker" in lowered or "container" in lowered) else 0.0,
                1.0 if "lorem" in lowered else 0.0,
                0.2,
            ])
        return vectors


# ---------------------------------------------------------------- unit tests

def _chunk(chunk_id, document_id, text, vector=None, model="bge-large-en-v1.5"):
    return SimpleNamespace(
        id=chunk_id,
        document_id=document_id,
        chunk_index=0,
        chunk_text=text,
        page_number=None,
        embedding_json=json.dumps(vector) if vector is not None else None,
        embedding_model=model if vector is not None else None,
    )


def test_content_terms_drop_stopwords_and_fold_plurals():
    assert content_terms("where the docker commands ?") == ["docker", "command"]
    assert content_terms("how do I list running containers") == ["run", "container"]


def test_keyword_mode_ignores_documents_that_only_share_stopwords():
    chunks = [_chunk(1, 1, DOCKER_TEXT), _chunk(2, 2, LOREM_TEXT)]

    ranked = rank_relevant_chunks(
        "where the docker commands ?", chunks, query_vector=None, model_name=None
    )

    assert [item.chunk.document_id for item in ranked] == [1]


def test_weak_semantic_neighbours_are_dropped():
    # Cosine values mirror bge-large-en-v1.5 measurements: the docker passage
    # scores ~0.67 for a docker question, lorem ipsum still ~0.45.
    query = [1.0, 0.0]
    docker = _chunk(1, 1, DOCKER_TEXT, [0.67, (1 - 0.67 ** 2) ** 0.5])
    lorem = _chunk(2, 2, LOREM_TEXT, [0.45, (1 - 0.45 ** 2) ** 0.5])

    ranked = rank_relevant_chunks(
        "where the docker commands ?", [docker, lorem],
        query_vector=query, model_name="BAAI/bge-large-en-v1.5",
    )

    assert [item.chunk.document_id for item in ranked] == [1]


def test_exact_identifier_match_survives_low_semantic_score():
    query = [1.0, 0.0]
    error_doc = _chunk(1, 1, "Error ERR4512 means the license expired.", [0.3, (1 - 0.09) ** 0.5])
    other = _chunk(2, 2, LOREM_TEXT, [0.35, (1 - 0.35 ** 2) ** 0.5])

    ranked = rank_relevant_chunks(
        "ERR4512", [error_doc, other], query_vector=query, model_name="BAAI/bge-large-en-v1.5"
    )

    assert [item.chunk.document_id for item in ranked] == [1]


def test_filename_counts_as_keyword_evidence():
    chunks = [_chunk(1, 1, "ps -a, run -d, build -t"), _chunk(2, 2, LOREM_TEXT)]

    ranked = rank_relevant_chunks(
        "docker commands", chunks, query_vector=None, model_name=None,
        filenames={1: "Docker Commands.pdf", 2: "sample-local-pdf.pdf"},
    )

    assert [item.chunk.document_id for item in ranked] == [1]


def test_nothing_relevant_returns_nothing():
    chunks = [_chunk(1, 1, DOCKER_TEXT), _chunk(2, 2, LOREM_TEXT)]

    assert rank_relevant_chunks(
        "quarterly revenue forecast", chunks, query_vector=None, model_name=None
    ) == []


# ---------------------------------------------------------- endpoint tests

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(bind=engine)
RelevanceSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)


@pytest.fixture
def client():
    def override_db():
        db = RelevanceSession()
        try:
            yield db
        finally:
            db.close()

    previous = fastapi_app.dependency_overrides.get(get_db)
    fastapi_app.dependency_overrides[get_db] = override_db
    yield TestClient(fastapi_app)
    if previous is None:
        fastapi_app.dependency_overrides.pop(get_db, None)
    else:
        fastapi_app.dependency_overrides[get_db] = previous


def _user_with_two_documents(client: TestClient, email: str):
    client.post("/api/v1/auth/register", json={"email": email, "full_name": "Relevance Tester", "password": "Secure123"})
    login = client.post("/api/v1/auth/login", json={"email": email, "password": "Secure123"})
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    user_id = client.get("/api/v1/auth/me", headers=headers).json()["id"]
    db = RelevanceSession()
    try:
        ids = {}
        for filename, text in (("Docker Commands.pdf", DOCKER_TEXT), ("sample-local-pdf.pdf", LOREM_TEXT)):
            document = Document(owner_id=user_id, filename=filename, storage_path=filename,
                                extracted_text=text, status="completed")
            db.add(document)
            db.flush()
            db.add(DocumentChunk(document_id=document.id, chunk_index=0, chunk_text=text,
                                 stable_chunk_id=f"{email}-{document.id}"))
            ids[filename] = document.id
        db.commit()
    finally:
        db.close()
    return headers, ids


def test_search_returns_only_the_relevant_document(client):
    headers, ids = _user_with_two_documents(client, "relevance.search@knowledgesphere.com")

    with patch("app.api.v1.endpoints.search.EmbeddingService", TopicEmbeddingService):
        response = client.post("/api/v1/search/", json={"query": "where the docker commands ?"}, headers=headers)

    assert response.status_code == 200
    assert {item["document_id"] for item in response.json()["results"]} == {ids["Docker Commands.pdf"]}


def test_search_with_no_relevant_document_returns_no_results(client):
    headers, _ = _user_with_two_documents(client, "relevance.none@knowledgesphere.com")

    with patch("app.api.v1.endpoints.search.EmbeddingService", TopicEmbeddingService):
        response = client.post("/api/v1/search/", json={"query": "annual leave policy"}, headers=headers)

    assert response.status_code == 200
    assert response.json()["results"] == []


def test_chat_sends_and_cites_only_the_relevant_document(client):
    headers, ids = _user_with_two_documents(client, "relevance.chat@knowledgesphere.com")
    prompts = []

    class RecordingLLM:
        def generate(self, system_prompt: str, user_prompt: str) -> str:
            prompts.append(user_prompt)
            return f"Use `docker ps -a` to list containers [document_id={ids['Docker Commands.pdf']}]."

    with (
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=RecordingLLM()),
    ):
        response = client.post("/api/v1/chat/", json={"question": "where the docker commands ?"}, headers=headers)

    assert response.status_code == 200
    assert [item["document_id"] for item in response.json()["citations"]] == [ids["Docker Commands.pdf"]]
    assert "Lorem ipsum" not in prompts[0]


def test_chat_without_relevant_evidence_does_not_call_the_llm(client, monkeypatch):
    from app.core.config import settings

    headers, _ = _user_with_two_documents(client, "relevance.chat.none@knowledgesphere.com")
    # A library too large to read whole (a small one is read in full instead of refused unseen).
    monkeypatch.setattr(settings, "attached_full_context_chars", 10)

    with (
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider") as provider,
    ):
        response = client.post("/api/v1/chat/", json={"question": "What is the annual leave policy?"}, headers=headers)

    assert response.status_code == 200
    assert response.json()["citations"] == []
    assert "Insufficient evidence" in response.json()["answer"]
    provider.assert_not_called()


def test_targeted_summary_only_summarizes_the_named_document(client):
    headers, ids = _user_with_two_documents(client, "relevance.summary@knowledgesphere.com")
    prompts = []

    class RecordingLLM:
        def generate(self, system_prompt: str, user_prompt: str) -> str:
            prompts.append(user_prompt)
            return "## Docker commands\n- docker ps -a lists containers."

    with (
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=RecordingLLM()),
    ):
        response = client.post("/api/v1/chat/", json={"question": "Summarize the docker commands"}, headers=headers)

    assert response.status_code == 200
    assert [item["document_id"] for item in response.json()["citations"]] == [ids["Docker Commands.pdf"]]
    assert "Lorem ipsum" not in prompts[0]


def test_search_filters_and_facets(client):
    headers, ids = _user_with_two_documents(client, "relevance.filters@knowledgesphere.com")

    facets = client.get("/api/v1/search/facets", headers=headers).json()
    assert facets["documents"] == 2 and facets["file_types"] == [{"value": "pdf", "count": 2}]

    with patch("app.api.v1.endpoints.search.EmbeddingService", TopicEmbeddingService):
        kept = client.post("/api/v1/search/", headers=headers, json={
            "query": "docker commands", "document_ids": [ids["Docker Commands.pdf"]], "file_types": [".PDF"],
        }).json()
        excluded = client.post("/api/v1/search/", headers=headers, json={
            "query": "docker commands", "file_types": ["docx"],
        }).json()

    assert kept["filters_applied"] is True
    assert {item["document_id"] for item in kept["results"]} == {ids["Docker Commands.pdf"]}
    assert excluded["results"] == [] and excluded["stats"]["documents_searched"] == 0
