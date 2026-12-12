"""Answer features: follow-ups, cited-sentence highlights, other languages, deep research,
answer cache, stale answers, approved FAQ answers and spreadsheet answers in chat."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.ai.rag.citation_service import CitationService, Source
from app.ai.rag.prompt_templates import (
    CONDENSE_SYSTEM_PROMPT, FOLLOW_UPS_MARKER, PLAN_SYSTEM_PROMPT, TRANSLATE_SYSTEM_PROMPT,
)
from app.ai.rag.rag_service import RAGService, detect_script, split_follow_ups
from app.core.config import settings
from tests.test_rag_pipeline import PipelineSession, TopicEmbeddingService, _setup, client  # noqa: F401  (fixture)


class StreamingLLM:
    """Answers by streaming small pieces; scripted replies for helper prompts."""

    def __init__(self, answer, replies=None):
        self.answer = answer
        self.replies = replies or {}
        self.calls = []
        self.last_usage = None

    def generate(self, system_prompt, user_prompt):
        self.calls.append((system_prompt, user_prompt))
        for key, reply in self.replies.items():
            if system_prompt.startswith(key[:40]):
                return reply
        return self.answer

    def stream(self, system_prompt, user_prompt):
        self.calls.append((system_prompt, user_prompt))
        for start in range(0, len(self.answer), 3):
            yield self.answer[start:start + 3]


def _sources():
    return [Source(1, 7, "Leave.pdf", 2, [0], "Employees get 24 days of annual leave. Sick leave is separate.", "high")]


# ------------------------------------------------------------ pure helpers

def test_follow_ups_are_split_from_the_answer():
    answer, questions = split_follow_ups(f"Leave is 24 days [1].\n{FOLLOW_UPS_MARKER}\n- Can leave carry over?\n2. Who approves leave?\n")
    assert answer == "Leave is 24 days [1]."
    assert questions == ["Can leave carry over?", "Who approves leave?"]
    assert split_follow_ups("No block here.") == ("No block here.", [])
    answer, questions = split_follow_ups("Answer.\n\n**Follow-up questions:**\nWhat about sick leave?")
    assert answer == "Answer." and questions == ["What about sick leave?"]


def test_the_follow_up_block_is_never_streamed():
    llm = StreamingLLM(f"Leave is 24 days [1].\n{FOLLOW_UPS_MARKER}\nCan leave carry over?")
    rag = RAGService(None, llm_provider_factory=lambda: llm)
    prepared = SimpleNamespace(prompt="p", intent="question", hidden_tail="", sources=_sources(), limitations=[],
                               retrieval={}, started=0.0)
    streamed = "".join(rag.stream(prepared))
    assert FOLLOW_UPS_MARKER[:3] not in streamed and "carry over" not in streamed
    assert streamed.strip() == "Leave is 24 days [1]."
    result = rag.finalize(prepared, streamed)
    assert result.extra["follow_ups"] == ["Can leave carry over?"]


def test_the_cited_sentence_is_found_for_highlighting():
    sources = _sources()
    answer, sources = CitationService().resolve("Employees receive 24 days of annual leave each year [1].", sources)
    CitationService.annotate_highlights(answer, sources)
    assert sources[0].highlight == "Employees get 24 days of annual leave."
    assert sources[0].to_dict()["highlight"] == sources[0].highlight


def test_scripts_are_detected():
    assert detect_script("कर्मचारियों को कितनी छुट्टी मिलती है?") == "Devanagari"
    assert detect_script("কর্মচারীরা কত দিন ছুটি পান?") == "Bengali"
    assert detect_script("How many leave days?") is None
    assert detect_script("¿Cuántos días de vacaciones?") is None  # Latin script: answered in Spanish, not translated


# ------------------------------------------------------------ through chat

def test_a_question_in_hindi_is_searched_in_english_and_answered_in_hindi(client, monkeypatch):
    monkeypatch.setattr(settings, "multilingual_enabled", True)
    headers, ids = _setup(client, "answers.hindi@knowledgesphere.com")
    llm = StreamingLLM("कर्मचारियों को 24 दिन की वार्षिक छुट्टी मिलती है [1]।", {
        TRANSLATE_SYSTEM_PROMPT: "annual leave days for employees",
    })
    with (
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=llm),
    ):
        body = client.post("/api/v1/chat/", json={"question": "कर्मचारियों को कितनी वार्षिक छुट्टी मिलती है?"}, headers=headers).json()
    assert body["retrieval"]["language"] == "Devanagari"
    assert [item["filename"] for item in body["sources"]] == ["Leave Policy.docx"]
    assert "Devanagari script" in llm.calls[-1][1]


def test_deep_research_plans_several_searches(client, monkeypatch):
    monkeypatch.setattr(settings, "deep_research_max_steps", 2)
    headers, _ = _setup(client, "answers.deep@knowledgesphere.com")
    llm = StreamingLLM("Containers are listed with docker ps [1]; leave is 24 days [2].", {
        PLAN_SYSTEM_PROMPT: "docker containers\nannual leave days",
    })
    with (
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=llm),
    ):
        body = client.post("/api/v1/chat/", json={
            "question": "What do our documents say about docker and about leave?", "deep_research": True,
        }, headers=headers).json()
    assert body["retrieval"]["mode"] == "deep_research"
    assert body["retrieval"]["sub_queries"] == ["docker containers", "annual leave days"]
    assert {item["filename"] for item in body["sources"]} == {"Docker Commands.pdf", "Leave Policy.docx"}
    assert "deep-research question" in llm.calls[-1][1]


def test_the_same_question_is_answered_from_the_cache_until_a_document_changes(client, monkeypatch):
    monkeypatch.setattr(settings, "answer_cache_enabled", True)
    headers, ids = _setup(client, "answers.cache@knowledgesphere.com")
    llm = StreamingLLM("Run `docker ps -a` to list containers [1].")

    def ask():
        with (
            patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
            patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=llm),
        ):
            return client.post("/api/v1/chat/", json={"question": "How do I list docker containers?"}, headers=headers).json()

    first = ask()
    calls = len(llm.calls)
    second = ask()
    assert second["answer"] == first["answer"] and second["retrieval"].get("cached") is True
    assert len(llm.calls) == calls  # no LLM call for the cached answer
    assert second["sources"][0]["filename"] == "Docker Commands.pdf"

    from app.models.document import Document

    db = PipelineSession()
    try:
        db.get(Document, ids["Docker Commands.pdf"]).checksum = "changed"
        db.commit()
    finally:
        db.close()
    third = ask()
    assert not third["retrieval"].get("cached") and len(llm.calls) > calls


def test_an_answer_is_marked_stale_when_a_cited_document_gets_a_new_version(client):
    headers, ids = _setup(client, "answers.stale@knowledgesphere.com")
    llm = StreamingLLM("Run `docker ps -a` to list containers [1].")
    with (
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=llm),
    ):
        body = client.post("/api/v1/chat/", json={"question": "How do I list docker containers?"}, headers=headers).json()
    url = f"/api/v1/chat/sessions/{body['session_id']}/messages"
    assert client.get(url, headers=headers).json()[-1]["stale_sources"] == []

    from datetime import datetime, timedelta, timezone

    from app.models.document_version import DocumentVersion

    user_id = client.get("/api/v1/auth/me", headers=headers).json()["id"]
    db = PipelineSession()
    try:
        db.add(DocumentVersion(document_id=ids["Docker Commands.pdf"], uploader_id=user_id, version_number=2,
                               storage_path="v2.pdf", checksum="v2", created_at=datetime.now(timezone.utc) + timedelta(seconds=5)))
        db.commit()
    finally:
        db.close()
    stale = client.get(url, headers=headers).json()[-1]["stale_sources"]
    assert stale == [{"document_id": ids["Docker Commands.pdf"], "filename": "Docker Commands.pdf", "reason": "updated"}]


def test_an_approved_faq_answer_is_served_first(client):
    headers, ids = _setup(client, "answers.faq@knowledgesphere.com")
    entry = SimpleNamespace(id=9, question="How many leave days?", answer="Employees get 24 days [1].", sources=[
        {"index": 1, "document_id": ids["Leave Policy.docx"], "filename": "Leave Policy.docx", "page_number": 1,
         "chunk_index": 0, "excerpt": "Employees get 24 days of annual leave.", "relevance": "high", "cited": True},
    ])
    llm = StreamingLLM("should not be called")
    with (
        patch("app.services.faq_service.find_approved_answer", return_value=entry),
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=llm),
    ):
        body = client.post("/api/v1/chat/", json={"question": "how many leave days do I get"}, headers=headers).json()
    assert body["answer"] == "Employees get 24 days [1]." and body["faq"] == {"id": 9, "question": "How many leave days?"}
    assert body["retrieval"]["mode"] == "faq" and llm.calls == []


def test_a_spreadsheet_question_gets_an_exact_table_answer(client):
    headers, _ = _setup(client, "answers.table@knowledgesphere.com")
    user_id = client.get("/api/v1/auth/me", headers=headers).json()["id"]
    from app.models.document import Document

    db = PipelineSession()
    try:
        sheet = Document(owner_id=user_id, filename="spend.xlsx", storage_path="spend.xlsx", extracted_text="Quarter Amount", status="completed")
        db.add(sheet)
        db.flush()
        from app.models.document_chunk import DocumentChunk

        db.add(DocumentChunk(document_id=sheet.id, chunk_index=0, chunk_text="Quarter Amount\nQ3 12500", page_number=1,
                             stable_chunk_id=f"spend-{sheet.id}-0"))
        db.commit()
        sheet_id = sheet.id
    finally:
        db.close()
    result = {
        "answer": "Total spend in Q3 was **12,500.00**.", "table": {"columns": ["Quarter", "Total"], "rows": [["Q3", 12500]]},
        "chart": None, "operation": {"aggregations": [{"fn": "sum", "column": "Amount"}]},
        "sources": [{"document_id": sheet_id, "filename": "spend.xlsx", "sheet": "Sheet1", "rows_scanned": 40}],
    }
    seen = []

    def calculate(db, user, question, documents, llm_factory):
        seen.extend(document.filename for document in documents)
        return result

    with (
        patch("app.services.tabular_service.answer_table_question", side_effect=calculate),
        patch("app.api.v1.endpoints.chat.EmbeddingService", TopicEmbeddingService),
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=StreamingLLM("unused")),
    ):
        body = client.post("/api/v1/chat/", json={"question": "What was the total spend in Q3?"}, headers=headers).json()
    assert body["tabular"] == result and body["answer"].startswith("Total spend in Q3")
    assert body["sources"][0]["filename"] == "spend.xlsx"
    assert seen == ["spend.xlsx"]  # only spreadsheets are handed to the calculator


def test_search_filters_and_counts_tags(client):
    headers, ids = _setup(client, "answers.tags@knowledgesphere.com")
    from app.models.document import Document

    db = PipelineSession()
    try:
        db.get(Document, ids["Leave Policy.docx"]).tags = ["HR", "policy"]
        db.commit()
    finally:
        db.close()
    facets = client.get("/api/v1/search/facets", headers=headers).json()
    assert {"value": "hr", "count": 1} in facets["tags"]
    with patch("app.api.v1.endpoints.search.EmbeddingService", TopicEmbeddingService):
        body = client.post("/api/v1/search/", json={"query": "", "tags": ["hr"]}, headers=headers).json()
    assert [item["filename"] for item in body["results"]] == ["Leave Policy.docx"]
