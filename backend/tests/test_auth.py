import asyncio
import logging

from fastapi.testclient import TestClient
from fastapi.responses import RedirectResponse
from authlib.integrations.httpx_client._compat import httpx2
from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.starlette_client import OAuth
import pytest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app as fastapi_app
from app.core.database import Base, get_db
from app.core.oauth import GITHUB_OAUTH_SCOPE
from app.api.v1.endpoints.auth import (
    GITHUB_API_HEADERS,
    OAuthLoginError,
    _fetch_oauth_profile,
    _log_github_api_error,
)
import app.models


test_engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
Base.metadata.create_all(bind=test_engine)
TestSession = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)


def override_db():
    db = TestSession()
    try:
        yield db
    finally:
        db.close()


fastapi_app.dependency_overrides[get_db] = override_db
client = TestClient(fastapi_app)


class FakeEmbeddingService:
    model_name = "test-embedding-model"

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0] for _ in texts]


def test_health_endpoint():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_backend_homepage_has_project_overview_and_docs_link():
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "Grounded AI conversations" in response.text
    assert 'href="/docs"' in response.text


def test_oauth_callback_exchange_is_one_time():
    class FakeOAuthClient:
        async def authorize_access_token(self, request):
            return {
                "userinfo": {
                    "sub": "google-user-test-123",
                    "email": "oauth.google.user@knowledgesphere.com",
                    "email_verified": True,
                    "name": "OAuth Test User",
                }
            }

    with patch(
        "app.api.v1.endpoints.auth.get_oauth_client",
        return_value=FakeOAuthClient(),
    ):
        callback = client.get(
            "/api/v1/auth/oauth/google/callback",
            follow_redirects=False,
        )

    assert callback.status_code == 303
    callback_url = urlparse(callback.headers["location"])
    assert callback_url.path.endswith("/oauth/callback")
    code = parse_qs(callback_url.query)["code"][0]

    exchange = client.post("/api/v1/auth/oauth/exchange", json={"code": code})
    assert exchange.status_code == 200
    assert exchange.json()["token_type"] == "bearer"
    assert exchange.json()["access_token"]
    assert exchange.json()["refresh_token"]

    repeated_exchange = client.post(
        "/api/v1/auth/oauth/exchange",
        json={"code": code},
    )
    assert repeated_exchange.status_code == 401

    current_user = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {exchange.json()['access_token']}"},
    )
    assert current_user.status_code == 200
    assert current_user.json()["email"] == "oauth.google.user@knowledgesphere.com"
    assert current_user.json()["has_password"] is False

    password_set = client.post(
        "/api/v1/auth/me/password",
        json={"new_password": "NewSecure123"},
        headers={"Authorization": f"Bearer {exchange.json()['access_token']}"},
    )
    assert password_set.status_code == 200
    assert password_set.json()["has_password"] is True
    assert client.post("/api/v1/auth/login", json={
        "email": "oauth.google.user@knowledgesphere.com",
        "password": "NewSecure123",
    }).status_code == 200


def test_oauth_start_explains_when_provider_is_not_configured():
    with patch("app.api.v1.endpoints.auth.get_oauth_client", return_value=None):
        response = client.get(
            "/api/v1/auth/oauth/google/start",
            follow_redirects=False,
        )

    assert response.status_code == 303
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert query["oauth_error"] == ["not_configured"]
    assert query["provider"] == ["google"]


