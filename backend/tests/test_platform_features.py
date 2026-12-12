"""LLM fallback, tracing, API keys, webhooks, the job dashboard and answer quality checks."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (registers all tables)
from app.core.database import Base, get_db
from app.main import app as fastapi_app
from app.models.chat import ChatMessage, ChatSession
from app.models.collaboration import AnswerFlag
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.platform import ApiKey, EvalRun, Webhook, WebhookDelivery
from app.models.processing_job import ProcessingJob
from app.models.user import User
from app.services import role_service

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(bind=engine)
FeatureSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)


@pytest.fixture
def client(monkeypatch):
    def override_db():
        db = FeatureSession()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr("app.core.database.SessionLocal", FeatureSession)
    previous = fastapi_app.dependency_overrides.get(get_db)
    fastapi_app.dependency_overrides[get_db] = override_db
    yield TestClient(fastapi_app)
    if previous is None:
        fastapi_app.dependency_overrides.pop(get_db, None)
    else:
        fastapi_app.dependency_overrides[get_db] = previous


def _headers(client, email):
    client.post("/api/v1/auth/register", json={"email": email, "full_name": "Platform User", "password": "Secure123"})
    token = client.post("/api/v1/auth/login", json={"email": email, "password": "Secure123"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _admin(client, email, organization):
    headers = _headers(client, email)
    assert client.post("/api/v1/organizations/", json={"name": organization}, headers=headers).status_code == 201
    db = FeatureSession()
    try:
        user = db.query(User).filter_by(email=email).one()
        role_service.change_role(db, None, user, "ADMIN", source="cli")
        db.commit()
        return headers, user.id, user.organization_id
    finally:
        db.close()


# ------------------------------------------------------------- LLM fallback
def _openai_response(url, text, model="m"):
    request = httpx.Request("POST", url)
    return httpx.Response(200, request=request, json={
        "model": model, "choices": [{"message": {"content": text}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    })


def test_fallback_provider_moves_to_the_secondary_key_on_rate_limit(monkeypatch):
    from app.ai import llm_provider
    from app.core.config import settings

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "openai_api_key", "primary-key")
    monkeypatch.setattr(settings, "openai_base_url", "https://api.groq.com/openai/v1")
    monkeypatch.setattr(settings, "openai_api_key_secondary", "secondary-key")
    monkeypatch.setattr(settings, "openai_model_secondary", "backup-model")
    monkeypatch.setattr(settings, "llm_fallback_providers", "openai_compatible_secondary, groq, unknown")
    monkeypatch.setattr(llm_provider.time, "sleep", lambda _seconds: pytest.fail("must not wait"))
    seen = []

    def post(url, headers=None, json=None, timeout=None):
        seen.append(headers["Authorization"])
        if headers["Authorization"] == "Bearer primary-key":
            return httpx.Response(429, request=httpx.Request("POST", url), headers={"retry-after": "3"})
        return _openai_response(url, " Backup answer ", model=json["model"])

    monkeypatch.setattr(llm_provider.httpx, "post", post)
    provider = llm_provider.get_llm_provider(max_retries=0)
    assert isinstance(provider, llm_provider.FallbackProvider)
    assert [item.name for item in provider.providers] == ["openai_compatible", "openai_compatible_secondary"]
    assert provider.generate("system", "user") == "Backup answer"
    assert seen == ["Bearer primary-key", "Bearer secondary-key"]
    assert provider.last_usage["provider"] == "openai_compatible_secondary"
    assert provider.last_usage["model"] == "backup-model"
    assert provider.last_usage["fallback_from"] == "openai_compatible"
    assert provider.name == "openai_compatible_secondary"

    # Every provider rate limited: the primary's error is raised and still described.
    monkeypatch.setattr(llm_provider.httpx, "post", lambda url, **kwargs: httpx.Response(
        429, request=httpx.Request("POST", url), headers={"retry-after": "3"}))
    with pytest.raises(httpx.HTTPStatusError) as error:
        llm_provider.get_llm_provider(max_retries=0).generate("system", "user")
    assert llm_provider.is_rate_limited(error.value)
    assert "about 3 seconds" in llm_provider.provider_error_detail(error.value)
    assert llm_provider.retry_after_seconds(error.value) == 3

    # A client error (400) is final: no fallback.
    calls = []

    def bad_request(url, headers=None, **kwargs):
        calls.append(headers["Authorization"])
        return httpx.Response(400, request=httpx.Request("POST", url))

    monkeypatch.setattr(llm_provider.httpx, "post", bad_request)
    with pytest.raises(httpx.HTTPStatusError):
        llm_provider.get_llm_provider(max_retries=0).generate("system", "user")
    assert calls == ["Bearer primary-key"]


def test_fallback_stream_only_before_the_first_token():
    from app.ai import llm_provider

    request = httpx.Request("POST", "https://example.test")

    class Failing(llm_provider.LLMProvider):
        name = "first"

        def __init__(self, fail_after_tokens: bool):
            super().__init__()
            self.fail_after_tokens = fail_after_tokens

        @property
        def model(self):
            return "first-model"

        def generate(self, system_prompt, user_prompt):
            raise httpx.ConnectError("down", request=request)

        def stream(self, system_prompt, user_prompt):
            if self.fail_after_tokens:
                yield "Half"
            raise httpx.ConnectError("down", request=request)

    class Working(llm_provider.LLMProvider):
        name = "second"

        @property
        def model(self):
            return "second-model"

        def generate(self, system_prompt, user_prompt):
            return "ok"

        def stream(self, system_prompt, user_prompt):
            yield "Hello "
            yield "world"
            self.last_usage = {"provider": self.name, "model": self.model, "input_tokens": 1, "output_tokens": 2, "latency_ms": 1}

    provider = llm_provider.FallbackProvider([Failing(False), Working()])
    assert "".join(provider.stream("s", "u")) == "Hello world"
    assert provider.last_usage["provider"] == "second" and provider.model == "second-model"

    provider = llm_provider.FallbackProvider([Failing(True), Working()])
    pieces = provider.stream("s", "u")
    assert next(pieces) == "Half"
    with pytest.raises(httpx.ConnectError):
        next(pieces)


def test_llm_status_never_shows_keys(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "openai_api_key", "sk-very-secret-primary")
    monkeypatch.setattr(settings, "openai_api_key_secondary", "sk-very-secret-secondary")
    monkeypatch.setattr(settings, "llm_fallback_providers", "openai_compatible_secondary,ollama")
    admin, _, _ = _admin(client, "llm.status@knowledgesphere.com", "LLM Status Org")
    user = _headers(client, "llm.status.user@knowledgesphere.com")

    assert client.get("/api/v1/admin/llm-status", headers=user).status_code == 403
    response = client.get("/api/v1/admin/llm-status", headers=admin)
    assert response.status_code == 200
    body = response.json()
    assert "very-secret" not in response.text
    assert body["primary"]["name"] == "openai_compatible" and body["primary"]["configured"] is True
    assert [item["name"] for item in body["fallbacks"]] == ["openai_compatible_secondary", "ollama"]
    assert body["fallback_active"] is True and body["tracing"]["enabled"] is False


# ----------------------------------------------------------------- tracing
def test_tracing_spans_requests_and_llm_calls(monkeypatch):
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from fastapi import FastAPI

    from app.ai import llm_provider
    from app.core import tracing
    from app.core.config import settings

    # Disabled: span() is a no-op.
    with tracing.span("nothing", a=1) as current:
        assert current is None

    exporter = InMemorySpanExporter()
    tracing.configure_tracing(exporter, service_name="ks-test")
    try:
        app = FastAPI()
        app.add_middleware(tracing.TracingMiddleware)

        @app.get("/items/{item_id}")
        def item(item_id: int):
            with tracing.span("retrieval", item=item_id, skipped=None, info={"x": 1}) as current:
                tracing.set_attributes(current, chunks=3)
            return {"id": item_id}

        assert TestClient(app).get("/items/7").json() == {"id": 7}

        monkeypatch.setattr(settings, "openai_api_key", "key")
        monkeypatch.setattr(llm_provider.httpx, "post", lambda url, **kwargs: _openai_response(url, "answer", model="traced-model"))
        llm_provider.OpenAICompatibleProvider(max_retries=0).generate("s", "u")
    finally:
        tracing.shutdown_tracing()

    spans = {span.name: span for span in exporter.get_finished_spans()}
    assert "GET /items/{item_id}" in spans
    server = spans["GET /items/{item_id}"]
    assert server.attributes["http.response.status_code"] == 200
    assert server.resource.attributes["service.name"] == "ks-test"
    retrieval = spans["retrieval"]
    assert retrieval.attributes["chunks"] == 3 and "skipped" not in retrieval.attributes
    assert retrieval.parent.span_id == server.context.span_id
    llm = spans["llm.generate"]
    assert llm.attributes["llm.model"] == "traced-model"
    assert llm.attributes["llm.input_tokens"] == 10 and llm.attributes["llm.output_tokens"] == 5
    assert not tracing.tracing_enabled()


# ---------------------------------------------------------------- API keys
def test_api_keys_authenticate_and_can_be_revoked(client):
    headers = _headers(client, "api.keys@knowledgesphere.com")
    created = client.post("/api/v1/api-keys", json={"name": "CI"}, headers=headers)
    assert created.status_code == 201
    key = created.json()["key"]
    assert key.startswith("ks_") and created.json()["prefix"] == key[:11]

    db = FeatureSession()
    try:
        record = db.query(ApiKey).one()
        assert record.key_hash == hashlib.sha256(key.encode()).hexdigest() and key not in (record.prefix, record.key_hash)
    finally:
        db.close()

    listed = client.get("/api/v1/api-keys", headers=headers).json()
    assert [item["name"] for item in listed] == ["CI"] and "key" not in listed[0]

    for auth in ({"Authorization": f"Bearer {key}"}, {"X-API-Key": key}):
        me = client.get("/api/v1/auth/me", headers=auth)
        assert me.status_code == 200 and me.json()["email"] == "api.keys@knowledgesphere.com"
    assert client.get("/api/v1/api-keys", headers=headers).json()[0]["last_used_at"] is not None
    assert client.get("/api/v1/auth/me", headers={"X-API-Key": "ks_wrong"}).status_code == 401
    assert client.get("/api/v1/auth/me").status_code == 401

    other = _headers(client, "api.keys.other@knowledgesphere.com")
    assert client.delete(f"/api/v1/api-keys/{listed[0]['id']}", headers=other).status_code == 404
    assert client.delete(f"/api/v1/api-keys/{listed[0]['id']}", headers=headers).status_code == 204
    revoked = client.get("/api/v1/auth/me", headers={"X-API-Key": key})
    assert revoked.status_code == 401 and "revoked" in revoked.json()["detail"]
    assert client.get("/api/v1/api-keys", headers=headers).json()[0]["active"] is False


# ---------------------------------------------------------------- webhooks
def test_webhooks_crud_test_delivery_and_signature(client, monkeypatch):
    from app.services import webhook_service

    headers = _headers(client, "hooks@knowledgesphere.com")
    assert client.post("/api/v1/webhooks", json={"url": "https://hooks.example.com/in", "events": ["nope"]}, headers=headers).status_code == 422
    created = client.post("/api/v1/webhooks", json={"url": "https://hooks.example.com/in", "events": ["document.processed"]}, headers=headers)
    assert created.status_code == 201
    hook = created.json()
    secret = hook["secret"]
    assert secret.startswith("whsec_") and hook["scope"] == "personal"
    assert "secret" not in client.get("/api/v1/webhooks", headers=headers).json()[0]

    sent = []

    def post(url, content=None, headers=None, timeout=None, follow_redirects=None):
        sent.append((url, content, headers))
        return httpx.Response(200, request=httpx.Request("POST", url), text="ok")

    monkeypatch.setattr(webhook_service.httpx, "post", post)
    tested = client.post(f"/api/v1/webhooks/{hook['id']}/test", headers=headers)
    assert tested.status_code == 200 and tested.json()["ok"] is True and tested.json()["event"] == "webhook.test"
    url, body, sent_headers = sent[0]
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert sent_headers["X-KnowledgeSphere-Signature"] == expected
    assert json.loads(body)["event"] == "webhook.test"

    deliveries = client.get(f"/api/v1/webhooks/{hook['id']}/deliveries", headers=headers).json()
    assert len(deliveries) == 1 and deliveries[0]["status_code"] == 200

    other = _headers(client, "hooks.other@knowledgesphere.com")
    assert client.get(f"/api/v1/webhooks/{hook['id']}/deliveries", headers=other).status_code == 404

    updated = client.patch(f"/api/v1/webhooks/{hook['id']}", json={"is_active": False, "rotate_secret": True}, headers=headers)
    assert updated.json()["is_active"] is False and updated.json()["secret"] != secret
    assert client.delete(f"/api/v1/webhooks/{hook['id']}", headers=headers).status_code == 204
    assert client.get("/api/v1/webhooks", headers=headers).json() == []


def test_webhook_urls_to_private_networks_are_refused_outside_development(monkeypatch):
    from app.core.config import settings
    from app.services import webhook_service

    monkeypatch.setattr(settings, "app_env", "production")
    for url in ("http://127.0.0.1:8002/hook", "http://localhost/hook", "http://10.0.0.5/x", "http://169.254.169.254/latest", "ftp://example.com"):
        with pytest.raises(webhook_service.WebhookUrlError):
            webhook_service.validate_url(url)
    monkeypatch.setattr(webhook_service.socket, "getaddrinfo", lambda *args, **kwargs: [(2, 1, 6, "", ("93.184.216.34", 443))])
    assert webhook_service.validate_url("https://hooks.example.com/x") == "https://hooks.example.com/x"
    monkeypatch.setattr(settings, "app_env", "test")
    assert webhook_service.validate_url("http://localhost:9000/hook") == "http://localhost:9000/hook"


def test_document_processed_emits_to_subscribed_webhooks(client, monkeypatch):
    from app.services import webhook_service

    headers = _headers(client, "hook.docs@knowledgesphere.com")
    hook = client.post("/api/v1/webhooks", json={"url": "https://hooks.example.com/docs", "events": ["document.processed", "document.failed"]}, headers=headers).json()
    client.post("/api/v1/webhooks", json={"url": "https://hooks.example.com/chat", "events": ["chat.answered"]}, headers=headers)
    db = FeatureSession()
    try:
        owner = db.query(User).filter_by(email="hook.docs@knowledgesphere.com").one()
        done = Document(owner_id=owner.id, filename="ok.txt", storage_path="ok.txt", status="completed")
        broken = Document(owner_id=owner.id, filename="bad.pdf", storage_path="bad.pdf", status="failed")
        db.add_all([done, broken])
        db.flush()
        db.add(DocumentChunk(document_id=done.id, chunk_index=0, chunk_text="hello", stable_chunk_id="hook-docs-0"))
        db.add(ProcessingJob(document_id=broken.id, status="failed", error="Unreadable PDF"))
        db.commit()
        done_id, broken_id = done.id, broken.id
    finally:
        db.close()

    sent = []
    monkeypatch.setattr(webhook_service, "RETRY_DELAYS", ())
    monkeypatch.setattr(webhook_service.httpx, "post", lambda url, content=None, **kwargs: (
        sent.append((url, json.loads(content))) or httpx.Response(204, request=httpx.Request("POST", url))))
    # One at a time: the in-memory test database shares a single connection between threads.
    webhook_service.document_processed(done_id)
    webhook_service.wait_for_deliveries()
    webhook_service.document_processed(broken_id)
    webhook_service.wait_for_deliveries()
    webhook_service.document_processed(999999)  # missing: ignored, never raises
    webhook_service.wait_for_deliveries()

    events = sorted((item["event"], item["data"]["document_id"]) for _, item in sent)
    assert events == [("document.failed", broken_id), ("document.processed", done_id)]
    assert all(url == "https://hooks.example.com/docs" for url, _ in sent)
    failed = next(item for _, item in sent if item["event"] == "document.failed")
    assert failed["data"]["error"] == "Unreadable PDF"
    db = FeatureSession()
    try:
        assert db.query(WebhookDelivery).filter_by(webhook_id=hook["id"]).count() == 2
        assert db.get(Webhook, hook["id"]).last_status == 204
    finally:
        db.close()

    # No subscribed webhook: nothing is submitted.
    submitted = []
    monkeypatch.setattr(webhook_service._executor, "submit", lambda *args: submitted.append(args))
    webhook_service.emit_event(None, 424242, "document.processed", {})
    assert submitted == []


# ------------------------------------------------------------ job dashboard
def test_job_dashboard_lists_failures_and_retries(client, monkeypatch, tmp_path):
    from app.api.v1.endpoints import jobs

    admin, admin_id, organization_id = _admin(client, "jobs.admin@knowledgesphere.com", "Jobs Org")
    stored = tmp_path / "stored.txt"
    stored.write_text("hello", encoding="utf-8")
    db = FeatureSession()
    try:
        failed = Document(owner_id=admin_id, organization_id=organization_id, filename="failed.txt", storage_path=str(stored), status="failed")
        gone = Document(owner_id=admin_id, organization_id=organization_id, filename="gone.txt", storage_path=str(tmp_path / "missing.txt"), status="failed")
        queued = Document(owner_id=admin_id, organization_id=organization_id, filename="queued.txt", storage_path=str(stored), status="queued")
        done = Document(owner_id=admin_id, organization_id=organization_id, filename="done.txt", storage_path=str(stored), status="completed")
        db.add_all([failed, gone, queued, done])
        db.flush()
        db.add(ProcessingJob(document_id=failed.id, status="failed", error="OCR crashed"))
        db.add(DocumentChunk(document_id=done.id, chunk_index=0, chunk_text="a", stable_chunk_id="jobs-done-0"))
        db.commit()
        failed_id, gone_id = failed.id, gone.id
    finally:
        db.close()

    enqueued = []
    monkeypatch.setattr(jobs, "enqueue_document", enqueued.append)
    assert client.get("/api/v1/admin/jobs/summary", headers=_headers(client, "jobs.user@knowledgesphere.com")).status_code == 403

    summary = client.get("/api/v1/admin/jobs/summary", headers=admin).json()
    assert summary["documents"]["failed"] == 2 and summary["documents"]["queued"] == 1 and summary["documents"]["completed"] == 1
    assert summary["reindex"]["chunks"] == 1 and summary["reindex"]["embedded_chunks"] == 0
    assert summary["reindex"]["documents_missing_embeddings"] == 1
    assert "mode" in summary["queue"]

    failures = client.get("/api/v1/admin/jobs", params={"status": "failed"}, headers=admin).json()
    assert failures["total"] == 2
    assert {item["filename"]: item["error"] for item in failures["items"]}["failed.txt"] == "OCR crashed"

    assert client.post(f"/api/v1/admin/jobs/{gone_id}/retry", headers=admin).status_code == 409
    retried = client.post(f"/api/v1/admin/jobs/{failed_id}/retry", headers=admin).json()
    assert retried == {"id": failed_id, "status": "queued", "queued": True} and enqueued == [failed_id]

    all_failed = client.post("/api/v1/admin/jobs/retry-failed", headers=admin).json()
    assert all_failed["queued"] == 0 and [item["document_id"] for item in all_failed["skipped"]] == [gone_id]


# ----------------------------------------------------------- answer quality
def test_quality_cases_runs_and_feedback_overview(client, monkeypatch):
    from app.api.v1.endpoints import quality

    admin, admin_id, organization_id = _admin(client, "quality.admin@knowledgesphere.com", "Quality Org")
    assert client.get("/api/v1/admin/quality/cases", headers=_headers(client, "quality.user@knowledgesphere.com")).status_code == 403
    assert client.post("/api/v1/admin/quality/runs", json={}, headers=admin).status_code == 409  # no questions yet

    db = FeatureSession()
    try:
        for filename, text in (("docker.txt", "docker stop halts a running container"), ("leave.txt", "annual leave is 24 days")):
            document = Document(owner_id=admin_id, organization_id=organization_id, filename=filename, storage_path=filename,
                                extracted_text=text, status="completed")
            db.add(document)
            db.flush()
            db.add(DocumentChunk(document_id=document.id, chunk_index=0, chunk_text=text, stable_chunk_id=f"quality-{filename}"))
        session = ChatSession(user_id=admin_id, organization_id=organization_id, title="Leave")
        db.add(session)
        db.flush()
        now = datetime.now(timezone.utc)
        db.add(ChatMessage(session_id=session.id, role="user", content="How many leave days?"))
        db.flush()
        bad = ChatMessage(session_id=session.id, role="assistant", content="Ten days.", feedback="down", feedback_comment="Wrong",
                          feedback_at=now, citation_metadata={"sources": [{"document_id": 2, "filename": "leave.txt", "page_number": None, "cited": True}]})
        good = ChatMessage(session_id=session.id, role="assistant", content="24 days.", feedback="up", feedback_at=now - timedelta(days=1))
        db.add_all([bad, good])
        db.flush()
        db.add(AnswerFlag(organization_id=organization_id, message_id=bad.id, user_id=admin_id, reason="wrong"))
        db.commit()
        session_id = session.id
    finally:
        db.close()

    case = client.post("/api/v1/admin/quality/cases", json={
        "question": "how do I stop a container?", "expected_documents": ["docker.txt", "docker.txt"],
    }, headers=admin)
    assert case.status_code == 201 and case.json()["expected_documents"] == ["docker.txt"]
    client.post("/api/v1/admin/quality/cases", json={"question": "boiling point of mercury?", "should_decline": True}, headers=admin)
    temp = client.post("/api/v1/admin/quality/cases", json={"question": "to delete"}, headers=admin).json()
    assert client.put(f"/api/v1/admin/quality/cases/{temp['id']}", json={"question": "how many leave days?", "expected_documents": ["leave.txt"]},
                      headers=admin).json()["expected_documents"] == ["leave.txt"]
    assert len(client.get("/api/v1/admin/quality/cases", headers=admin).json()) == 3
    assert "docker.txt" in client.get("/api/v1/admin/quality/document-names", headers=admin).json()

    class Embeddings:
        model_name = "quality-model"

        def embed(self, texts):
            return [[1.0 if "docker" in t.lower() or "container" in t.lower() else 0.0,
                     1.0 if "leave" in t.lower() else 0.0, 0.1] for t in texts]

    monkeypatch.setattr(quality, "_factories", lambda with_answers: (Embeddings, None))
    monkeypatch.setattr(quality, "_launch", quality.run_evaluation)  # run inline
    started = client.post("/api/v1/admin/quality/runs", json={"with_answers": False}, headers=admin)
    assert started.status_code == 202
    run = client.get(f"/api/v1/admin/quality/runs/{started.json()['id']}", headers=admin).json()
    assert run["status"] == "completed", run
    assert run["metrics"]["hit_rate"] == 1.0 and run["metrics"]["decline_accuracy"] == 1.0 and run["metrics"]["cases"] == 3
    assert len(run["cases"]) == 3
    runs = client.get("/api/v1/admin/quality/runs", headers=admin).json()
    assert [item["id"] for item in runs] == [run["id"]] and "cases" not in runs[0]

    overview = client.get("/api/v1/admin/quality/overview", headers=admin).json()
    assert overview["feedback"]["up"] == 1 and overview["feedback"]["down"] == 1 and overview["feedback"]["satisfaction"] == 0.5
    assert len(overview["feedback"]["by_day"]) == 2
    assert overview["open_flags"] == 1 and overview["cases"] == 3
    assert overview["latest_run"]["metrics"]["mrr"] == 1.0
    worst = overview["worst_answers"][0]
    assert worst["question"] == "How many leave days?" and worst["comment"] == "Wrong" and worst["session_id"] == session_id
    assert worst["sources"][0]["filename"] == "leave.txt"

    # The existing feedback report still works on the shared helpers.
    assert client.get("/api/v1/admin/feedback", headers=admin).json()["recent_negative"][0]["question"] == "How many leave days?"
    assert client.delete(f"/api/v1/admin/quality/cases/{temp['id']}", headers=admin).status_code == 204


def test_failed_evaluation_run_is_recorded(client, monkeypatch):
    from app.api.v1.endpoints import quality

    admin, _, _ = _admin(client, "quality.fail@knowledgesphere.com", "Quality Fail Org")
    client.post("/api/v1/admin/quality/cases", json={"question": "anything at all?"}, headers=admin)

    def broken(with_answers):
        raise RuntimeError("embedding model missing")

    monkeypatch.setattr(quality, "_factories", broken)
    monkeypatch.setattr(quality, "_launch", quality.run_evaluation)
    run_id = client.post("/api/v1/admin/quality/runs", json={}, headers=admin).json()["id"]
    run = client.get(f"/api/v1/admin/quality/runs/{run_id}", headers=admin).json()
    assert run["status"] == "failed" and "embedding model missing" in run["error"]
    db = FeatureSession()
    try:
        assert db.get(EvalRun, run_id).finished_at is not None
    finally:
        db.close()
