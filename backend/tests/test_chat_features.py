"""Streaming answers, regenerate, feedback, conversation management, usage, summaries and comparison."""
import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (registers all tables)
from app.ai.rag.prompt_templates import CONDENSE_SYSTEM_PROMPT
from app.core.database import Base, get_db
from app.main import app as fastapi_app
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.llm_usage import LLMUsage
from app.services.usage_service import estimate_cost

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(bind=engine)
ChatSession_ = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class TopicEmbeddingService:
    model_name = "chat-feature-model"

    def embed(self, texts):
        return [[
            1.0 if ("docker" in text.lower() or "container" in text.lower()) else 0.0,
            1.0 if "leave" in text.lower() else 0.0,
            0.2,
        ] for text in texts]


class StreamingLLM:
    """Streams its answer in pieces and reports usage like a real provider."""

    def __init__(self, answer="Stop it with `docker stop <id>` [1].", fail=False):
        self.answer = answer
        self.fail = fail
        self.last_usage = None
        self.prompts = []

    def generate(self, system_prompt, user_prompt):
        self.prompts.append(user_prompt)
        if system_prompt == CONDENSE_SYSTEM_PROMPT:
            return ""
        if self.fail:
            raise RuntimeError("provider down")
        self.last_usage = {"provider": "openai_compatible", "model": "openai/gpt-oss-120b", "input_tokens": 1000, "output_tokens": 200, "latency_ms": 5}
        return self.answer

    def stream(self, system_prompt, user_prompt):
        self.prompts.append(user_prompt)
        if self.fail:
            raise RuntimeError("provider down")
        for word in self.answer.split(" "):
            yield word + " "
        self.last_usage = {"provider": "openai_compatible", "model": "openai/gpt-oss-120b", "input_tokens": 1000, "output_tokens": 200, "latency_ms": 5}


@pytest.fixture
def client():
    def override_db():
        db = ChatSession_()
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
    client.post("/api/v1/auth/register", json={"email": email, "full_name": "Chat Tester", "password": "Secure123"})
    token = client.post("/api/v1/auth/login", json={"email": email, "password": "Secure123"}).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    user_id = client.get("/api/v1/auth/me", headers=headers).json()["id"]
    db = ChatSession_()
    ids = {}
    try:
        for filename, pages in (
            ("Docker Commands.pdf", ["docker ps -a lists all containers.", "docker stop <id> stops a running container."]),
            ("Leave Policy.docx", ["Employees get 24 days of annual leave.", "Unused leave expires in March."]),
        ):
            document = Document(owner_id=user_id, filename=filename, storage_path=filename, extracted_text="\n".join(pages), status="completed")
            db.add(document)
            db.flush()
            for index, text in enumerate(pages):
                db.add(DocumentChunk(document_id=document.id, chunk_index=index, chunk_text=text, page_number=index + 1,
                                     stable_chunk_id=f"{email}-{document.id}-{index}"))
            ids[filename] = document.id
        db.commit()
    finally:
        db.close()
    return headers, ids


def _events(response):
    events = []
    for block in response.text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        events.append((lines["event"], json.loads(lines["data"])))
    return events


def _patched(llm):
    return (
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=llm),
    )


def test_streamed_answer_sends_sources_tokens_then_the_saved_answer(client):
    headers, ids = _setup(client, "stream@knowledgesphere.com")
    llm = StreamingLLM()
    embed, provider = _patched(llm)
    with embed, provider:
        response = client.post("/api/v1/chat/stream", json={"question": "how do I stop a docker container?"}, headers=headers)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _events(response)
    names = [name for name, _ in events]
    assert names[0] == "meta" and names[-1] == "done"
    assert names.count("token") >= 3
    assert events[0][1]["sources"][0]["filename"] == "Docker Commands.pdf"
    streamed = "".join(data["text"] for name, data in events if name == "token")
    done = events[-1][1]
    assert streamed.strip() == done["answer"]
    assert done["sources"][0]["cited"] is True
    assert done["usage"]["input_tokens"] == 1000

    saved = client.get(f"/api/v1/chat/sessions/{done['session_id']}/messages", headers=headers).json()
    assert [item["role"] for item in saved] == ["user", "assistant"]
    assert saved[-1]["content"] == done["answer"] and saved[-1]["model"] == "openai/gpt-oss-120b"


def test_stream_reports_provider_failure_as_a_saved_fallback_answer(client):
    headers, _ = _setup(client, "stream.fail@knowledgesphere.com")
    embed, provider = _patched(StreamingLLM(fail=True))
    with embed, provider:
        events = _events(client.post("/api/v1/chat/stream", json={"question": "how do I stop a docker container?"}, headers=headers))

    assert events[-1][0] == "done"
    assert "temporarily unavailable" in events[-1][1]["answer"]
    assert events[-1][1]["sources"]


