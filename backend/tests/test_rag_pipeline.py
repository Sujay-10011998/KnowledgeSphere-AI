"""The RAG pipeline: chunking, vector store, citations, follow-ups, end-to-end chat."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (registers all tables)
from app.ai.rag.citation_service import CitationService
from app.ai.rag.prompt_templates import CONDENSE_SYSTEM_PROMPT
from app.ai.vector_store.chroma_client import ChromaClient
from app.ai.vector_store.index_manager import IndexManager, get_index_manager
from app.core.database import Base, get_db
from app.document_processing.chunking.text_chunker import split_text
from app.main import app as fastapi_app
from app.models.document import Document
from app.models.document_chunk import DocumentChunk


# ----------------------------------------------------------------- chunking

def test_chunks_keep_page_numbers_and_line_breaks():
    text = (
        "[Page 1]\nDocker basics\n\ndocker ps -a\ndocker images\n"
        "[Page 2]\n" + "Compose starts services. " * 60
    )

    chunks = split_text(text, chunk_size=300, overlap=60)

    assert chunks[0].page_number == 1
    assert chunks[0].text == "Docker basics\n\ndocker ps -a\ndocker images"
    assert all(chunk.page_number == 2 for chunk in chunks[1:])
    assert len(chunks) > 2
    # Overlapping chunks start on a word boundary.
    assert all(chunk.text.split()[0] in {"Compose", "starts", "services."} for chunk in chunks[1:])
    assert [chunk.index for chunk in chunks] == list(range(len(chunks)))


# ---------------------------------------------------------------- citations

def _chunk(chunk_id, document_id, index, text, page=None):
    return SimpleNamespace(id=chunk_id, document_id=document_id, chunk_index=index, chunk_text=text, page_number=page)


def test_adjacent_chunks_merge_into_one_source_without_duplicated_overlap():
    service = CitationService()
    first = _chunk(1, 7, 0, "docker ps -a lists all containers and docker images lists images")
    second = _chunk(2, 7, 1, "containers and docker images lists images. docker rmi removes one")
    other = _chunk(3, 8, 4, "Annual leave is 24 days")

    sources = service.build_sources([second, other, first], {7: "Docker.pdf", 8: "Leave.docx"})

    assert [source.filename for source in sources] == ["Docker.pdf", "Leave.docx"]
    assert sources[0].text == (
        "docker ps -a lists all containers and docker images lists images. docker rmi removes one"
    )
    assert sources[0].chunk_indexes == [0, 1]


def test_citations_are_resolved_outside_code_only():
    service = CitationService()
    sources = service.build_sources(
        [_chunk(1, 1, 0, "a"), _chunk(2, 2, 0, "b")], {1: "One.pdf", 2: "Two.pdf"}
    )

    answer, sources = service.resolve(
        "Use the first item [1, 2]. Ignore this [9].\n```bash\necho ${items[1]}\n```", sources
    )

    assert answer == "Use the first item [1][2]. Ignore this .\n```bash\necho ${items[1]}\n```"
    assert [source.cited for source in sources] == [True, True]



def test_fullwidth_citations_from_gpt_oss_are_normalized():
    service = CitationService()
    sources = service.build_sources(
        [_chunk(1, 1, 0, "a"), _chunk(2, 2, 0, "b")], {1: "One.pdf", 2: "Two.pdf"}
    )

    answer, sources = service.resolve("Completed on March 9, 2026【1】. Issued by Udemy【1†L3-L5】【2, 9】.", sources)

    assert answer == "Completed on March 9, 2026[1]. Issued by Udemy[1][2]."
    assert [source.cited for source in sources] == [True, True]


def test_ocr_keeps_wide_vertical_gaps_as_blank_lines():
    """A certificate's recipient name sits far below the instructors line; it must not read as one more instructor."""
    from app.document_processing.ocr.ocr_service import _reading_order

    boxes = [  # (top, left, height, right, text)
        (1673, 100, 74, 2000, "Instructors Ada Byron, Grace Hopper"),
        (2684, 100, 198, 1500, "Alan Turing"),
        (2915, 100, 79, 800, "Date March 9, 2026"),
        (3016, 100, 85, 800, "Length 2.5 total hours"),
    ]

    assert _reading_order(boxes) == (
        "Instructors Ada Byron, Grace Hopper\n\nAlan Turing\nDate March 9, 2026\nLength 2.5 total hours"
    )


# ------------------------------------------------------------- vector store