def test_oauth_callback_logs_safe_token_exchange_diagnostics(caplog):
    class FakeOAuthClient:
        async def authorize_access_token(self, request):
            raise OAuthError(
                error="bad_verification_code",
                description="Sensitive provider description",
            )

    with patch(
        "app.api.v1.endpoints.auth.get_oauth_client",
        return_value=FakeOAuthClient(),
    ):
        response = client.get(
            "/api/v1/auth/oauth/github/callback"
            "?code=authorization-code-secret&state=oauth-state&iss=https%3A%2F%2Fgithub.com%2Flogin%2Foauth",
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert "token_exchange" in caplog.text
    assert "bad_verification_code" in caplog.text
    assert "authorization-code-secret" not in caplog.text
    assert "Sensitive provider description" not in caplog.text


def test_github_oauth_callback_passes_access_token_to_profile_requests(caplog):
    access_token = {
        "access_token": "github-access-token",
        "token_type": "Bearer",
        "scope": "read:user,user:email",
    }

    class FakeResponse:
        def __init__(self, payload):
            self.payload = payload
            self.status_code = 200
            self.headers = {"X-OAuth-Scopes": "read:user,user:email"}

        def raise_for_status(self):
            pass

        def json(self):
            return self.payload

    class FakeOAuthClient:
        async def authorize_access_token(self, request):
            return access_token

        async def get(self, endpoint, *, token, headers):
            assert token is access_token
            assert headers == GITHUB_API_HEADERS
            if endpoint == "https://api.github.com/user":
                return FakeResponse({"id": 9138472, "login": "github-user"})
            assert endpoint == "https://api.github.com/user/emails"
            return FakeResponse([
                {
                    "email": "github.oauth.user@knowledgesphere.com",
                    "primary": True,
                    "verified": True,
                },
                {
                    "email": "github.oauth.secondary@knowledgesphere.com",
                    "primary": False,
                    "verified": True,
                },
            ])

    with patch(
        "app.api.v1.endpoints.auth.get_oauth_client",
        return_value=FakeOAuthClient(),
    ), caplog.at_level(logging.INFO):
        response = client.get(
            "/api/v1/auth/oauth/github/callback"
            "?code=authorization-code&state=oauth-state&iss=https%3A%2F%2Fgithub.com%2Flogin%2Foauth",
            follow_redirects=False,
        )

    assert response.status_code == 303
    callback_url = urlparse(response.headers["location"])
    assert callback_url.path.endswith("/oauth/callback")
    code = parse_qs(callback_url.query)["code"][0]

    exchange = client.post("/api/v1/auth/oauth/exchange", json={"code": code})
    assert exchange.status_code == 200
    assert exchange.json()["access_token"]
    assert exchange.json()["refresh_token"]

    current_user = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {exchange.json()['access_token']}"},
    )
    assert current_user.status_code == 200
    assert current_user.json()["email"] == "github.oauth.user@knowledgesphere.com"

    refresh = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": exchange.json()["refresh_token"]},
    )
    assert refresh.status_code == 200
    assert refresh.json()["refresh_token"] != exchange.json()["refresh_token"]
    assert "present=True" in caplog.text
    assert "token_type=Bearer" in caplog.text
    assert "granted_scopes=read:user,user:email" in caplog.text
    assert "status=200" in caplog.text
    assert "github-access-token" not in caplog.text


def test_github_profile_falls_back_to_another_verified_email():
    access_token = {"access_token": "github-access-token"}

    class FakeResponse:
        def __init__(self, payload):
            self.payload = payload
            self.status_code = 200
            self.headers = {}

        def raise_for_status(self):
            pass

        def json(self):
            return self.payload

    class FakeOAuthClient:
        async def get(self, endpoint, *, token, headers):
            assert token is access_token
            assert headers == GITHUB_API_HEADERS
            if endpoint == "https://api.github.com/user":
                return FakeResponse({"id": 9138473, "login": "github-user"})
            return FakeResponse([
                {
                    "email": "unverified.primary@knowledgesphere.com",
                    "primary": True,
                    "verified": False,
                },
                {
                    "email": "verified.secondary@knowledgesphere.com",
                    "primary": False,
                    "verified": True,
                },
            ])

    profile = asyncio.run(
        _fetch_oauth_profile("github", FakeOAuthClient(), access_token)
    )
    assert str(profile.email) == "verified.secondary@knowledgesphere.com"