def test_regenerate_replaces_the_answer(client):
    headers, _ = _setup(client, "regenerate@knowledgesphere.com")
    embed, provider = _patched(StreamingLLM("First answer about `docker stop` [1]."))
    with embed, provider:
        first = client.post("/api/v1/chat/", json={"question": "how do I stop a docker container?"}, headers=headers).json()
    embed, provider = _patched(StreamingLLM("Second answer: run `docker stop <id>` [1]."))
    with embed, provider:
        second = client.post("/api/v1/chat/", json={
            "question": "ignored when regenerating",
            "session_id": first["session_id"],
            "regenerate_message_id": first["assistant_message_id"],
        }, headers=headers).json()

    assert second["user_message_id"] == first["user_message_id"]
    messages = client.get(f"/api/v1/chat/sessions/{first['session_id']}/messages", headers=headers).json()
    assert [item["role"] for item in messages] == ["user", "assistant"]
    assert messages[1]["content"].startswith("Second answer")


def test_feedback_rename_search_and_export(client):
    headers, _ = _setup(client, "manage@knowledgesphere.com")
    embed, provider = _patched(StreamingLLM())
    with embed, provider:
        answer = client.post("/api/v1/chat/", json={"question": "how do I stop a docker container?"}, headers=headers).json()
    session_id, message_id = answer["session_id"], answer["assistant_message_id"]

    rated = client.put(f"/api/v1/chat/sessions/{session_id}/messages/{message_id}/feedback",
                       json={"rating": "down", "comment": "Missing the force flag"}, headers=headers)
    assert rated.json() == {"id": message_id, "feedback": "down", "feedback_comment": "Missing the force flag"}
    cleared = client.put(f"/api/v1/chat/sessions/{session_id}/messages/{message_id}/feedback", json={"rating": None}, headers=headers)
    assert cleared.json()["feedback"] is None
    question_id = answer["user_message_id"]
    assert client.put(f"/api/v1/chat/sessions/{session_id}/messages/{question_id}/feedback", json={"rating": "up"}, headers=headers).status_code == 404

    assert client.patch(f"/api/v1/chat/sessions/{session_id}", json={"title": "  Docker   help "}, headers=headers).json()["title"] == "Docker help"
    assert [item["id"] for item in client.get("/api/v1/chat/sessions?q=docker", headers=headers).json()] == [session_id]
    assert [item["id"] for item in client.get("/api/v1/chat/sessions?q=force%20flag", headers=headers).json()] == []
    # Matches the answer text, not only the title.
    assert [item["id"] for item in client.get("/api/v1/chat/sessions?q=%3Cid%3E", headers=headers).json()] == [session_id]

    markdown = client.get(f"/api/v1/chat/sessions/{session_id}/export", headers=headers)
    assert markdown.status_code == 200
    assert "attachment" in markdown.headers["content-disposition"]
    assert "# Docker help" in markdown.text and "Docker Commands.pdf, page 2" in markdown.text
    exported = client.get(f"/api/v1/chat/sessions/{session_id}/export?format=json", headers=headers).json()
    assert len(exported["messages"]) == 2


def test_usage_is_recorded_with_estimated_cost(client):
    headers, _ = _setup(client, "usage@knowledgesphere.com")
    embed, provider = _patched(StreamingLLM())
    with embed, provider:
        client.post("/api/v1/chat/", json={"question": "how do I stop a docker container?"}, headers=headers)

    db = ChatSession_()
    try:
        rows = db.query(LLMUsage).all()
    finally:
        db.close()
    answer_rows = [row for row in rows if row.operation == "question"]
    assert answer_rows and answer_rows[-1].input_tokens == 1000
    assert answer_rows[-1].cost_usd == pytest.approx(estimate_cost("openai/gpt-oss-120b", 1000, 200))
    assert estimate_cost("gpt-4o-mini-2024-07-18", 1_000_000, 0) == pytest.approx(0.15)
    assert estimate_cost("claude-opus-5-5", 1_000_000, 1_000_000) == pytest.approx(24.0)
    assert estimate_cost("llama3.1", 1_000_000, 1_000_000) == 0.0


def test_summary_covers_only_the_requested_document(client):
    headers, ids = _setup(client, "summary@knowledgesphere.com")
    llm = StreamingLLM("## Summary\nEmployees get 24 days of leave [1].")
    with (
        patch("app.api.v1.endpoints.summaries.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.summaries.get_llm_provider", return_value=llm),
    ):
        response = client.post(f"/api/v1/summaries/documents/{ids['Leave Policy.docx']}", json={"style": "executive"}, headers=headers)

    body = response.json()
    assert response.status_code == 200
    assert body["filename"] == "Leave Policy.docx"
    assert {source["filename"] for source in body["sources"]} == {"Leave Policy.docx"}
    assert "executive summary" in llm.prompts[-1].lower()
    assert "docker" not in llm.prompts[-1].lower()


