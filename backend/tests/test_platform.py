"""Document viewer, health checks, request ids, migrations, LLM retries and evaluation."""
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (registers all tables)
from app.core.database import Base, get_db
from app.main import app as fastapi_app
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.user import User

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(bind=engine)
PlatformSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)


@pytest.fixture
def client():
    def override_db():
        db = PlatformSession()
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


def _headers(client, email):
    client.post("/api/v1/auth/register", json={"email": email, "full_name": "Viewer", "password": "Secure123"})
    token = client.post("/api/v1/auth/login", json={"email": email, "password": "Secure123"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _pdf_document(client, tmp_path, email):
    import pymupdf

    headers = _headers(client, email)
    pdf = pymupdf.open()
    pdf.new_page().insert_text((72, 100), "Cover page", fontsize=14)
    page = pdf.new_page()
    page.insert_text((72, 100), "Annual leave is 24 days per year.", fontsize=12)
    page.insert_text((72, 130), "Unused leave expires at the end of March.", fontsize=12)
    path = tmp_path / "policy.pdf"
    pdf.save(path)
    db = PlatformSession()
    try:
        owner = db.query(User).filter_by(email=email).one()
        document = Document(owner_id=owner.id, filename="Policy.pdf", storage_path=str(path), content_type="application/pdf",
                            status="completed", extracted_text="Annual leave is 24 days per year.")
        db.add(document)
        db.flush()
        db.add(DocumentChunk(document_id=document.id, chunk_index=0, page_number=2, stable_chunk_id=f"{email}-0",
                             chunk_text="Annual leave is 24 days per year.\nUnused leave expires at the end of March."))
        db.commit()
        return headers, document.id
    finally:
        db.close()


def test_document_detail_and_viewer_endpoints(client, tmp_path):
    headers, document_id = _pdf_document(client, tmp_path, "viewer@knowledgesphere.com")

    detail = client.get(f"/api/v1/documents/{document_id}?include_text=false", headers=headers).json()
    assert detail["viewer"] == "pdf" and detail["page_count"] == 2 and detail["chunk_count"] == 1
    assert detail["extracted_text"] is None and detail["can_edit"] is True

    image = client.get(f"/api/v1/documents/{document_id}/pages/2/image", headers=headers)
    assert image.status_code == 200 and image.content.startswith(b"\x89PNG")
    assert client.get(f"/api/v1/documents/{document_id}/pages/9/image", headers=headers).status_code == 404

    highlights = client.post(f"/api/v1/documents/{document_id}/pages/2/highlights",
                             json={"text": "Annual leave is 24 days per year.\nUnused leave expires at the end of March."},
                             headers=headers).json()
    assert highlights["matched_lines"] == 2
    assert all(0 <= rect["x"] <= 1 and 0 <= rect["y"] <= 1 for rect in highlights["rects"])
    assert highlights["rects"][0]["y"] < highlights["rects"][-1]["y"]

    chunks = client.get(f"/api/v1/documents/{document_id}/chunks?page=2", headers=headers).json()
    assert chunks[0]["page_number"] == 2

    stranger = _headers(client, "viewer.stranger@knowledgesphere.com")
    assert client.get(f"/api/v1/documents/{document_id}/pages/2/image", headers=stranger).status_code == 404


def test_document_list_supports_search_sort_and_total(client, tmp_path):
    headers = _headers(client, "listing@knowledgesphere.com")
    db = PlatformSession()
    try:
        owner = db.query(User).filter_by(email="listing@knowledgesphere.com").one()
        for name, size in (("beta.txt", 30), ("alpha.txt", 10), ("gamma-notes.txt", 20)):
            db.add(Document(owner_id=owner.id, filename=name, storage_path=name, size_bytes=size, status="completed"))
        db.commit()
    finally:
        db.close()

    by_name = client.get("/api/v1/documents/?sort=filename&order=asc&limit=2", headers=headers)
    assert [item["filename"] for item in by_name.json()] == ["alpha.txt", "beta.txt"]
    assert by_name.headers["X-Total-Count"] == "3"
    by_size = client.get("/api/v1/documents/?sort=size&order=desc", headers=headers).json()
    assert [item["size_bytes"] for item in by_size] == [30, 20, 10]
    assert [item["filename"] for item in client.get("/api/v1/documents/?search=NOTES", headers=headers).json()] == ["gamma-notes.txt"]


def test_health_endpoints_and_request_ids(client):
    live = client.get("/health")
    assert live.status_code == 200 and live.json()["status"] == "healthy"
    assert len(live.headers["X-Request-ID"]) >= 8

    with patch("app.main.engine", engine):
        ready = client.get("/health/ready", headers={"X-Request-ID": "trace-12345678"})
    body = ready.json()
    assert ready.headers["X-Request-ID"] == "trace-12345678"
    assert body["checks"]["database"]["ok"] is True
    assert body["checks"]["queue"]["mode"] == "thread"
    assert ready.status_code == (200 if body["status"] == "ready" else 503)


def test_migrations_build_the_same_schema_as_the_models(tmp_path):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app.core.migrations import run_migrations

    migrated = create_engine(f"sqlite:///{tmp_path / 'fresh.sqlite'}")
    run_migrations(migrated)
    run_migrations(migrated)  # idempotent at head

    with migrated.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True, "render_as_batch": True})
        assert compare_metadata(context, Base.metadata) == []
    assert "alembic_version" in inspect(migrated).get_table_names()