def test_vector_store_only_searches_authorized_documents(tmp_path):
    manager = IndexManager(ChromaClient(str(tmp_path / "chroma")))
    model = "unit-test-model"
    for document_id, vector in ((1, [1.0, 0.0]), (2, [0.9, 0.1])):
        manager.index_chunks(
            model,
            SimpleNamespace(id=document_id, organization_id=None, workspace_id=None, owner_id=1, filename=f"{document_id}.txt"),
            [_chunk(document_id * 10, document_id, 0, f"text {document_id}")],
            [vector],
        )

    assert manager.client.query(model, [1.0, 0.0], [2], 10)[0][0] == 20
    assert {chunk_id for chunk_id, _ in manager.client.query(model, [1.0, 0.0], [1, 2], 10)} == {10, 20}

    manager.client.delete_documents(model, [1])
    assert manager.client.chunk_counts(model, [1, 2]) == {2: 1}


# --------------------------------------------------------------- end to end

class TopicEmbeddingService:
    model_name = "rag-topic-model"

    def embed(self, texts):
        return [[
            1.0 if ("docker" in text.lower() or "container" in text.lower()) else 0.0,
            1.0 if "leave" in text.lower() else 0.0,
            0.2,
        ] for text in texts]


engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(bind=engine)
PipelineSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)


@pytest.fixture
def client():
    def override_db():
        db = PipelineSession()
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


def _setup(client, email):
    client.post("/api/v1/auth/register", json={"email": email, "full_name": "RAG Tester", "password": "Secure123"})
    login = client.post("/api/v1/auth/login", json={"email": email, "password": "Secure123"})
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    user_id = client.get("/api/v1/auth/me", headers=headers).json()["id"]
    db = PipelineSession()
    try:
        ids = {}
        for filename, pages in (
            ("Docker Commands.pdf", ["docker ps -a lists all containers.", "docker stop <id> stops a running container."]),
            ("Leave Policy.docx", ["Employees get 24 days of annual leave."]),
        ):
            document = Document(owner_id=user_id, filename=filename, storage_path=filename,
                                extracted_text="\n".join(pages), status="completed")
            db.add(document)
            db.flush()
            for index, text in enumerate(pages):
                db.add(DocumentChunk(document_id=document.id, chunk_index=index, chunk_text=text,
                                     page_number=index + 1, stable_chunk_id=f"{email}-{document.id}-{index}"))
            ids[filename] = document.id
        db.commit()
    finally:
        db.close()
    return headers, ids


class ScriptedLLM:
    def __init__(self, answer, rewrite=None):
        self.answer = answer
        self.rewrite = rewrite
        self.calls = []

    def generate(self, system_prompt, user_prompt):
        self.calls.append((system_prompt, user_prompt))
        if system_prompt == CONDENSE_SYSTEM_PROMPT:
            return self.rewrite or ""
        return self.answer


def test_chat_answers_with_numbered_sources_from_the_vector_store(client):
    headers, ids = _setup(client, "rag.e2e@knowledgesphere.com")
    llm = ScriptedLLM("Run `docker ps -a` to list containers [1].")

    with (
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=llm),
    ):
        response = client.post("/api/v1/chat/", json={"question": "how do I list docker containers?"}, headers=headers)

    body = response.json()
    assert response.status_code == 200
    assert body["retrieval"]["vector_store"] == "chroma"
    assert body["answer"].endswith("[1].")
    assert body["sources"][0]["filename"] == "Docker Commands.pdf"
    assert body["sources"][0]["page_number"] is not None
    assert body["sources"][0]["cited"] is True
    assert [item["document_id"] for item in body["citations"]] == [ids["Docker Commands.pdf"]]
    assert "Leave Policy" not in llm.calls[-1][1]
    assert get_index_manager().client.chunk_counts("rag-topic-model", [ids["Docker Commands.pdf"]]) == {
        ids["Docker Commands.pdf"]: 2
    }

    history = client.get(f"/api/v1/chat/sessions/{body['session_id']}/messages", headers=headers).json()
    assert history[-1]["citations"]["sources"][0]["cited"] is True


def test_follow_up_question_is_condensed_before_retrieval(client):
    headers, ids = _setup(client, "rag.followup@knowledgesphere.com")
    first = ScriptedLLM("Docker lists containers with `docker ps -a` [1].")
    with (
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=first),
    ):
        session_id = client.post("/api/v1/chat/", json={"question": "how do I list docker containers?"}, headers=headers).json()["session_id"]

    follow_up = ScriptedLLM("Stop it with `docker stop <id>` [1].", rewrite="how do I stop a docker container")
    with (
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=follow_up),
    ):
        response = client.post(
            "/api/v1/chat/", json={"question": "and how do I stop one?", "session_id": session_id}, headers=headers
        )

    body = response.json()
    assert body["retrieval"]["rewritten"] is True
    assert body["retrieval"]["query"] == "how do I stop a docker container"
    assert body["sources"][0]["filename"] == "Docker Commands.pdf"
    assert follow_up.calls[0][0] == CONDENSE_SYSTEM_PROMPT