def test_github_profile_handles_missing_verified_email():
    access_token = {"access_token": "github-access-token"}

    class FakeResponse:
        def __init__(self, payload):
            self.payload = payload
            self.status_code = 200
            self.headers = {}

        def raise_for_status(self):
            pass

        def json(self):
            return self.payload

    class FakeOAuthClient:
        async def get(self, endpoint, *, token, headers):
            if endpoint == "https://api.github.com/user":
                return FakeResponse({"id": 9138474, "login": "github-user"})
            return FakeResponse([])

    with pytest.raises(OAuthLoginError) as error:
        asyncio.run(_fetch_oauth_profile("github", FakeOAuthClient(), access_token))
    assert error.value.code == "email_unavailable"


def test_github_authorization_url_requests_required_scopes():
    oauth = OAuth()
    oauth.register(
        name="github_test",
        client_id="test-github-client",
        client_secret="test-github-secret",
        authorize_url="https://github.com/login/oauth/authorize",
        access_token_url="https://github.com/login/oauth/access_token",
        api_base_url="https://api.github.com/",
        client_kwargs={"scope": GITHUB_OAUTH_SCOPE},
    )
    github_client = oauth.create_client("github_test")
    redirect_uri = "http://localhost:8002/api/v1/auth/oauth/github/callback"

    with (
        patch(
            "app.api.v1.endpoints.auth.get_oauth_client",
            return_value=github_client,
        ),
        patch(
            "app.api.v1.endpoints.auth.settings.github_redirect_uri",
            redirect_uri,
        ),
    ):
        response = client.get(
            "/api/v1/auth/oauth/github/start",
            follow_redirects=False,
        )

    assert response.status_code == 302
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert query["scope"] == [GITHUB_OAUTH_SCOPE]
    assert query["redirect_uri"] == [redirect_uri]


def _github_status_error(status_code, headers=None):
    request = httpx2.Request(
        "GET",
        "https://api.github.com/user/emails",
        headers={"Authorization": "Bearer github-access-token-secret"},
    )
    response = httpx2.Response(
        status_code,
        request=request,
        headers=headers or {},
    )
    return httpx2.HTTPStatusError(
        f"HTTP {status_code}",
        request=request,
        response=response,
    )


@pytest.mark.parametrize(
    ("status_code", "headers", "expected_error"),
    [
        (401, {}, "github_auth_failed"),
        (
            403,
            {
                "X-OAuth-Scopes": "read:user",
                "X-Accepted-OAuth-Scopes": "user:email",
            },
            "github_permission_required",
        ),
        (403, {"X-RateLimit-Remaining": "0"}, "github_rate_limited"),
        (
            403,
            {"X-GitHub-SSO": "required; url=https://example.test"},
            "github_sso_required",
        ),
        (403, {"X-OAuth-Scopes": "user:email"}, "github_forbidden"),
        (429, {}, "github_rate_limited"),
    ],
)
def test_github_api_errors_are_classified_without_logging_secrets(
    status_code,
    headers,
    expected_error,
    caplog,
):
    with caplog.at_level(logging.WARNING):
        error_code = _log_github_api_error(
            _github_status_error(status_code, headers),
            {"scope": "read:user"},
        )

    assert error_code == expected_error
    assert f"status={status_code}" in caplog.text
    assert "github-access-token-secret" not in caplog.text
    assert "https://example.test" not in caplog.text


def test_github_403_without_scope_evidence_is_not_assumed_to_be_missing_scope():
    assert _log_github_api_error(_github_status_error(403), {}) == "github_forbidden"