def test_llm_provider_retries_transient_errors(monkeypatch):
    from app.ai import llm_provider
    from app.core.config import settings

    monkeypatch.setattr(settings, "openai_api_key", "test-key")
    monkeypatch.setattr(settings, "openai_base_url", "https://api.groq.com/openai/v1")
    monkeypatch.setattr(settings, "llm_max_retries", 2)
    monkeypatch.setattr(llm_provider.time, "sleep", lambda _seconds: None)
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    responses = [
        httpx.Response(429, request=request, headers={"retry-after": "0"}),
        httpx.Response(503, request=request),
        httpx.Response(200, request=request, json={
            "model": "openai/gpt-oss-120b",
            "choices": [{"message": {"content": " Grounded answer [1]. "}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 30},
        }),
    ]
    monkeypatch.setattr(llm_provider.httpx, "post", lambda *args, **kwargs: responses.pop(0))

    provider = llm_provider.OpenAICompatibleProvider()
    assert provider.generate("system", "user") == "Grounded answer [1]."
    assert provider.last_usage["input_tokens"] == 120 and provider.last_usage["output_tokens"] == 30

    monkeypatch.setattr(llm_provider.httpx, "post", lambda *args, **kwargs: httpx.Response(400, request=request))
    with pytest.raises(httpx.HTTPStatusError):
        provider.generate("system", "user")  # client errors are not retried


def test_evaluation_scores_retrieval(client):
    from app.evaluation import EvalCase, evaluate

    _headers(client, "eval@knowledgesphere.com")
    db = PlatformSession()
    try:
        user = db.query(User).filter_by(email="eval@knowledgesphere.com").one()
        for filename, text in (("docker.txt", "docker stop halts a running container"), ("leave.txt", "annual leave is 24 days")):
            document = Document(owner_id=user.id, filename=filename, storage_path=filename, extracted_text=text, status="completed")
            db.add(document)
            db.flush()
            db.add(DocumentChunk(document_id=document.id, chunk_index=0, chunk_text=text, stable_chunk_id=f"eval-{filename}"))
        db.commit()

        class Embeddings:
            model_name = "eval-model"

            def embed(self, texts):
                return [[1.0 if "docker" in t.lower() or "container" in t.lower() else 0.0,
                         1.0 if "leave" in t.lower() else 0.0, 0.1] for t in texts]

        report = evaluate(db, user, [
            EvalCase("stop", "how do I stop a container?", expected_documents=["docker.txt"]),
            EvalCase("leave", "how many leave days do I get?", expected_documents=["leave.txt"]),
            EvalCase("none", "what is the boiling point of mercury?", should_decline=True),
        ], embedding_service_factory=Embeddings)
    finally:
        db.close()

    assert report["summary"]["hit_rate"] == 1.0
    assert report["summary"]["mrr"] == 1.0
    assert report["summary"]["decline_accuracy"] == 1.0
    assert report["cases"][0]["retrieved"][0] == "docker.txt"


def test_processing_result_notifies_the_owner(client, monkeypatch):
    from app.models.notification import Notification
    from app.services import notification_service

    _headers(client, "notify.doc@knowledgesphere.com")
    db = PlatformSession()
    try:
        owner = db.query(User).filter_by(email="notify.doc@knowledgesphere.com").one()
        document = Document(owner_id=owner.id, filename="ok.txt", storage_path="ok.txt", status="completed")
        db.add(document)
        db.commit()
        document_id, owner_id = document.id, owner.id
    finally:
        db.close()

    monkeypatch.setattr("app.core.database.SessionLocal", PlatformSession)
    notification_service.notify_document_result(document_id)

    db = PlatformSession()
    try:
        notes = db.query(Notification).filter_by(user_id=owner_id).all()
    finally:
        db.close()
    assert [(note.type, note.link) for note in notes] == [("document_processed", f"/documents/{document_id}")]


def test_anthropic_provider_sends_fallbacks_for_supported_models(monkeypatch):
    from app.ai.providers.anthropic_provider import AnthropicProvider
    from app.core.config import settings

    monkeypatch.setattr(settings, "anthropic_api_key", "sk-test")
    monkeypatch.setattr(settings, "anthropic_model", "claude-opus-5-5")
    provider = AnthropicProvider()
    captured = {}

    def fake_create(**params):
        captured.update(params)
        return SimpleNamespace(
            stop_reason="end_turn", model="claude-opus-5-5",
            content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text="Answer [1].")],
            usage=SimpleNamespace(input_tokens=50, output_tokens=10, cache_read_input_tokens=0, cache_creation_input_tokens=0),
        )

    monkeypatch.setattr(provider._client.beta.messages, "create", fake_create)
    assert provider.generate("system", "question") == "Answer [1]."
    assert captured["fallbacks"] == "default" and captured["betas"] == ["server-side-fallback-2026-07-01"]
    assert "temperature" not in captured
    assert provider.last_usage["provider"] == "anthropic" and provider.last_usage["input_tokens"] == 50