def test_comparison_uses_both_documents_and_is_authorized(client):
    headers, ids = _setup(client, "compare@knowledgesphere.com")
    stranger, stranger_ids = _setup(client, "compare.stranger@knowledgesphere.com")
    llm = StreamingLLM("| Topic | A | B |\n|---|---|---|\n| Subject | Docker [1] | Leave [2] |")
    with (
        patch("app.api.v1.endpoints.summaries.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.summaries.get_llm_provider", return_value=llm),
        patch("app.api.v1.endpoints.comparisons.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.comparisons.get_llm_provider", return_value=llm),
    ):
        response = client.post("/api/v1/comparison/", json={
            "left_document_id": ids["Docker Commands.pdf"], "right_document_id": ids["Leave Policy.docx"],
        }, headers=headers)
        foreign = client.post("/api/v1/comparison/", json={
            "left_document_id": ids["Docker Commands.pdf"], "right_document_id": stranger_ids["Leave Policy.docx"],
        }, headers=headers)
        foreign_summary = client.post(f"/api/v1/summaries/documents/{stranger_ids['Leave Policy.docx']}", headers=headers)

    body = response.json()
    assert response.status_code == 200
    assert {source["filename"] for source in body["sources"]} == {"Docker Commands.pdf", "Leave Policy.docx"}
    assert 0.0 <= body["similarity_score"] <= 1.0
    assert foreign.status_code == 404
    assert foreign_summary.status_code == 404


@pytest.mark.parametrize("question", ["what are the docs uploaded?", "List my documents", "how many files do I have?"])
def test_questions_about_the_library_list_the_documents_without_search_or_ai(client, question):
    headers, ids = _setup(client, f"inventory.{abs(hash(question))}@knowledgesphere.com")
    _setup(client, f"inventory.other.{abs(hash(question))}@knowledgesphere.com")  # someone else's documents
    llm = StreamingLLM()
    embed, provider = _patched(llm)
    with embed, provider:
        response = client.post("/api/v1/chat/", json={"question": question}, headers=headers)
    body = response.json()
    assert response.status_code == 200, body
    assert "You can search **2** documents" in body["answer"]
    assert f"[Docker Commands.pdf](/documents/{ids['Docker Commands.pdf']})" in body["answer"]
    assert f"[Leave Policy.docx](/documents/{ids['Leave Policy.docx']})" in body["answer"]
    assert body["confidence"] == "high" and body["retrieval"]["mode"] == "document_list"
    assert {citation["document_id"] for citation in body["citations"]} == set(ids.values())
    assert llm.prompts == []  # answered from the records: no AI call


def test_a_question_naming_a_topic_is_still_searched(client):
    headers, _ = _setup(client, "inventory.topic@knowledgesphere.com")
    llm = StreamingLLM("Use `docker stop <id>` [1].")
    embed, provider = _patched(llm)
    with embed, provider:
        body = client.post("/api/v1/chat/", json={"question": "which documents mention docker containers?"}, headers=headers).json()
    assert body["retrieval"]["mode"] != "document_list"
    assert "Docker Commands.pdf" in {source["filename"] for source in body["sources"]}


def test_document_list_streams_and_handles_an_empty_library(client):
    headers, _ = _setup(client, "inventory.stream@knowledgesphere.com")
    embed, provider = _patched(StreamingLLM())
    with embed, provider:
        events = _events(client.post("/api/v1/chat/stream", json={"question": "what documents are available?"}, headers=headers))
    assert events[-1][0] == "done" and "**2** documents" in events[-1][1]["answer"]

    client.post("/api/v1/auth/register", json={"email": "inventory.empty@knowledgesphere.com", "full_name": "Empty", "password": "Secure123"})
    token = client.post("/api/v1/auth/login", json={"email": "inventory.empty@knowledgesphere.com", "password": "Secure123"}).json()["access_token"]
    with embed, provider:
        empty = client.post("/api/v1/chat/", json={"question": "what are the docs uploaded?"}, headers={"Authorization": f"Bearer {token}"}).json()
    assert "don't have any documents yet" in empty["answer"]