def test_github_httpx2_forbidden_redirects_with_permission_message(caplog):
    access_token = {
        "access_token": "github-access-token-secret",
        "scope": "read:user",
    }

    class FakeResponse:
        def __init__(self, payload=None, error=None):
            self.payload = payload
            self.error = error
            self.status_code = error.response.status_code if error else 200
            self.headers = error.response.headers if error else {
                "X-OAuth-Scopes": "read:user,user:email"
            }

        def raise_for_status(self):
            if self.error:
                raise self.error

        def json(self):
            return self.payload

    class FakeOAuthClient:
        async def authorize_access_token(self, request):
            return access_token

        async def get(self, endpoint, *, token, headers):
            assert token is access_token
            assert headers == GITHUB_API_HEADERS
            if endpoint == "https://api.github.com/user":
                return FakeResponse({"id": 9138475, "login": "github-user"})
            return FakeResponse(
                error=_github_status_error(
                    403,
                    {
                        "X-OAuth-Scopes": "read:user",
                        "X-Accepted-OAuth-Scopes": "user:email",
                    },
                )
            )

    with (
        patch(
            "app.api.v1.endpoints.auth.get_oauth_client",
            return_value=FakeOAuthClient(),
        ),
        caplog.at_level(logging.WARNING),
    ):
        response = client.get(
            "/api/v1/auth/oauth/github/callback"
            "?code=authorization-code&state=oauth-state",
            follow_redirects=False,
        )

    assert response.status_code == 303
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert query["oauth_error"] == ["github_permission_required"]
    assert "granted_scopes=read:user" in caplog.text
    assert "github-access-token-secret" not in caplog.text


def test_github_oauth_start_uses_configured_redirect_uri():
    class FakeOAuthClient:
        redirect_uri = None
        scope = None

        async def authorize_redirect(self, request, redirect_uri, **kwargs):
            self.redirect_uri = redirect_uri
            self.scope = kwargs.get("scope")
            return RedirectResponse("https://github.com/login/oauth/authorize")

    client_stub = FakeOAuthClient()
    configured_redirect_uri = (
        "https://api.example.com/api/v1/auth/oauth/github/callback"
    )
    with (
        patch("app.api.v1.endpoints.auth.get_oauth_client", return_value=client_stub),
        patch("app.api.v1.endpoints.auth.settings.github_redirect_uri", configured_redirect_uri),
    ):
        response = client.get(
            "/api/v1/auth/oauth/github/start",
            follow_redirects=False,
        )

    assert response.status_code == 307
    assert client_stub.redirect_uri == configured_redirect_uri
    assert client_stub.scope == GITHUB_OAUTH_SCOPE


def test_backend_favicon_is_served_and_used_by_docs():
    favicon = client.get("/favicon.png")
    assert favicon.status_code == 200
    assert favicon.headers["content-type"] == "image/png"
    assert favicon.content.startswith(b"\x89PNG\r\n\x1a\n")

    ico = client.get("/favicon.ico", follow_redirects=False)
    assert ico.status_code == 307
    assert ico.headers["location"] == "/favicon.png"

    assert 'href="/favicon.png"' in client.get("/docs").text
    assert 'href="/favicon.png"' in client.get("/redoc").text


def test_register_login_and_me():
    email = "test.user@knowledgesphere.com"
    register = client.post("/api/v1/auth/register", json={
        "email": email,
        "full_name": "Test User",
        "password": "Secure123",
    })
    assert register.status_code in {201, 409}

    login = client.post("/api/v1/auth/login", json={
        "email": email,
        "password": "Secure123",
    })
    assert login.status_code == 200
    token = login.json()["access_token"]

    me = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me.status_code == 200
    assert me.json()["email"] == email
    assert me.json()["has_password"] is True


def test_profile_updates_name_and_requires_current_password():
    email = "profile.user@knowledgesphere.com"
    client.post("/api/v1/auth/register", json={
        "email": email,
        "full_name": "Profile User",
        "password": "Secure123",
    })
    login = client.post("/api/v1/auth/login", json={
        "email": email,
        "password": "Secure123",
    })
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    updated = client.patch(
        "/api/v1/auth/me",
        json={"full_name": "Updated Profile User"},
        headers=headers,
    )
    assert updated.status_code == 200
    assert updated.json()["full_name"] == "Updated Profile User"

    wrong_password = client.post(
        "/api/v1/auth/me/password",
        json={
            "current_password": "Wrong123",
            "new_password": "NewSecure123",
        },
        headers=headers,
    )
    assert wrong_password.status_code == 401

    changed = client.post(
        "/api/v1/auth/me/password",
        json={
            "current_password": "Secure123",
            "new_password": "NewSecure123",
        },
        headers=headers,
    )
    assert changed.status_code == 200
    assert client.post("/api/v1/auth/login", json={
        "email": email,
        "password": "NewSecure123",
    }).status_code == 200