def test_deleting_a_document_removes_its_vectors(client):
    headers, ids = _setup(client, "rag.delete@knowledgesphere.com")
    with (
        patch("app.api.v1.endpoints.search.EmbeddingService", TopicEmbeddingService),
    ):
        searched = client.post("/api/v1/search/", json={"query": "docker containers"}, headers=headers)
    assert searched.json()["stats"]["vector_store"] == "chroma"
    document_id = ids["Docker Commands.pdf"]
    assert get_index_manager().client.chunk_counts("rag-topic-model", [document_id])

    with patch("app.ai.vector_store.index_manager._current_model_name", return_value="rag-topic-model"):
        assert client.delete(f"/api/v1/documents/{document_id}", headers=headers).status_code == 204

    assert get_index_manager().client.chunk_counts("rag-topic-model", [document_id]) == {}


# ------------------------------------------------------- AI search overview

def _rate_limit_error(seconds="7"):
    import httpx

    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx.Response(429, request=request, headers={"retry-after": seconds})
    return httpx.HTTPStatusError("429 Too Many Requests", request=request, response=response)


class RateLimitedLLM:
    def __init__(self):
        self.calls = 0

    def generate(self, system_prompt, user_prompt):
        self.calls += 1
        raise _rate_limit_error()


@pytest.fixture
def fresh_overview_cache():
    from app.api.v1.endpoints import search

    search._overview_cache.clear()
    yield
    search._overview_cache.clear()


def test_search_overview_is_cited_cached_and_fails_fast(client, fresh_overview_cache):
    headers, ids = _setup(client, "rag.overview@knowledgesphere.com")
    llm = ScriptedLLM("List all containers with `docker ps -a` [1].")
    with (
        patch("app.api.v1.endpoints.search.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.search.get_llm_provider", return_value=llm) as factory,
    ):
        first = client.post("/api/v1/search/overview", json={"query": "docker containers"}, headers=headers).json()
        again = client.post("/api/v1/search/overview", json={"query": "Docker   containers"}, headers=headers).json()

    assert first["available"] is True and first["cached"] is False
    assert first["overview"].endswith("[1].")
    assert first["sources"][0]["filename"] == "Docker Commands.pdf" and first["sources"][0]["cited"] is True
    assert "search box" in llm.calls[0][1]  # overview instructions reach the prompt
    assert factory.call_args.kwargs == {"max_retries": 0}  # no retry waits for an optional extra
    assert again["cached"] is True and len(llm.calls) == 1  # same query (normalized): no second LLM call


def test_search_overview_reports_rate_limit_and_search_still_works(client, fresh_overview_cache):
    headers, _ = _setup(client, "rag.overview429@knowledgesphere.com")
    llm = RateLimitedLLM()
    with (
        patch("app.api.v1.endpoints.search.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.search.get_llm_provider", return_value=llm),
    ):
        overview = client.post("/api/v1/search/overview", json={"query": "docker containers"}, headers=headers)
        retried = client.post("/api/v1/search/overview", json={"query": "docker containers"}, headers=headers).json()
        results = client.post("/api/v1/search/", json={"query": "docker containers"}, headers=headers).json()

    body = overview.json()
    assert overview.status_code == 200
    assert body["available"] is False and body["rate_limited"] is True
    assert "7 seconds" in body["reason"]
    assert retried["cached"] is False and llm.calls == 2  # failures are not cached
    assert results["results"][0]["filename"] == "Docker Commands.pdf"  # search never needs the LLM


def test_search_overview_skips_the_llm_without_relevant_text(client, fresh_overview_cache):
    headers, _ = _setup(client, "rag.overviewnone@knowledgesphere.com")
    llm = ScriptedLLM("should not be called")
    with (
        patch("app.api.v1.endpoints.search.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.search.get_llm_provider", return_value=llm),
    ):
        body = client.post("/api/v1/search/overview", json={"query": "quarterly revenue forecast"}, headers=headers).json()
    assert body["available"] is False and llm.calls == []


def test_chat_explains_a_rate_limit_instead_of_a_configuration_error(client):
    headers, _ = _setup(client, "rag.chat429@knowledgesphere.com")
    with (
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=RateLimitedLLM()),
    ):
        body = client.post("/api/v1/chat/", json={"question": "how do I list docker containers?"}, headers=headers).json()
    assert body["answer"].startswith("## AI usage limit reached")
    assert "configuration" not in body["answer"]
    assert any("usage limit was reached" in item and "7 seconds" in item for item in body["evidence_limitations"])
    assert body["sources"][0]["filename"] == "Docker Commands.pdf"


