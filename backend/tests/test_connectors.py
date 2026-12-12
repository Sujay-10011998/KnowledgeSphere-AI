"""Connectors: encrypted credentials, CRUD and permissions, every provider against a mocked
HTTP API (never the network), syncing into documents/versions/knowledge bases, the scheduler."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (registers all tables)
from app.core.config import settings
from app.core.database import Base, get_db
from app.main import app as fastapi_app
from app.models.connector import Connector
from app.models.document import Document
from app.models.document_version import DocumentVersion
from app.models.knowledge_base import knowledge_base_documents
from app.models.organization import Organization
from app.models.user import User
from app.services import secrets
from app.services.connectors import RemoteItem, provider_class
from app.services.connectors.google_drive import GoogleDriveProvider
from app.services.connectors.notion import NotionProvider
from app.services.connectors.sharepoint import SharePointProvider
from app.services.connectors.slack import SlackProvider
from app.services.connectors.sync import due_connectors
from app.workers import connector_scheduler

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(bind=engine)
TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)


@pytest.fixture
def client(tmp_path, monkeypatch):
    def override_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    previous = fastapi_app.dependency_overrides.get(get_db)
    fastapi_app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr("app.services.document_storage.settings.upload_dir", str(tmp_path))
    with patch("app.api.v1.endpoints.upload.enqueue_document"):
        yield TestClient(fastapi_app)
    if previous is None:
        fastapi_app.dependency_overrides.pop(get_db, None)
    else:
        fastapi_app.dependency_overrides[get_db] = previous


def _account(client, email):
    client.post("/api/v1/auth/register", json={"email": email, "full_name": "Connector Tester", "password": "Secure123"})
    login = client.post("/api/v1/auth/login", json={"email": email, "password": "Secure123"})
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    return headers, client.get("/api/v1/auth/me", headers=headers).json()["id"]


def _mock_http(monkeypatch, handler):
    """Every provider HTTP call goes to `handler` (an httpx.MockTransport)."""
    calls = []

    def recording(request):
        calls.append(request)
        return handler(request)

    monkeypatch.setattr(
        "app.services.connectors.base.make_client",
        lambda: httpx.Client(transport=httpx.MockTransport(recording), follow_redirects=True),
    )
    return calls


# ------------------------------------------------------------- Confluence fake

class FakeConfluence:
    def __init__(self):
        self.pages = {
            "101": {"title": "Onboarding", "when": "2026-01-01T10:00:00.000Z", "body": "<p>Laptops are issued on day one.</p>"},
            "102": {"title": "Expenses", "when": "2026-01-02T10:00:00.000Z", "body": "<p>Submit receipts within 30 days.</p>"},
        }
        self.token_ok = True

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if not self.token_ok:
            return httpx.Response(401, json={"message": "Unauthorized"})
        assert request.headers["authorization"].startswith("Basic ")
        path = request.url.path
        if path == "/wiki/rest/api/space/ENG":
            return httpx.Response(200, json={"key": "ENG", "name": "Engineering"})
        if path == "/wiki/rest/api/content" and request.url.params.get("spaceKey") == "ENG":
            results = [
                {"id": key, "title": page["title"], "version": {"when": page["when"]}, "_links": {"webui": f"/spaces/ENG/pages/{key}"}}
                for key, page in self.pages.items()
            ]
            return httpx.Response(200, json={"results": results, "_links": {}})
        if path.startswith("/wiki/rest/api/content/"):
            page = self.pages[path.rsplit("/", 1)[-1]]
            return httpx.Response(200, json={"title": page["title"], "body": {"storage": {"value": page["body"]}}})
        return httpx.Response(404)


CONFLUENCE = {
    "kind": "confluence",
    "name": "Engineering wiki",
    "config": {"base_url": "https://acme.atlassian.net/wiki/", "space_key": "ENG"},
    "credentials": {"email": "admin@acme.com", "api_token": "atl-secret-token-1234"},
    "sync_interval_minutes": 60,
}


# ------------------------------------------------------------------ secrets

def test_credentials_are_encrypted_and_need_the_same_key(monkeypatch):
    token = secrets.encrypt_json({"api_token": "very-secret"})
    assert "very-secret" not in token
    assert secrets.decrypt_json(token) == {"api_token": "very-secret"}
    monkeypatch.setattr(settings, "secrets_encryption_key", "another passphrase")
    with pytest.raises(secrets.SecretDecryptionError):
        secrets.decrypt_json(token)
    assert secrets.mask("abcdefghijkl") == "••••ijkl"


# ---------------------------------------------------------- CRUD and syncing

def test_connector_lifecycle_sync_versions_and_knowledge_base(client, monkeypatch):
    headers, user_id = _account(client, "connector-admin@knowledgesphere.com")
    fake = FakeConfluence()
    _mock_http(monkeypatch, fake)
    base = client.post("/api/v1/knowledge-bases/", json={"name": "Wiki", "description": ""}, headers=headers).json()

    kinds = client.get("/api/v1/connectors/kinds", headers=headers).json()
    assert {item["kind"] for item in kinds} == {"google_drive", "sharepoint", "confluence", "notion", "slack", "website"}
    assert all(item["help"] for item in kinds)

    created = client.post("/api/v1/connectors/", json={**CONFLUENCE, "knowledge_base_id": base["id"]}, headers=headers)
    assert created.status_code == 201, created.text
    connector = created.json()
    assert connector["config"]["base_url"] == "https://acme.atlassian.net"
    assert "atl-secret-token-1234" not in created.text
    assert connector["credentials_set"]["api_token"] == "••••1234"
    with TestSession() as db:
        stored = db.get(Connector, connector["id"]).credentials_encrypted
        assert "atl-secret" not in stored and secrets.decrypt_json(stored)["api_token"] == "atl-secret-token-1234"

    test = client.post(f"/api/v1/connectors/{connector['id']}/test", headers=headers).json()
    assert test == {"ok": True, "message": "Connected to space “Engineering”"}

    first = client.post(f"/api/v1/connectors/{connector['id']}/sync?wait=true", headers=headers)
    assert first.status_code == 202, first.text
    assert first.json()["run"]["added"] == 2 and first.json()["status"] == "ok"
    with TestSession() as db:
        documents = db.scalars(select(Document).where(Document.connector_id == connector["id"]).order_by(Document.id)).all()
        assert [item.filename for item in documents] == ["Onboarding.html", "Expenses.html"]
        assert all(item.source_type == "connector" and item.owner_id == user_id for item in documents)
        assert documents[0].external_id == "101"
        assert documents[0].source_url == "https://acme.atlassian.net/wiki/spaces/ENG/pages/101"
        linked = db.execute(select(knowledge_base_documents.c.document_id).where(knowledge_base_documents.c.knowledge_base_id == base["id"])).scalars().all()
        assert sorted(linked) == sorted(item.id for item in documents)
        for item in documents:
            item.status = "completed"  # processing (mocked here) has finished
        db.commit()
        onboarding_id = documents[0].id

    # Nothing changed: everything is skipped without downloading the pages again.
    second = client.post(f"/api/v1/connectors/{connector['id']}/sync?wait=true", headers=headers).json()
    assert second["run"]["skipped"] == 2 and second["run"]["added"] == 0

    # A page edited after our copy becomes a new version of the same document.
    fake.pages["101"].update(when=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(), body="<p>Laptops are issued in week one.</p>")
    third = client.post(f"/api/v1/connectors/{connector['id']}/sync?wait=true", headers=headers).json()
    assert third["run"]["updated"] == 1 and third["run"]["skipped"] == 1
    with TestSession() as db:
        versions = db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == onboarding_id)).all()
        assert sorted(item.version_number for item in versions) == [1, 2]
        assert db.get(Document, onboarding_id).status == "queued"

    history = client.get(f"/api/v1/connectors/{connector['id']}/history", headers=headers).json()
    assert [run["updated"] for run in history] == [1, 0, 0] and history[0]["trigger"] == "manual"
    listed = client.get("/api/v1/connectors/", headers=headers).json()
    assert listed[0]["document_count"] == 2 and listed[0]["stats"]["added"] == 2 and listed[0]["last_synced_at"]
    assert client.get("/api/v1/connectors/stats", headers=headers).json()["documents"] == 2

    # Expired token: the sync reports the problem instead of failing silently.
    fake.token_ok = False
    failed = client.post(f"/api/v1/connectors/{connector['id']}/sync?wait=true", headers=headers).json()
    assert failed["status"] == "error" and "refused the credentials" in failed["connector"]["last_error"]
    assert client.post(f"/api/v1/connectors/{connector['id']}/test", headers=headers).json()["ok"] is False

    # New token: only the sent credential is replaced.
    updated = client.patch(f"/api/v1/connectors/{connector['id']}", json={"credentials": {"api_token": "new-token-9999", "email": ""}, "sync_interval_minutes": 0}, headers=headers)
    assert updated.status_code == 200, updated.text
    assert updated.json()["credentials_set"]["api_token"] == "••••9999" and updated.json()["sync_interval_minutes"] == 0
    with TestSession() as db:
        assert secrets.decrypt_json(db.get(Connector, connector["id"]).credentials_encrypted)["email"] == "admin@acme.com"

    # Deleting the connector keeps its documents as ordinary ones by default.
    assert client.delete(f"/api/v1/connectors/{connector['id']}", headers=headers).status_code == 204
    with TestSession() as db:
        document = db.get(Document, onboarding_id)
        assert document.connector_id is None and not document.is_deleted


def test_documents_deleted_in_the_app_are_not_brought_back(client, monkeypatch):
    headers, _ = _account(client, "connector-deleted@knowledgesphere.com")
    _mock_http(monkeypatch, FakeConfluence())
    connector = client.post("/api/v1/connectors/", json=CONFLUENCE, headers=headers).json()
    client.post(f"/api/v1/connectors/{connector['id']}/sync?wait=true", headers=headers)
    with TestSession() as db:
        document = db.scalar(select(Document).where(Document.connector_id == connector["id"], Document.external_id == "102"))
        document.status = "completed"
        db.commit()
        document_id = document.id
    assert client.delete(f"/api/v1/documents/{document_id}", headers=headers).status_code == 204
    run = client.post(f"/api/v1/connectors/{connector['id']}/sync?wait=true", headers=headers).json()["run"]
    assert run["added"] == 0
    with TestSession() as db:
        assert db.scalar(select(Document).where(Document.connector_id == connector["id"], Document.external_id == "102", Document.is_deleted.is_(False))) is None


def test_invalid_settings_are_rejected_and_unsaved_settings_can_be_tested(client, monkeypatch):
    headers, _ = _account(client, "connector-settings@knowledgesphere.com")
    _mock_http(monkeypatch, FakeConfluence())
    missing = client.post("/api/v1/connectors/", json={**CONFLUENCE, "credentials": {"email": "a@b.c"}}, headers=headers)
    assert missing.status_code == 422 and "API token is required" in missing.text
    insecure = client.post("/api/v1/connectors/", json={**CONFLUENCE, "config": {"base_url": "http://acme.atlassian.net", "space_key": "ENG"}}, headers=headers)
    assert insecure.status_code == 422
    unknown = client.post("/api/v1/connectors/", json={**CONFLUENCE, "kind": "dropbox"}, headers=headers)
    assert unknown.status_code == 422
    too_often = client.post("/api/v1/connectors/", json={**CONFLUENCE, "sync_interval_minutes": 5}, headers=headers)
    assert too_often.status_code == 422
    tested = client.post("/api/v1/connectors/test", json={k: CONFLUENCE[k] for k in ("kind", "config", "credentials")}, headers=headers)
    assert tested.json()["ok"] is True


def test_only_organization_admins_manage_connectors(client, monkeypatch):
    admin_headers, admin_id = _account(client, "org-admin@connectors-test.com")
    member_headers, member_id = _account(client, "org-member@connectors-test.com")
    outsider_headers, _ = _account(client, "outsider@connectors-test.com")
    with TestSession() as db:
        organization = Organization(name="Connector Org", slug="connector-org")
        db.add(organization)
        db.flush()
        for user_id, role in ((admin_id, "ADMIN"), (member_id, "USER")):
            user = db.get(User, user_id)
            user.organization_id, user.role = organization.id, role
        db.commit()
    _mock_http(monkeypatch, FakeConfluence())
    created = client.post("/api/v1/connectors/", json=CONFLUENCE, headers=admin_headers)
    assert created.status_code == 201
    connector_id = created.json()["id"]
    assert client.get("/api/v1/connectors/", headers=member_headers).status_code == 403
    assert client.post("/api/v1/connectors/", json=CONFLUENCE, headers=member_headers).status_code == 403
    assert client.post(f"/api/v1/connectors/{connector_id}/sync", headers=member_headers).status_code == 403
    assert client.get(f"/api/v1/connectors/{connector_id}", headers=outsider_headers).status_code == 404
    assert client.get("/api/v1/connectors/", headers=outsider_headers).json() == []


# ----------------------------------------------------------------- providers

def _provider(monkeypatch, cls, handler, config=None, credentials=None):
    calls = _mock_http(monkeypatch, handler)
    return cls(cls.clean_config(config or {}), credentials or {}), calls


def test_google_drive_walks_subfolders_exports_google_docs_and_refreshes_tokens(monkeypatch):
    state = {"token": "expired"}

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            assert b"grant_type=refresh_token" in request.content
            return httpx.Response(200, json={"access_token": "fresh"})
        if request.headers["authorization"] != f"Bearer {state['token']}" and request.headers["authorization"] != "Bearer fresh":
            return httpx.Response(401)
        path, params = request.url.path, request.url.params
        if path == "/drive/v3/files" and "'folder-1' in parents" in params["q"]:
            return httpx.Response(200, json={"files": [
                {"id": "doc-1", "name": "Plan", "mimeType": "application/vnd.google-apps.document", "modifiedTime": "2026-02-01T09:00:00Z"},
                {"id": "sub", "name": "Sub", "mimeType": "application/vnd.google-apps.folder"},
                {"id": "zip-1", "name": "archive.zip", "mimeType": "application/zip"},
            ]})
        if path == "/drive/v3/files" and "'sub' in parents" in params["q"]:
            return httpx.Response(200, json={"files": [{"id": "pdf-1", "name": "Spec.pdf", "mimeType": "application/pdf", "size": "9"}]})
        if path == "/drive/v3/files/doc-1/export":
            assert "wordprocessingml" in params["mimeType"]
            return httpx.Response(200, content=b"PK\x03\x04docx")
        if path == "/drive/v3/files/pdf-1":
            assert params["alt"] == "media"
            return httpx.Response(200, content=b"%PDF-1.4", headers={"content-type": "application/pdf"})
        return httpx.Response(404)

    provider, _ = _provider(monkeypatch, GoogleDriveProvider, handler, {"folder_id": "folder-1"},
                            {"access_token": "expired-old", "refresh_token": "r", "client_id": "c", "client_secret": "s"})
    items = list(provider.list_items())
    assert [(item.external_id, item.name) for item in items] == [("doc-1", "Plan.docx"), ("pdf-1", "Spec.pdf")]
    assert items[0].modified_at == datetime(2026, 2, 1, 9, tzinfo=timezone.utc)
    assert provider.updated_credentials["access_token"] == "fresh"
    assert provider.fetch(items[0]).data.startswith(b"PK")
    assert provider.fetch(items[1]).data == b"%PDF-1.4"


def test_sharepoint_lists_a_library_folder_with_paging(monkeypatch):
    def handler(request):
        url = str(request.url)
        if url.startswith("https://graph.microsoft.com/v1.0/sites/site-1/drive/root:/Policies:/children"):
            return httpx.Response(200, json={
                "value": [
                    {"id": "f1", "name": "Leave.docx", "file": {}, "lastModifiedDateTime": "2026-03-01T00:00:00Z", "webUrl": "https://x/Leave.docx"},
                    {"id": "d1", "name": "Old", "folder": {"childCount": 1}},
                ],
                "@odata.nextLink": "https://graph.microsoft.com/v1.0/next-page",
            })
        if url == "https://graph.microsoft.com/v1.0/next-page":
            return httpx.Response(200, json={"value": [{"id": "f2", "name": "setup.exe", "file": {}}]})
        if url.startswith("https://graph.microsoft.com/v1.0/sites/site-1/drive/items/d1/children"):
            return httpx.Response(200, json={"value": [{"id": "f3", "name": "2019.pdf", "file": {}}]})
        if url == "https://graph.microsoft.com/v1.0/sites/site-1/drive/items/f1/content":
            return httpx.Response(200, content=b"PK\x03\x04")
        return httpx.Response(404, text=url)

    provider, calls = _provider(monkeypatch, SharePointProvider, handler, {"site_id": "site-1", "folder_path": "/Policies/"}, {"access_token": "t"})
    items = list(provider.list_items())
    assert [item.name for item in items] == ["Leave.docx", "2019.pdf"]
    assert provider.fetch(items[0]).data == b"PK\x03\x04"
    assert all(call.headers["authorization"] == "Bearer t" for call in calls)


def test_notion_pages_become_markdown(monkeypatch):
    def handler(request):
        assert request.headers["notion-version"] == "2022-06-28"
        if request.url.path == "/v1/search":
            return httpx.Response(200, json={"results": [{
                "id": "page-1", "last_edited_time": "2026-04-01T12:00:00.000Z", "url": "https://notion.so/page-1",
                "properties": {"Name": {"type": "title", "title": [{"plain_text": "Team Handbook"}]}},
            }], "has_more": False})
        if request.url.path == "/v1/blocks/page-1/children":
            return httpx.Response(200, json={"results": [
                {"id": "b1", "type": "heading_2", "heading_2": {"rich_text": [{"plain_text": "Holidays"}]}},
                {"id": "b2", "type": "bulleted_list_item", "has_children": True, "bulleted_list_item": {"rich_text": [{"plain_text": "25 days"}]}},
            ], "has_more": False})
        if request.url.path == "/v1/blocks/b2/children":
            return httpx.Response(200, json={"results": [
                {"id": "b3", "type": "to_do", "to_do": {"checked": True, "rich_text": [{"plain_text": "Book early"}]}},
            ], "has_more": False})
        return httpx.Response(404)

    provider, _ = _provider(monkeypatch, NotionProvider, handler, {}, {"api_token": "ntn_x"})
    [item] = list(provider.list_items())
    assert item.name == "Team Handbook.md"
    text = provider.fetch(item).data.decode()
    assert text.startswith("# Team Handbook") and "## Holidays" in text and "- 25 days" in text and "[x] Book early" in text


def test_slack_channel_history_with_threads(monkeypatch):
    def handler(request):
        method = request.url.path.rsplit("/", 1)[-1]
        params = request.url.params
        if method == "conversations.info":
            return httpx.Response(200, json={"ok": True, "channel": {"name": "general"}})
        if method == "conversations.history" and params.get("limit") == "1":
            return httpx.Response(200, json={"ok": True, "messages": [{"ts": "1767225600.000100"}]})
        if method == "conversations.history":
            assert "oldest" in params
            return httpx.Response(200, json={"ok": True, "has_more": False, "messages": [
                {"type": "message", "user": "U1", "text": "Release is Friday", "ts": "1767225600.000100", "thread_ts": "1767225600.000100", "reply_count": 1},
                {"type": "message", "subtype": "channel_join", "user": "U2", "text": "joined", "ts": "1767225500.0"},
            ]})
        if method == "conversations.replies":
            return httpx.Response(200, json={"ok": True, "messages": [
                {"type": "message", "user": "U1", "text": "Release is Friday", "ts": "1767225600.000100"},
                {"type": "message", "user": "U2", "text": "Noted", "ts": "1767225700.0"},
            ]})
        if method == "users.info":
            names = {"U1": "Ada Lovelace", "U2": "Alan Turing"}
            return httpx.Response(200, json={"ok": True, "user": {"real_name": names[params["user"]]}})
        if method == "auth.test":
            return httpx.Response(200, json={"ok": False, "error": "invalid_auth"})
        return httpx.Response(404)

    provider, _ = _provider(monkeypatch, SlackProvider, handler, {"channel_ids": "C1"}, {"bot_token": "xoxb-1"})
    [item] = list(provider.list_items())
    assert item.name == "Slack #general.md" and item.modified_at.year == 2026
    text = provider.fetch(item).data.decode()
    assert "**Ada Lovelace**" in text and "Release is Friday" in text and "  - **Alan Turing**" in text and "joined" not in text
    from app.services.connectors import ConnectorError

    with pytest.raises(ConnectorError, match="token is invalid"):
        provider.test()


def test_website_crawl_stays_on_the_site_and_respects_limits(monkeypatch):
    pages = {
        "/robots.txt": (200, "text/plain", "User-agent: *\nDisallow: /private/"),
        "/docs/": (200, "text/html", '<title>Docs home</title><a href="intro">Intro</a> <a href="/private/x">P</a> '
                   '<a href="https://other.example.org/docs/">Other</a> <a href="/docs/logo.png">L</a> <a href="#top">T</a>'),
        "/docs/intro": (200, "text/html", '<title>Intro</title><a href="/docs/deep">Deep</a>'),
        "/docs/deep": (200, "text/html", "<title>Deep</title>"),
        "/private/x": (200, "text/html", "<title>Secret</title>"),
    }
    seen = []

    def handler(request):
        seen.append(request.url.path)
        assert request.url.host == "docs.example.com"
        status, kind, body = pages.get(request.url.path, (404, "text/plain", ""))
        return httpx.Response(status, text=body, headers={"content-type": kind})

    monkeypatch.setattr("app.services.url_import.resolve_host", lambda host, port: ["93.184.216.34"])
    monkeypatch.setattr("app.services.url_import.make_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    cls = provider_class("website")
    provider = cls(cls.clean_config({"start_url": "https://docs.example.com/docs/", "max_depth": 1, "max_pages": 10}), {})
    items = list(provider.list_items())
    assert [item.name for item in items] == ["Docs home.html", "Intro.html"]  # depth 1: /docs/deep not followed
    assert "/private/x" not in seen
    assert provider.fetch(items[1]).data.startswith(b"<title>Intro")


# ----------------------------------------------------------------- scheduler

def test_scheduler_syncs_only_due_connectors_and_is_off_when_disabled(client, monkeypatch):
    headers, _ = _account(client, "scheduler@knowledgesphere.com")
    _mock_http(monkeypatch, FakeConfluence())
    due = client.post("/api/v1/connectors/", json={**CONFLUENCE, "name": "Due"}, headers=headers).json()
    manual = client.post("/api/v1/connectors/", json={**CONFLUENCE, "name": "Manual", "sync_interval_minutes": 0}, headers=headers).json()
    recent = client.post("/api/v1/connectors/", json={**CONFLUENCE, "name": "Recent"}, headers=headers).json()
    paused = client.post("/api/v1/connectors/", json={**CONFLUENCE, "name": "Paused", "is_active": False}, headers=headers).json()
    with TestSession() as db:
        db.get(Connector, recent["id"]).last_synced_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        db.commit()
        ids = due_connectors(db)
    assert due["id"] in ids and recent["id"] not in ids and manual["id"] not in ids and paused["id"] not in ids

    synced = connector_scheduler.run_due_syncs(session_factory=TestSession)
    assert due["id"] in synced
    with TestSession() as db:
        connector = db.get(Connector, due["id"])
        assert connector.status == "ok" and connector.stats["last_run"]["trigger"] == "schedule"
        assert due["id"] not in due_connectors(db)

    monkeypatch.setattr(settings, "connector_sync_enabled", False)
    connector_scheduler.start_connector_scheduler()
    assert connector_scheduler._thread is None


def test_remote_item_names_are_validated_like_uploads(client, monkeypatch):
    headers, _ = _account(client, "badfile@knowledgesphere.com")
    fake = FakeConfluence()
    fake.pages["103"] = {"title": "Bad", "when": "2026-01-03T00:00:00Z", "body": ""}
    _mock_http(monkeypatch, fake)

    original = provider_class("confluence").fetch

    def broken_fetch(self, item: RemoteItem):
        result = original(self, item)
        if item.external_id == "103":
            result.data = b""
        return result

    monkeypatch.setattr(provider_class("confluence"), "fetch", broken_fetch)
    connector = client.post("/api/v1/connectors/", json=CONFLUENCE, headers=headers).json()
    run = client.post(f"/api/v1/connectors/{connector['id']}/sync?wait=true", headers=headers).json()["run"]
    assert run["added"] == 2 and run["failed"] == 1 and "empty" in run["errors"][0]
    with TestSession() as db:
        assert db.get(Connector, connector["id"]).status == "ok"