def test_profile_avatar_upload_serve_and_remove(tmp_path, monkeypatch):
    email = "avatar.user@knowledgesphere.com"
    client.post("/api/v1/auth/register", json={
        "email": email,
        "full_name": "Avatar User",
        "password": "Secure123",
    })
    login = client.post("/api/v1/auth/login", json={
        "email": email,
        "password": "Secure123",
    })
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    monkeypatch.setattr(
        "app.api.v1.endpoints.auth.settings.upload_dir",
        str(tmp_path),
    )
    image = b"\x89PNG\r\n\x1a\nprofile-image-data"

    uploaded = client.post(
        "/api/v1/auth/me/avatar",
        files={"file": ("profile.png", image, "image/png")},
        headers=headers,
    )
    assert uploaded.status_code == 200
    avatar_url = uploaded.json()["avatar_url"]
    assert avatar_url.startswith("/auth/me/avatar?v=")

    avatar = client.get(f"/api/v1{avatar_url}", headers=headers)
    assert avatar.status_code == 200
    assert avatar.content == image
    assert avatar.headers["content-type"] == "image/png"

    removed = client.delete("/api/v1/auth/me/avatar", headers=headers)
    assert removed.status_code == 204
    current_user = client.get("/api/v1/auth/me", headers=headers)
    assert current_user.json()["avatar_url"] is None
    assert client.get("/api/v1/auth/me/avatar", headers=headers).status_code == 404


def test_profile_avatar_rejects_non_image_payload(tmp_path, monkeypatch):
    email = "invalid.avatar@knowledgesphere.com"
    client.post("/api/v1/auth/register", json={
        "email": email,
        "full_name": "Invalid Avatar",
        "password": "Secure123",
    })
    login = client.post("/api/v1/auth/login", json={
        "email": email,
        "password": "Secure123",
    })
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    monkeypatch.setattr(
        "app.api.v1.endpoints.auth.settings.upload_dir",
        str(tmp_path),
    )

    response = client.post(
        "/api/v1/auth/me/avatar",
        files={"file": ("profile.png", b"not-an-image", "image/png")},
        headers=headers,
    )
    assert response.status_code == 415


def test_existing_database_migration_marks_oauth_only_accounts(tmp_path, monkeypatch):
    from sqlalchemy import text

    import app.main as main_module

    legacy_engine = create_engine(f"sqlite:///{tmp_path / 'legacy.sqlite'}")
    with legacy_engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE users ("
            "id INTEGER PRIMARY KEY, organization_id INTEGER, "
            "email VARCHAR(320) NOT NULL UNIQUE, full_name VARCHAR(200) NOT NULL, "
            "hashed_password VARCHAR(255) NOT NULL, role VARCHAR(30) NOT NULL, "
            "is_active BOOLEAN NOT NULL, is_deleted BOOLEAN NOT NULL, "
            "created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL, "
            "last_login_at DATETIME)"
        ))
        connection.execute(text(
            "CREATE TABLE oauth_accounts (id INTEGER PRIMARY KEY, user_id INTEGER)"
        ))
        connection.execute(text(
            "CREATE TABLE audit_logs ("
            "id INTEGER PRIMARY KEY, user_id INTEGER, action VARCHAR(120))"
        ))
        connection.execute(text(
            "INSERT INTO users "
            "(id, email, full_name, hashed_password, role, is_active, is_deleted, "
            "created_at, updated_at) VALUES "
            "(1, 'oauth.only@knowledgesphere.com', 'OAuth Only', 'unused', "
            "'USER', TRUE, FALSE, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP), "
            "(2, 'password.user@knowledgesphere.com', 'Password User', 'unused', "
            "'USER', TRUE, FALSE, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        ))
        connection.execute(text(
            "INSERT INTO oauth_accounts (id, user_id) VALUES (1, 1), (2, 2)"
        ))
        connection.execute(text(
            "INSERT INTO audit_logs (id, user_id, action) VALUES (1, 2, 'register')"
        ))

    monkeypatch.setattr(main_module, "engine", legacy_engine)
    # Startup also warms up the embedding model and resumes pending documents;
    # neither belongs in a migration test (the warm-up would download a model).
    monkeypatch.setattr(main_module.document_queue, "warm_up_embedding_model", lambda: None)
    monkeypatch.setattr(main_module.document_queue, "enqueue_document", lambda document_id: None)
    monkeypatch.setattr(main_module.document_queue, "shutdown", lambda: None)
    monkeypatch.setattr(main_module.document_queue, "warm_up_reranker", lambda: None)
    monkeypatch.setattr(main_module.document_queue, "sync_vector_index", lambda: None)

    async def run_startup_migration():
        async with main_module.lifespan(fastapi_app):
            pass

    asyncio.run(run_startup_migration())
    with legacy_engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT id, password_auth_enabled FROM users ORDER BY id"
        )).all()

    assert rows == [(1, 0), (2, 1)]
    legacy_engine.dispose()


