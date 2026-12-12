"""Structured extraction: presets, per-document LLM calls with sources, history and Excel export."""
import io
import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (registers all tables)
from app.core.database import Base, get_db
from app.main import app as fastapi_app
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.services import extraction_service

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(bind=engine)
TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(extraction_service, "RUN_INLINE", True)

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


class KeywordEmbeddings:
    model_name = "extraction-test-model"

    def embed(self, texts):
        return [[1.0 if "governing" in text.lower() else 0.0, 1.0 if "renew" in text.lower() else 0.0, 0.1] for text in texts]


class FieldLLM:
    """Answers each extraction from what the prompt contains."""

    def __init__(self, replies=None):
        self.calls = []
        self.replies = replies or {}
        self.last_usage = None

    def generate(self, system_prompt, user_prompt):
        self.calls.append(user_prompt)
        self.last_usage = {"provider": "fake", "model": "fake", "input_tokens": 50, "output_tokens": 10}
        for marker, reply in self.replies.items():
            if marker in user_prompt:
                return reply if isinstance(reply, str) else json.dumps(reply)
        return json.dumps({"fields": {}})


def _setup(client, email):
    client.post("/api/v1/auth/register", json={"email": email, "full_name": "Extract Tester", "password": "Secure123"})
    login = client.post("/api/v1/auth/login", json={"email": email, "password": "Secure123"})
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    user_id = client.get("/api/v1/auth/me", headers=headers).json()["id"]
    db = TestSession()
    try:
        ids = {}
        filler = "General provisions about services and cooperation between the parties. " * 25
        documents = {
            "Acme MSA.pdf": [
                "Master Services Agreement between Acme Corp and Beta LLC, effective March 1, 2024.",
                "The fees total USD 120,000 per year.",
            ],
            # Long enough (> 10k chars) to go through retrieval.
            "Long Contract.pdf": [filler] * 8 + [
                "This Agreement is governed by the laws of the State of New York.",
                "The term renews automatically for one-year periods unless 60 days notice is given.",
            ],
        }
        for filename, pages in documents.items():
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


def test_presets_are_listed(client):
    headers, _ = _setup(client, "extract.presets@knowledgesphere.com")
    presets = {item["key"]: item for item in client.get("/api/v1/extractions/presets", headers=headers).json()}
    assert {"contract", "invoice"} <= set(presets)
    assert [field["name"] for field in presets["invoice"]["fields"]][:3] == ["Vendor", "Invoice number", "Invoice date"]
    assert "Governing law" in [field["name"] for field in presets["contract"]["fields"]]


def test_extraction_runs_per_document_with_sources_and_exports_to_excel(client):
    headers, ids = _setup(client, "extract.run@knowledgesphere.com")
    llm = FieldLLM({
        "Document: Acme MSA.pdf": "```json\n" + json.dumps({"fields": {
            "Parties": {"value": ["Acme Corp", "Beta LLC"], "page": 1, "quote": "between Acme Corp and Beta LLC"},
            "Effective date": {"value": "March 1, 2024", "page": 1, "quote": "effective March 1, 2024"},
            "Total value": {"value": "USD 120,000", "page": 9, "quote": "The fees total USD 120,000 per year."},
            "Governing law": {"value": None, "page": None, "quote": None},
        }}) + "\n```",
        "Document: Long Contract.pdf": {"fields": {
            "Governing law": {"value": "New York", "page": 9, "quote": "governed by the laws of the State of New York"},
        }},
    })
    with (
        patch("app.api.v1.endpoints.extractions.get_llm_provider", return_value=llm),
        patch("app.api.v1.endpoints.extractions.EmbeddingService", KeywordEmbeddings),
    ):
        created = client.post("/api/v1/extractions", json={
            "preset": "contract", "document_ids": [ids["Acme MSA.pdf"], ids["Long Contract.pdf"]],
        }, headers=headers)
    assert created.status_code == 202, created.text
    body = created.json()
    assert body["status"] == "completed"
    assert body["name"] == "Contract fields"
    first, second = body["rows"]
    assert first["values"]["Parties"]["value"] == ["Acme Corp", "Beta LLC"]
    assert first["values"]["Effective date"]["value"] == "2024-03-01"
    # The page comes from the chunk that contains the quote, not the model's guess.
    assert first["values"]["Total value"]["page"] == 2
    assert first["values"]["Total value"]["chunk_index"] == 1
    assert first["values"]["Governing law"]["value"] is None
    assert second["values"]["Governing law"] == {
        "value": "New York", "page": 9, "quote": "governed by the laws of the State of New York", "chunk_index": 8,
    }
    # The long document was reduced to relevant passages within the budget.
    long_prompt = next(call for call in llm.calls if "Long Contract" in call)
    assert len(long_prompt) < 12_000 and "State of New York" in long_prompt

    listed = client.get("/api/v1/extractions", headers=headers).json()
    assert listed[0]["id"] == body["id"] and "rows" not in listed[0]

    export = client.get(f"/api/v1/extractions/{body['id']}/export.xlsx", headers=headers)
    assert export.status_code == 200
    workbook = load_workbook(io.BytesIO(export.content))
    assert workbook.sheetnames == ["Extraction", "Sources"]
    rows = list(workbook["Extraction"].iter_rows(values_only=True))
    assert rows[0][:3] == ("Document", "Parties", "Effective date")
    assert rows[1][:3] == ("Acme MSA.pdf", "Acme Corp; Beta LLC", "2024-03-01")
    sources = list(workbook["Sources"].iter_rows(values_only=True))
    assert ("Long Contract.pdf", "Governing law", "New York", 9, "governed by the laws of the State of New York") in sources

    other = {"Authorization": _setup(client, "extract.other@knowledgesphere.com")[0]["Authorization"]}
    assert client.get(f"/api/v1/extractions/{body['id']}", headers=other).status_code == 404
    assert client.delete(f"/api/v1/extractions/{body['id']}", headers=headers).status_code == 204
    assert client.get(f"/api/v1/extractions/{body['id']}", headers=headers).status_code == 404


def test_custom_fields_validation_and_authorization(client):
    headers, ids = _setup(client, "extract.custom@knowledgesphere.com")
    other_headers, other_ids = _setup(client, "extract.custom2@knowledgesphere.com")
    llm = FieldLLM({"Document:": "not json at all"})
    with patch("app.api.v1.endpoints.extractions.get_llm_provider", return_value=llm):
        response = client.post("/api/v1/extractions", json={
            "fields": [{"name": "Fee", "description": "annual fee", "type": "money"}], "document_ids": [ids["Acme MSA.pdf"]],
        }, headers=headers)
        assert response.json()["status"] == "failed"  # the reply was not JSON, twice
        assert len(llm.calls) == 2
        assert client.post("/api/v1/extractions", json={
            "fields": [{"name": "Fee"}, {"name": "fee"}], "document_ids": [ids["Acme MSA.pdf"]],
        }, headers=headers).status_code == 422
        assert client.post("/api/v1/extractions", json={
            "fields": [{"name": "Fee"}], "document_ids": [other_ids["Acme MSA.pdf"]],
        }, headers=headers).status_code == 404


def test_values_are_coerced_by_type():
    assert extraction_service.coerce_value("1,200", "number") == 1200
    assert extraction_service.coerce_value("Jan 5, 2025", "date") == "2025-01-05"
    assert extraction_service.coerce_value("a; b\nc", "list") == ["a", "b", "c"]
    assert extraction_service.coerce_value("N/A", "text") is None
