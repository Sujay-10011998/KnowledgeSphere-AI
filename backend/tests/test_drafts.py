"""Drafting documents from the user's documents: citations, editing, regeneration, DOCX/PDF export."""
import io
from unittest.mock import patch

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (registers all tables)
from app.core.database import Base, get_db
from app.main import app as fastapi_app
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.services import draft_service

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(bind=engine)
TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)


@pytest.fixture
def client():
    def override_db():
        db = TestSession()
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


class TopicEmbeddings:
    model_name = "draft-test-model"

    def embed(self, texts):
        return [[1.0 if "leave" in text.lower() else 0.0, 1.0 if "docker" in text.lower() else 0.0, 0.1] for text in texts]


class ScriptedLLM:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []
        self.last_usage = None

    def generate(self, system_prompt, user_prompt):
        self.calls.append((system_prompt, user_prompt))
        self.last_usage = {"provider": "fake", "model": "fake", "input_tokens": 300, "output_tokens": 120}
        return self.answer


def _setup(client, email):
    client.post("/api/v1/auth/register", json={"email": email, "full_name": "Draft Tester", "password": "Secure123"})
    login = client.post("/api/v1/auth/login", json={"email": email, "password": "Secure123"})
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    user_id = client.get("/api/v1/auth/me", headers=headers).json()["id"]
    db = TestSession()
    try:
        ids = {}
        for filename, pages in (
            ("Leave Policy.docx", ["Employees get 24 days of annual leave.", "Unused leave carries over up to 5 days."]),
            ("Docker Commands.pdf", ["docker ps -a lists all containers."]),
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


MEMO = "# Leave policy memo\n\n## Summary\n\n- Staff get **24 days** of annual leave [1].\n- Up to 5 days carry over [2]. Unknown [9]."


def _patches(llm):
    return (
        patch("app.api.v1.endpoints.drafts.get_llm_provider", return_value=llm),
        patch("app.api.v1.endpoints.drafts.EmbeddingService", TopicEmbeddings),
    )


def test_draft_is_written_from_chosen_documents_with_citations(client):
    headers, ids = _setup(client, "draft.create@knowledgesphere.com")
    llm = ScriptedLLM(MEMO)
    first, second = _patches(llm)
    with first, second:
        response = client.post("/api/v1/drafts", json={
            "instructions": "Draft a policy summary memo about annual leave",
            "document_ids": [ids["Leave Policy.docx"]], "length": "short", "tone": "formal",
        }, headers=headers)
    assert response.status_code == 201, response.text
    draft = response.json()
    assert draft["title"] == "Policy summary memo about annual leave"
    assert "[9]" not in draft["content"] and "[1]" in draft["content"]
    assert {source["filename"] for source in draft["sources"]} == {"Leave Policy.docx"}
    assert all(source["cited"] for source in draft["sources"])
    assert draft["document_ids"] == [ids["Leave Policy.docx"]]
    prompt = llm.calls[0][1]
    assert "Docker" not in prompt and "Tone: formal" in prompt and "about 250 words" in prompt

    listed = client.get("/api/v1/drafts", headers=headers).json()
    assert listed[0]["id"] == draft["id"] and "content" not in listed[0]


def test_edit_regenerate_export_and_delete(client):
    headers, ids = _setup(client, "draft.export@knowledgesphere.com")
    first, second = _patches(ScriptedLLM(MEMO))
    with first, second:
        draft = client.post("/api/v1/drafts", json={"instructions": "Write a memo on leave", "title": "Leave memo"}, headers=headers).json()

    edited = client.patch(f"/api/v1/drafts/{draft['id']}", json={"content": "# Leave memo\n\nOnly this [1]."}, headers=headers).json()
    assert [source["cited"] for source in edited["sources"]][:1] == [True]
    assert not any(source["cited"] for source in edited["sources"][1:])

    docx = client.get(f"/api/v1/drafts/{draft['id']}/export.docx", headers=headers)
    assert docx.status_code == 200
    document = DocxDocument(io.BytesIO(docx.content))
    texts = [(paragraph.style.name, paragraph.text) for paragraph in document.paragraphs]
    assert ("Heading 1", "Leave memo") in texts
    assert ("Heading 2", "Sources") in texts
    assert any(text.startswith("[1] Leave Policy.docx, p. 1") for _, text in texts)

    pdf = client.get(f"/api/v1/drafts/{draft['id']}/export.pdf", headers=headers)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    import pymupdf

    text = "".join(page.get_text() for page in pymupdf.open(stream=pdf.content, filetype="pdf"))
    assert "Only this [1]" in text and "Sources" in text

    first, second = _patches(ScriptedLLM("# Leave memo\n\nRegenerated [1]."))
    with first, second:
        regenerated = client.post(f"/api/v1/drafts/{draft['id']}/regenerate", json={"length": "long"}, headers=headers).json()
    assert regenerated["id"] == draft["id"] and "Regenerated [1]." in regenerated["content"]

    other_headers, _ = _setup(client, "draft.other@knowledgesphere.com")
    assert client.get(f"/api/v1/drafts/{draft['id']}", headers=other_headers).status_code == 404
    assert client.delete(f"/api/v1/drafts/{draft['id']}", headers=headers).status_code == 204
    assert client.get(f"/api/v1/drafts/{draft['id']}", headers=headers).status_code == 404


def test_unreadable_documents_are_refused(client):
    headers, _ = _setup(client, "draft.denied@knowledgesphere.com")
    _, other_ids = _setup(client, "draft.denied2@knowledgesphere.com")
    first, second = _patches(ScriptedLLM(MEMO))
    with first, second:
        response = client.post("/api/v1/drafts", json={
            "instructions": "Summarize", "document_ids": [other_ids["Leave Policy.docx"]],
        }, headers=headers)
    assert response.status_code == 404


def test_default_title():
    assert draft_service.default_title("Please draft a policy summary memo.") == "Policy summary memo"