def test_chat_summarizes_authorized_document_text():
    email = "chat.user@knowledgesphere.com"
    register = client.post("/api/v1/auth/register", json={
        "email": email,
        "full_name": "Chat User",
        "password": "Secure123",
    })
    assert register.status_code in {201, 409}
    login = client.post("/api/v1/auth/login", json={
        "email": email,
        "password": "Secure123",
    })
    token = login.json()["access_token"]
    user_id = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    ).json()["id"]

    db = TestSession()
    try:
        from app.models.document import Document
        db.add(Document(
            owner_id=user_id,
            filename="product-guide.txt",
            storage_path="storage/uploads/test.txt",
            extracted_text="KnowledgeSphere provides secure document search. It supports grounded summaries and citations.",
            status="completed",
        ))
        db.commit()
    finally:
        db.close()

    class FakeLLM:
        def generate(self, system_prompt: str, user_prompt: str) -> str:
            return "KnowledgeSphere provides secure document search and grounded summaries."

    with (
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=FakeLLM()),
        patch("app.api.v1.endpoints.chat.EmbeddingService", FakeEmbeddingService),
        patch("app.api.v1.endpoints.chat.DocumentProcessingPipeline.process", return_value={}),
    ):
        response = client.post(
            "/api/v1/chat/",
            json={"question": "Summarize my uploaded documents"},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 200
    assert "Insufficient evidence" not in response.json()["answer"]
    assert len(response.json()["citations"]) == 1


def test_chat_provider_failure_returns_clear_status_not_raw_excerpts():
    email = "chat.failure@knowledgesphere.com"
    client.post("/api/v1/auth/register", json={
        "email": email,
        "full_name": "Chat Failure User",
        "password": "Secure123",
    })
    login = client.post("/api/v1/auth/login", json={
        "email": email,
        "password": "Secure123",
    })
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    user_id = client.get("/api/v1/auth/me", headers=headers).json()["id"]
    source_text = "The internal maintenance window starts at 22:00 UTC every Sunday."

    db = TestSession()
    try:
        from app.models.document import Document

        db.add(Document(
            owner_id=user_id,
            filename="maintenance.txt",
            storage_path="maintenance.txt",
            extracted_text=source_text,
            status="completed",
        ))
        db.commit()
    finally:
        db.close()

    class FailedLLM:
        def generate(self, system_prompt: str, user_prompt: str) -> str:
            raise RuntimeError("AI provider unavailable")

    with (
        patch("app.api.v1.endpoints.chat.get_llm_provider", return_value=FailedLLM()),
        patch("app.api.v1.endpoints.chat.EmbeddingService", FakeEmbeddingService),
        patch("app.api.v1.endpoints.chat.DocumentProcessingPipeline.process", return_value={}),
    ):
        response = client.post(
            "/api/v1/chat/",
            json={"question": "Summarize my uploaded documents"},
            headers=headers,
        )

    assert response.status_code == 200
    assert "couldn't create a reliable summary" in response.json()["answer"]
    assert source_text not in response.json()["answer"]
    assert response.json()["evidence_limitations"] == [
        "The AI provider is unavailable or not configured correctly."
    ]


def test_knowledge_base_can_scope_search_and_chat_to_added_document():
    email = "kb.user@knowledgesphere.com"
    client.post("/api/v1/auth/register", json={
        "email": email,
        "full_name": "Knowledge Base User",
        "password": "Secure123",
    })
    login = client.post("/api/v1/auth/login", json={"email": email, "password": "Secure123"})
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    user_id = client.get("/api/v1/auth/me", headers=headers).json()["id"]

    db = TestSession()
    try:
        from app.models.document import Document
        document = Document(
            owner_id=user_id,
            filename="policy.txt",
            storage_path="policy.txt",
            extracted_text="The retention policy keeps records for seven years.",
            status="completed",
        )
        db.add(document)
        db.commit()
        document_id = document.id
    finally:
        db.close()

    created = client.post(
        "/api/v1/knowledge-bases/",
        json={"name": "Policy collection", "description": "Company policies"},
        headers=headers,
    )
    assert created.status_code == 201
    knowledge_base_id = created.json()["id"]
    attached = client.post(
        f"/api/v1/knowledge-bases/{knowledge_base_id}/documents/{document_id}",
        headers=headers,
    )
    assert attached.status_code == 204

    details = client.get(f"/api/v1/knowledge-bases/{knowledge_base_id}", headers=headers)
    assert details.status_code == 200
    assert details.json()["documents"][0]["filename"] == "policy.txt"

    with (
        patch("app.api.v1.endpoints.search.EmbeddingService", FakeEmbeddingService),
        patch("app.api.v1.endpoints.search.DocumentProcessingPipeline.process", return_value={}),
    ):
        searched = client.post(
            f"/api/v1/search/?knowledge_base_id={knowledge_base_id}",
            json={"query": "records retention years"},
            headers=headers,
        )
    assert searched.status_code == 200
    assert searched.json()["results"][0]["document_id"] == document_id


def test_chat_history_can_favorite_and_delete_conversations_and_questions():
    email = "history.user@knowledgesphere.com"
    client.post("/api/v1/auth/register", json={
        "email": email,
        "full_name": "History User",
        "password": "Secure123",
    })
    login = client.post("/api/v1/auth/login", json={
        "email": email,
        "password": "Secure123",
    })
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    user_id = client.get("/api/v1/auth/me", headers=headers).json()["id"]

    db = TestSession()
    try:
        from app.models.chat import ChatMessage, ChatSession

        session = ChatSession(user_id=user_id, title="Project question")
        db.add(session)
        db.flush()
        question = ChatMessage(
            session_id=session.id,
            role="user",
            content="What is the project timeline?",
        )
        answer = ChatMessage(
            session_id=session.id,
            role="assistant",
            content="The project timeline is not available.",
        )
        db.add_all([question, answer])
        db.commit()
        session_id = session.id
        question_id = question.id
    finally:
        db.close()

    favorite_session = client.patch(
        f"/api/v1/chat/sessions/{session_id}/favorite",
        json={"is_favorite": True},
        headers=headers,
    )
    assert favorite_session.status_code == 200
    assert favorite_session.json()["is_favorite"] is True

    favorite_question = client.patch(
        f"/api/v1/chat/sessions/{session_id}/messages/{question_id}/favorite",
        json={"is_favorite": True},
        headers=headers,
    )
    assert favorite_question.status_code == 200
    messages = client.get(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=headers,
    ).json()
    assert messages[0]["is_favorite"] is True

    deleted_question = client.delete(
        f"/api/v1/chat/sessions/{session_id}/messages/{question_id}",
        headers=headers,
    )
    assert deleted_question.status_code == 204
    assert client.get(
        f"/api/v1/chat/sessions/{session_id}/messages",
        headers=headers,
    ).json() == []

    deleted_session = client.delete(
        f"/api/v1/chat/sessions/{session_id}",
        headers=headers,
    )
    assert deleted_session.status_code == 204