def test_llm_provider_can_fail_fast_without_retries(monkeypatch):
    import httpx

    from app.ai import llm_provider
    from app.core.config import settings

    monkeypatch.setattr(settings, "openai_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_max_retries", 2)
    monkeypatch.setattr(llm_provider.time, "sleep", lambda _seconds: pytest.fail("must not wait"))
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    attempts = []

    def post(*args, **kwargs):
        attempts.append(1)
        return httpx.Response(429, request=request, headers={"retry-after": "3"})

    monkeypatch.setattr(llm_provider.httpx, "post", post)
    with pytest.raises(httpx.HTTPStatusError) as error:
        llm_provider.get_llm_provider(max_retries=0).generate("system", "user")
    assert len(attempts) == 1
    assert llm_provider.is_rate_limited(error.value)
    assert "about 3 seconds" in llm_provider.provider_error_detail(error.value)


def test_search_with_only_filters_lists_the_matching_documents(client):
    headers, ids = _setup(client, "rag.browse@knowledgesphere.com")
    with patch("app.api.v1.endpoints.search.EmbeddingService", TopicEmbeddingService):
        browsed = client.post("/api/v1/search/", json={"query": "", "file_types": ["pdf"]}, headers=headers)
        nothing = client.post("/api/v1/search/", json={"query": "  "}, headers=headers)
    body = browsed.json()
    assert browsed.status_code == 200 and body["retrieval"] == "browse"
    assert [item["document_id"] for item in body["results"]] == [ids["Docker Commands.pdf"]]
    assert body["results"][0]["chunk_index"] == 0 and body["results"][0]["relevance"] is None
    assert nothing.status_code == 422  # no text and no filter: nothing to do


@pytest.mark.parametrize("question, intent", [
    ("Find information across my knowledge base", "summary"),
    ("Explain a complex document", "summary"),
    ("Compare authorized documents", "comparison"),
])
def test_requests_without_a_topic_cover_the_documents_instead_of_refusing(client, question, intent):
    headers, ids = _setup(client, f"rag.generic.{intent}.{len(question)}@knowledgesphere.com")
    llm = ScriptedLLM("Your knowledge base has Docker commands [1] and a leave policy [2].")
    with (
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=llm),
    ):
        body = client.post("/api/v1/chat/", json={"question": question}, headers=headers).json()
    assert body["confidence"] != "none", body["answer"]
    assert body["retrieval"]["intent"] == intent
    assert {item["filename"] for item in body["sources"]} == {"Docker Commands.pdf", "Leave Policy.docx"}
    assert "Leave Policy" in llm.calls[-1][1] and "Docker Commands" in llm.calls[-1][1]


def test_a_topic_still_searches_normally(client):
    headers, _ = _setup(client, "rag.generic.topic@knowledgesphere.com")
    llm = ScriptedLLM("Stop it with `docker stop <id>` [1].")
    with (
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=llm),
    ):
        body = client.post("/api/v1/chat/", json={"question": "find information about docker containers"}, headers=headers).json()
    assert body["retrieval"]["intent"] == "question"
    assert {item["filename"] for item in body["sources"]} == {"Docker Commands.pdf"}


def _knowledge_base_with(headers, client, document_id, name="Test"):
    from app.models.knowledge_base import KnowledgeBase, knowledge_base_documents

    user_id = client.get("/api/v1/auth/me", headers=headers).json()["id"]
    db = PipelineSession()
    try:
        base = KnowledgeBase(created_by=user_id, name=name, slug=f"{name.lower()}-{user_id}", description="")
        db.add(base)
        db.flush()
        db.execute(knowledge_base_documents.insert().values(knowledge_base_id=base.id, document_id=document_id))
        db.commit()
        return base.id
    finally:
        db.close()


def test_a_selected_small_knowledge_base_is_read_in_full(client):
    headers, ids = _setup(client, "rag.kbfull@knowledgesphere.com")
    base_id = _knowledge_base_with(headers, client, ids["Leave Policy.docx"])
    llm = ScriptedLLM("It is a leave policy: employees get 24 days of annual leave [1].")
    with (
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=llm),
    ):
        body = client.post("/api/v1/chat/", json={"question": "what is in this selected file", "knowledge_base_id": base_id},
                           headers=headers).json()
    assert body["confidence"] != "none", body["answer"]
    assert body["retrieval"]["mode"] == "scope_full" and body["retrieval"]["knowledge_base"] == "Test"
    assert [item["filename"] for item in body["sources"]] == ["Leave Policy.docx"]
    prompt = llm.calls[-1][1]
    assert 'selected the knowledge base "Test"' in prompt and "Docker" not in prompt


def test_odd_wording_with_no_match_reads_a_small_library_instead_of_refusing(client):
    headers, _ = _setup(client, "rag.smallfallback@knowledgesphere.com")
    llm = ScriptedLLM("The documents cover Docker commands [1] and annual leave [2].")
    with (
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=llm),
    ):
        body = client.post("/api/v1/chat/", json={"question": "anything noteworthy for a newcomer?"}, headers=headers).json()
    assert body["retrieval"]["mode"] == "scope_full"
    assert body["confidence"] != "none" and len(llm.calls) == 1