# ------------------------------------------------------------ attached documents
def test_attached_documents_are_read_in_full_and_saved_with_the_question(client):
    headers, ids = _setup(client, "attach@knowledgesphere.com")
    llm = StreamingLLM(answer="Annual leave is 24 days [1].")
    embed, provider = _patched(llm)
    with embed, provider:
        # "this" has no keyword match at all: without the attachment the
        # question would be unanswerable.
        response = client.post("/api/v1/chat/", json={
            "question": "what is this about?", "document_ids": [ids["Leave Policy.docx"]],
        }, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["retrieval"]["mode"] == "attached_full" and body["retrieval"]["attached_documents"] == 1
    assert body["retrieval"]["documents_searched"] == 1
    assert {source["filename"] for source in body["sources"]} == {"Leave Policy.docx"}
    prompt = llm.prompts[-1]
    assert "The user attached these documents and is asking about them: Leave Policy.docx" in prompt
    assert "complete text" in prompt
    # Both chunks of the document were sent, nothing from the other document.
    assert "24 days of annual leave" in prompt and "expires in March" in prompt and "docker" not in prompt.lower()

    messages = client.get(f"/api/v1/chat/sessions/{body['session_id']}/messages", headers=headers).json()
    assert messages[0]["citations"] == {"attachments": [{"document_id": ids["Leave Policy.docx"], "filename": "Leave Policy.docx"}]}

    # Regenerate keeps the attachment.
    with embed, provider:
        again = client.post("/api/v1/chat/", json={
            "question": "what is this about?", "session_id": body["session_id"],
            "regenerate_message_id": body["assistant_message_id"],
        }, headers=headers)
    assert again.status_code == 200 and again.json()["retrieval"]["mode"] == "attached_full"


def test_large_attachments_are_searched_and_each_document_is_represented(client, monkeypatch):
    from app.core.config import settings

    headers, ids = _setup(client, "attach-large@knowledgesphere.com")
    monkeypatch.setattr(settings, "attached_full_context_chars", 10)  # force the search path
    llm = StreamingLLM(answer="Stop it with docker stop [1]; leave is 24 days [2].")
    embed, provider = _patched(llm)
    with embed, provider:
        response = client.post("/api/v1/chat/", json={
            "question": "how do I stop a container?",
            "document_ids": [ids["Docker Commands.pdf"], ids["Leave Policy.docx"]],
        }, headers=headers)
    body = response.json()
    assert response.status_code == 200 and body["retrieval"]["mode"] != "attached_full"
    assert {source["filename"] for source in body["sources"]} == {"Docker Commands.pdf", "Leave Policy.docx"}
    assert "passages of them most relevant" in llm.prompts[-1]


def test_attachments_are_limited_to_three_readable_documents(client):
    headers, ids = _setup(client, "attach-limit@knowledgesphere.com")
    other_headers, other_ids = _setup(client, "attach-other@knowledgesphere.com")
    llm = StreamingLLM()
    embed, provider = _patched(llm)
    with embed, provider:
        too_many = client.post("/api/v1/chat/", json={"question": "hi", "document_ids": [1, 2, 3, 4]}, headers=headers)
        foreign = client.post("/api/v1/chat/", json={
            "question": "what is this?", "document_ids": [ids["Leave Policy.docx"], other_ids["Leave Policy.docx"]],
        }, headers=headers)
    assert too_many.status_code == 422
    assert foreign.status_code == 404 and foreign.json()["detail"] == "One or more attached documents are not available to you"
    # A refused request leaves no conversation behind.
    assert client.get("/api/v1/chat/sessions", headers=headers).json() == []


def test_documents_attached_earlier_stay_in_context_for_follow_ups(client):
    """Like files added to a ChatGPT/Claude chat: later questions need no re-attaching."""
    headers, ids = _setup(client, "attach-followup@knowledgesphere.com")
    llm = StreamingLLM(answer="Annual leave is 24 days [1].")
    embed, provider = _patched(llm)
    with embed, provider:
        first = client.post("/api/v1/chat/", json={
            "question": "summarize this", "document_ids": [ids["Leave Policy.docx"]],
        }, headers=headers).json()
        # No attachment, and no word that matches the document.
        follow_up = client.post("/api/v1/chat/", json={
            "question": "who wrote it?", "session_id": first["session_id"],
        }, headers=headers)
    assert follow_up.status_code == 200, follow_up.text
    retrieval = follow_up.json()["retrieval"]
    assert retrieval["attached_from"] == "conversation" and retrieval["mode"] == "attached_full"
    # The rest of the library is still searched in case the question is about something else.
    assert retrieval["documents_searched"] == 2
    prompt = llm.prompts[-1]
    assert "Earlier in this conversation the user attached these documents: Leave Policy.docx" in prompt
    assert "24 days of annual leave" in prompt and "expires in March" in prompt


def test_refused_turns_are_left_out_of_the_conversation_history():
    from app.ai.rag.prompt_templates import INSUFFICIENT_EVIDENCE
    from app.ai.rag.rag_service import RAGService, Turn

    history = [
        Turn("user", "how do I list containers?"), Turn("assistant", "Use docker ps -a [1]."),
        Turn("user", "who was the user??"), Turn("assistant", INSUFFICIENT_EVIDENCE),
    ]
    text = RAGService._history_text(history)
    assert text == "user: how do I list containers?\nassistant: Use docker ps -a ."
