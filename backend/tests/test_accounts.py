"""Account security, password reset, organizations, invitations and notifications."""
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (registers all tables)
from app.core import config
from app.core.database import Base, get_db
from app.main import app as fastapi_app
from app.models.document import Document
from app.models.organization import Organization
from app.models.user import User
from app.services import email_service, role_service

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(bind=engine)
AccountSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
PASSWORD = "Secure123"


@pytest.fixture
def client():
    def override_db():
        db = AccountSession()
        try:
            yield db
        finally:
            db.close()

    previous = fastapi_app.dependency_overrides.get(get_db)
    fastapi_app.dependency_overrides[get_db] = override_db
    email_service.outbox.clear()
    yield TestClient(fastapi_app)
    if previous is None:
        fastapi_app.dependency_overrides.pop(get_db, None)
    else:
        fastapi_app.dependency_overrides[get_db] = previous


def _register(client, email, password=PASSWORD, **extra):
    return client.post("/api/v1/auth/register", json={"email": email, "full_name": email.split("@")[0], "password": password, **extra})


def _login(client, email, password=PASSWORD):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def _headers(client, email):
    _register(client, email)
    return {"Authorization": f"Bearer {_login(client, email).json()['access_token']}"}


def _org_admin(client, email, organization):
    """Register, create an organization, and appoint the first administrator the
    way scripts/create_admin.py does (nobody becomes one automatically)."""
    headers = _headers(client, email)
    assert client.post("/api/v1/organizations/", json={"name": organization}, headers=headers).status_code == 201
    db = AccountSession()
    try:
        user = db.query(User).filter_by(email=email).one()
        role_service.change_role(db, None, user, "ADMIN", source="cli")
        db.commit()
    finally:
        db.close()
    return headers


def _token_from_last_email(prefix: str) -> str:
    message = email_service.outbox[-1]
    url = next(word for word in message.text.split() if word.startswith("http"))
    if prefix == "reset":
        return parse_qs(urlparse(url).query)["token"][0]
    return urlparse(url).path.rsplit("/", 1)[-1]


# ----------------------------------------------------------- JWT secret

def test_weak_jwt_secret_is_refused_outside_development(monkeypatch):
    monkeypatch.setattr(config.settings, "app_env", "production")
    for secret in ("replace-with-a-random-secret", "short-secret", "a" * 40):
        monkeypatch.setattr(config.settings, "jwt_secret_key", secret)
        with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
            config.validate_security_settings()
    monkeypatch.setattr(config.settings, "jwt_secret_key", "k2V9q-L0x_8rTnB4mWc7Zy1Ue6Hs3Pd5Ga")
    config.validate_security_settings()


def test_weak_jwt_secret_only_warns_in_development(monkeypatch):
    monkeypatch.setattr(config.settings, "app_env", "development")
    monkeypatch.setattr(config.settings, "jwt_secret_key", "replace-with-a-random-secret")
    config.validate_security_settings()


# ------------------------------------------------------------- lockout

def test_repeated_wrong_passwords_lock_the_account(client, monkeypatch):
    monkeypatch.setattr(config.settings, "login_max_failed_attempts", 3)
    email = "lockout@knowledgesphere.com"
    _register(client, email)

    statuses = [_login(client, email, "Wrong1234").status_code for _ in range(3)]
    locked = _login(client, email)  # even the right password is refused now

    assert statuses == [401, 401, 401]
    assert locked.status_code == 423
    assert "locked" in locked.json()["detail"]

    db = AccountSession()
    try:
        user = db.query(User).filter_by(email=email).one()
        user.locked_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    finally:
        db.close()
    assert _login(client, email).status_code == 200


def test_successful_login_resets_the_failure_count(client, monkeypatch):
    monkeypatch.setattr(config.settings, "login_max_failed_attempts", 3)
    email = "reset.count@knowledgesphere.com"
    _register(client, email)
    _login(client, email, "Wrong1234")
    _login(client, email, "Wrong1234")
    assert _login(client, email).status_code == 200
    assert _login(client, email, "Wrong1234").status_code == 401
    assert _login(client, email, "Wrong1234").status_code == 401
    assert _login(client, email).status_code == 200


def test_auth_endpoints_are_rate_limited_per_ip(client, monkeypatch):
    monkeypatch.setattr(config.settings, "rate_limit_enabled", True)
    monkeypatch.setattr(config.settings, "auth_rate_limit_per_minute", 3)

    responses = [_login(client, f"nobody{index}@knowledgesphere.com", "Wrong1234") for index in range(4)]

    assert [response.status_code for response in responses] == [401, 401, 401, 429]
    assert int(responses[-1].headers["Retry-After"]) >= 1


# ------------------------------------------------------- password reset

def test_password_reset_flow(client):
    email = "forgot@knowledgesphere.com"
    headers = _headers(client, email)

    unknown = client.post("/api/v1/auth/forgot-password", json={"email": "nobody@knowledgesphere.com"})
    assert unknown.status_code == 200
    assert not email_service.outbox  # nothing sent, same answer

    known = client.post("/api/v1/auth/forgot-password", json={"email": email})
    assert known.status_code == 200
    assert known.json()["detail"] == unknown.json()["detail"]
    token = _token_from_last_email("reset")

    verified = client.post("/api/v1/auth/reset-password/verify", json={"token": token})
    assert verified.status_code == 200 and verified.json()["email"].endswith("@knowledgesphere.com")
    weak = client.post("/api/v1/auth/reset-password", json={"token": token, "new_password": "weakpassword"})
    assert weak.status_code == 422

    reset = client.post("/api/v1/auth/reset-password", json={"token": token, "new_password": "Brand-New-9"})
    assert reset.status_code == 200
    assert _login(client, email).status_code == 401
    assert _login(client, email, "Brand-New-9").status_code == 200
    reused = client.post("/api/v1/auth/reset-password", json={"token": token, "new_password": "Another-9x"})
    assert reused.status_code == 400

    notifications = client.get("/api/v1/notifications/", headers=headers).json()
    assert any(item["title"] == "Your password was reset" for item in notifications["items"])


def test_new_reset_request_invalidates_the_previous_link(client):
    email = "forgot.twice@knowledgesphere.com"
    _register(client, email)
    client.post("/api/v1/auth/forgot-password", json={"email": email})
    first = _token_from_last_email("reset")
    client.post("/api/v1/auth/forgot-password", json={"email": email})
    second = _token_from_last_email("reset")

    assert client.post("/api/v1/auth/reset-password", json={"token": first, "new_password": "Brand-New-9"}).status_code == 400
    assert client.post("/api/v1/auth/reset-password", json={"token": second, "new_password": "Brand-New-9"}).status_code == 200


def test_password_reset_unlocks_a_locked_account(client, monkeypatch):
    monkeypatch.setattr(config.settings, "login_max_failed_attempts", 2)
    email = "locked.reset@knowledgesphere.com"
    _register(client, email)
    _login(client, email, "Wrong1234")
    _login(client, email, "Wrong1234")
    assert _login(client, email).status_code == 423

    client.post("/api/v1/auth/forgot-password", json={"email": email})
    client.post("/api/v1/auth/reset-password", json={"token": _token_from_last_email("reset"), "new_password": "Brand-New-9"})

    assert _login(client, email, "Brand-New-9").status_code == 200


# ---------------------------------------------- organizations & invites

def test_user_creates_organization_and_keeps_their_documents(client):
    email = "founder@knowledgesphere.com"
    headers = _headers(client, email)
    db = AccountSession()
    try:
        owner = db.query(User).filter_by(email=email).one()
        db.add(Document(owner_id=owner.id, filename="mine.txt", storage_path="mine.txt", status="completed", extracted_text="x"))
        db.commit()
    finally:
        db.close()

    created = client.post("/api/v1/organizations/", json={"name": "Acme Research"}, headers=headers)

    assert created.status_code == 201
    assert created.json()["my_role"] == "USER"  # creating an organization grants no role
    assert created.json()["document_count"] == 1
    documents = client.get("/api/v1/documents/", headers=headers).json()
    assert [item["filename"] for item in documents] == ["mine.txt"]
    again = client.post("/api/v1/organizations/", json={"name": "Second Org"}, headers=headers)
    assert again.status_code == 409


def test_invited_person_registers_into_the_organization(client):
    admin = _org_admin(client, "admin.invite@knowledgesphere.com", "Invite Org")

    invited = client.post("/api/v1/organizations/current/invitations", json={"email": "new.member@knowledgesphere.com", "role": "MANAGER"}, headers=admin)
    assert invited.status_code == 201
    token = invited.json()["invite_url"].rsplit("/", 1)[-1]
    assert email_service.outbox[-1].to == "new.member@knowledgesphere.com"

    preview = client.get(f"/api/v1/organizations/invitations/{token}")
    assert preview.status_code == 200
    assert preview.json()["organization"] == "Invite Org" and preview.json()["has_account"] is False

    wrong_email = _register(client, "someone.else@knowledgesphere.com", invite_token=token)
    assert wrong_email.status_code == 403
    joined = _register(client, "new.member@knowledgesphere.com", invite_token=token)
    assert joined.status_code == 201
    assert joined.json()["role"] == "MANAGER" and joined.json()["organization_id"] is not None

    assert client.get(f"/api/v1/organizations/invitations/{token}").status_code == 410
    members = client.get("/api/v1/users/", headers=admin).json()
    assert {item["email"] for item in members["items"]} == {"admin.invite@knowledgesphere.com", "new.member@knowledgesphere.com"}
    notifications = client.get("/api/v1/notifications/", headers=admin).json()
    assert any("joined Invite Org" in item["title"] for item in notifications["items"])


def test_existing_user_accepts_invitation_while_signed_in(client):
    admin = _org_admin(client, "admin.accept@knowledgesphere.com", "Accept Org")
    member = _headers(client, "existing.member@knowledgesphere.com")
    token = client.post("/api/v1/organizations/current/invitations", json={"email": "existing.member@knowledgesphere.com"}, headers=admin).json()["invite_url"].rsplit("/", 1)[-1]

    accepted = client.post(f"/api/v1/organizations/invitations/{token}/accept", headers=member)

    assert accepted.status_code == 200
    assert accepted.json()["name"] == "Accept Org" and accepted.json()["my_role"] == "USER"


def test_only_managers_invite_and_only_admins_invite_admins(client):
    admin = _org_admin(client, "admin.perm@knowledgesphere.com", "Perm Org")
    token = client.post("/api/v1/organizations/current/invitations", json={"email": "plain.user@knowledgesphere.com"}, headers=admin).json()["invite_url"].rsplit("/", 1)[-1]
    _register(client, "plain.user@knowledgesphere.com", invite_token=token)
    user = {"Authorization": f"Bearer {_login(client, 'plain.user@knowledgesphere.com').json()['access_token']}"}

    denied = client.post("/api/v1/organizations/current/invitations", json={"email": "x@knowledgesphere.com"}, headers=user)
    assert denied.status_code == 403


def test_revoked_invitation_cannot_be_used(client):
    admin = _org_admin(client, "admin.revoke@knowledgesphere.com", "Revoke Org")
    invitation = client.post("/api/v1/organizations/current/invitations", json={"email": "revoked@knowledgesphere.com"}, headers=admin).json()
    token = invitation["invite_url"].rsplit("/", 1)[-1]

    assert client.delete(f"/api/v1/organizations/current/invitations/{invitation['id']}", headers=admin).status_code == 204
    assert _register(client, "revoked@knowledgesphere.com", invite_token=token).status_code == 410
    assert client.get("/api/v1/organizations/current/invitations", headers=admin).json() == []


def test_last_admin_cannot_leave(client):
    admin = _org_admin(client, "admin.leave@knowledgesphere.com", "Leave Org")
    assert client.post("/api/v1/organizations/current/leave", headers=admin).status_code == 409


# ------------------------------------------------------------------ roles

def _join(client, admin, email, role="USER"):
    """Invite ``email`` (as ``admin``), register them, return their headers and id."""
    invitation = client.post("/api/v1/organizations/current/invitations", json={"email": email, "role": role}, headers=admin)
    assert invitation.status_code == 201, invitation.text
    joined = _register(client, email, invite_token=invitation.json()["invite_url"].rsplit("/", 1)[-1])
    assert joined.status_code == 201
    return {"Authorization": f"Bearer {_login(client, email).json()['access_token']}"}, joined.json()["id"]


def test_registration_and_organization_creation_never_grant_admin(client):
    first = _headers(client, "very.first@knowledgesphere.com")
    assert client.get("/api/v1/auth/me", headers=first).json()["role"] == "USER"
    created = client.post("/api/v1/organizations/", json={"name": "No Auto Admin Org"}, headers=first)
    assert created.json()["my_role"] == "USER"
    assert client.get("/api/v1/admin/analytics", headers=first).status_code == 403
    assert client.put("/api/v1/users/by-email/role", json={"email": "very.first@knowledgesphere.com", "role": "ADMIN"}, headers=first).status_code == 403


def test_admin_changes_roles_by_id_and_email_and_everything_agrees(client):
    admin = _org_admin(client, "admin.roles@knowledgesphere.com", "Roles Org")
    member, member_id = _join(client, admin, "member.roles@knowledgesphere.com")

    # Any role to any role, by id.
    changed = client.put(f"/api/v1/users/{member_id}/role", json={"role": "MANAGER"}, headers=admin)
    assert changed.status_code == 200
    assert {"id": member_id, "previous_role": "USER", "role": "MANAGER", "changed": True}.items() <= changed.json().items()
    # The member's own session, the member list and the database all agree.
    assert client.get("/api/v1/auth/me", headers=member).json()["role"] == "MANAGER"
    listed = client.get("/api/v1/users/", params={"role": "MANAGER"}, headers=admin).json()["items"]
    assert [item["id"] for item in listed] == [member_id]
    db = AccountSession()
    try:
        assert db.get(User, member_id).role == "MANAGER"
    finally:
        db.close()

    # By email (any case), and lower-case role names.
    by_email = client.put("/api/v1/users/by-email/role", json={"email": "Member.Roles@KnowledgeSphere.com", "role": "admin"}, headers=admin)
    assert by_email.json()["previous_role"] == "MANAGER" and by_email.json()["role"] == "ADMIN"
    # Role-specific endpoints, by id and by email.
    assert client.post(f"/api/v1/users/{member_id}/make-user", headers=admin).json()["role"] == "USER"
    assert client.post("/api/v1/users/by-email/make-manager", json={"email": "member.roles@knowledgesphere.com"}, headers=admin).json()["role"] == "MANAGER"
    assert client.post(f"/api/v1/users/{member_id}/make-admin", headers=admin).json()["role"] == "ADMIN"
    assert client.post("/api/v1/users/by-email/make-user", json={"email": "member.roles@knowledgesphere.com"}, headers=admin).json()["role"] == "USER"
    # PATCH /users/{id} goes through the same rules.
    patched = client.patch(f"/api/v1/users/{member_id}", json={"role": "MANAGER"}, headers=admin)
    assert patched.json()["role"] == "MANAGER" and patched.json()["previous_role"] == "USER"
    # Setting the current role again changes nothing.
    same = client.put(f"/api/v1/users/{member_id}/role", json={"role": "MANAGER"}, headers=admin).json()
    assert same["changed"] is False

    db = AccountSession()
    try:
        from app.models.audit_log import AuditLog
        changes = [row.details for row in db.query(AuditLog).filter_by(action="role_changed").all() if row.details["target_user_id"] == member_id]
    finally:
        db.close()
    assert [(item["from"], item["to"]) for item in changes] == [
        ("USER", "MANAGER"), ("MANAGER", "ADMIN"), ("ADMIN", "USER"), ("USER", "MANAGER"),
        ("MANAGER", "ADMIN"), ("ADMIN", "USER"), ("USER", "MANAGER"),
    ]
    notifications = client.get("/api/v1/notifications/", headers=member).json()["items"]
    assert any(item["title"] == "Your role is now Manager" for item in notifications)

    roles = client.get("/api/v1/users/roles", headers=admin).json()
    assert roles["can_change_roles"] is True
    assert {item["role"]: item["members"] for item in roles["items"]} == {"ADMIN": 1, "MANAGER": 1, "USER": 0}


def test_only_admins_change_roles(client):
    admin = _org_admin(client, "admin.only@knowledgesphere.com", "Admin Only Org")
    manager, manager_id = _join(client, admin, "manager.only@knowledgesphere.com", role="MANAGER")
    user, user_id = _join(client, admin, "user.only@knowledgesphere.com")

    for headers in (manager, user):
        assert client.put(f"/api/v1/users/{user_id}/role", json={"role": "MANAGER"}, headers=headers).status_code == 403
        assert client.put("/api/v1/users/by-email/role", json={"email": "user.only@knowledgesphere.com", "role": "MANAGER"}, headers=headers).status_code == 403
        assert client.post(f"/api/v1/users/{user_id}/make-admin", headers=headers).status_code == 403
        assert client.post("/api/v1/users/by-email/make-manager", json={"email": "user.only@knowledgesphere.com"}, headers=headers).status_code == 403
    assert client.patch(f"/api/v1/users/{user_id}", json={"role": "MANAGER"}, headers=manager).status_code == 403
    assert client.post(f"/api/v1/users/{manager_id}/make-admin", headers=manager).status_code == 403  # not even themselves
    # Managers still invite, but only as plain users.
    assert client.post("/api/v1/organizations/current/invitations", json={"email": "m1@knowledgesphere.com", "role": "MANAGER"}, headers=manager).status_code == 403
    assert client.post("/api/v1/organizations/current/invitations", json={"email": "m2@knowledgesphere.com"}, headers=manager).status_code == 201
    assert client.get("/api/v1/users/roles", headers=manager).json()["can_change_roles"] is False
    db = AccountSession()
    try:
        assert db.get(User, user_id).role == "USER"
    finally:
        db.close()


def test_role_changes_keep_an_admin_and_stay_inside_the_organization(client):
    admin = _org_admin(client, "admin.keep@knowledgesphere.com", "Keep Org")
    admin_id = client.get("/api/v1/auth/me", headers=admin).json()["id"]
    _, member_id = _join(client, admin, "member.keep@knowledgesphere.com")

    assert client.post(f"/api/v1/users/{admin_id}/make-user", headers=admin).status_code == 409
    assert client.post(f"/api/v1/users/{member_id}/make-admin", headers=admin).status_code == 200
    # With a second administrator, stepping down is allowed.
    assert client.post(f"/api/v1/users/{admin_id}/make-manager", headers=admin).json()["role"] == "MANAGER"
    assert client.post(f"/api/v1/users/{member_id}/make-user", headers=admin).status_code == 403  # no longer an admin

    other_admin = _org_admin(client, "admin.other@knowledgesphere.com", "Other Org")
    _headers(client, "loner@knowledgesphere.com")  # registered, in no organization
    for email in ("member.keep@knowledgesphere.com", "loner@knowledgesphere.com", "nobody@knowledgesphere.com"):
        response = client.put("/api/v1/users/by-email/role", json={"email": email, "role": "MANAGER"}, headers=other_admin)
        assert response.status_code == 404
    assert client.put(f"/api/v1/users/{member_id}/role", json={"role": "USER"}, headers=other_admin).status_code == 404
    assert client.put(f"/api/v1/users/{member_id}/role", json={"role": "OWNER"}, headers=other_admin).status_code == 422


def test_create_admin_script_appoints_the_first_admin(client, monkeypatch, capsys):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("create_admin", Path(__file__).resolve().parents[2] / "scripts" / "create_admin.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setattr(script, "SessionLocal", AccountSession)  # never the real database

    founder = _headers(client, "script.founder@knowledgesphere.com")
    assert script.main(["--email", "script.founder@knowledgesphere.com"]) == 1  # no organization yet
    assert "organization" in capsys.readouterr().err
    client.post("/api/v1/organizations/", json={"name": "Founder Org"}, headers=founder)

    assert script.main(["--email", "Script.Founder@knowledgesphere.com"]) == 0
    assert "USER -> ADMIN" in capsys.readouterr().out
    assert client.get("/api/v1/auth/me", headers=founder).json()["role"] == "ADMIN"
    assert script.main(["--email", "script.founder@knowledgesphere.com"]) == 0
    assert "already ADMIN" in capsys.readouterr().out
    assert script.main(["--email", "script.founder@knowledgesphere.com", "--role", "user"]) == 1  # last admin
    assert script.main(["--email", "missing@knowledgesphere.com"]) == 1


# --------------------------------------------------------- notifications

def test_notification_preferences_are_saved_and_respected(client, monkeypatch):
    headers = _headers(client, "prefs@knowledgesphere.com")
    catalog = client.get("/api/v1/notifications/preferences", headers=headers).json()["items"]
    security = next(item for item in catalog if item["type"] == "security")
    assert security["in_app_locked"] is True

    saved = client.put("/api/v1/notifications/preferences", json={"preferences": {
        "document_processed": {"in_app": False},
        "security": {"in_app": False, "email": False},
    }}, headers=headers).json()["items"]
    by_type = {item["type"]: item for item in saved}
    assert by_type["document_processed"]["in_app"] is False
    assert by_type["security"]["in_app"] is True  # cannot be turned off
    assert by_type["security"]["email"] is False

    assert client.put("/api/v1/notifications/preferences", json={"preferences": {"nope": {"email": True}}}, headers=headers).status_code == 422

    email_service.outbox.clear()
    client.post("/api/v1/auth/me/password", json={"current_password": PASSWORD, "new_password": "Changed-12"}, headers=headers)
    assert not email_service.outbox  # email turned off
    listing = client.get("/api/v1/notifications/", headers=headers).json()
    assert listing["unread_count"] == 1

    notification_id = listing["items"][0]["id"]
    assert client.post(f"/api/v1/notifications/{notification_id}/read", headers=headers).json()["unread_count"] == 0
    assert client.get("/api/v1/notifications/?unread_only=true", headers=headers).json()["items"] == []


def test_admin_sees_accounts_outside_the_organization_and_invites_them(client, monkeypatch):
    admin = _org_admin(client, "unassigned-admin@example.com", "Unassigned Org")
    _headers(client, "solo-signup@example.com")  # signs up on their own: no organization

    listed = client.get("/api/v1/users/", headers=admin).json()
    assert [item["email"] for item in listed["items"]] == ["unassigned-admin@example.com"]
    analytics = client.get("/api/v1/admin/analytics", headers=admin).json()
    assert analytics["users"] == 1
    assert analytics["unassigned_users"] >= 1

    unassigned = client.get("/api/v1/users/unassigned", headers=admin)
    assert unassigned.status_code == 200
    row = next(item for item in unassigned.json()["items"] if item["email"] == "solo-signup@example.com")
    assert row["invited"] is False
    assert all(item["email"] != "unassigned-admin@example.com" for item in unassigned.json()["items"])

    assert client.post("/api/v1/organizations/current/invitations", json={"email": "solo-signup@example.com"}, headers=admin).status_code == 201
    row = next(item for item in client.get("/api/v1/users/unassigned", headers=admin).json()["items"] if item["email"] == "solo-signup@example.com")
    assert row["invited"] is True

    # Accepting moves them into the members list and the count.
    token = _token_from_last_email("invite")
    solo = {"Authorization": f"Bearer {_login(client, 'solo-signup@example.com').json()['access_token']}"}
    assert client.post(f"/api/v1/organizations/invitations/{token}/accept", headers=solo).status_code == 200
    assert client.get("/api/v1/admin/analytics", headers=admin).json()["users"] == 2
    emails = {item["email"] for item in client.get("/api/v1/users/unassigned", headers=admin).json()["items"]}
    assert "solo-signup@example.com" not in emails

    # Other members don't see them, and the server setting turns the list off.
    assert client.get("/api/v1/users/unassigned", headers=solo).status_code == 403
    monkeypatch.setattr(config.settings, "admins_see_unassigned_accounts", False)
    assert client.get("/api/v1/users/unassigned", headers=admin).status_code == 403
    assert client.get("/api/v1/admin/analytics", headers=admin).json()["unassigned_users"] is None


def test_analytics_includes_scoped_document_and_member_details(client):
    headers = _org_admin(client, "analytics-detail-admin@example.com", "Analytics Detail Org")
    db = AccountSession()
    try:
        admin = db.query(User).filter_by(email="analytics-detail-admin@example.com").one()
        inactive_member = User(
            email="analytics-detail-inactive@example.com",
            full_name="Inactive Member",
            hashed_password="unused",
            organization_id=admin.organization_id,
            role="USER",
            is_active=False,
        )
        personal_user = User(
            email="analytics-detail-personal@example.com",
            full_name="Personal User",
            hashed_password="unused",
        )
        db.add_all([inactive_member, personal_user])
        db.flush()
        db.add_all([
            Document(
                owner_id=admin.id, organization_id=admin.organization_id, filename="ready.txt",
                storage_path="ready.txt", status="completed", size_bytes=1024,
            ),
            Document(
                owner_id=admin.id, organization_id=admin.organization_id, filename="failed.txt",
                storage_path="failed.txt", status="failed", size_bytes=512,
            ),
            Document(
                owner_id=admin.id, organization_id=admin.organization_id, filename="deleted.txt",
                storage_path="deleted.txt", status="completed", size_bytes=4096, is_deleted=True,
            ),
            Document(
                owner_id=personal_user.id, organization_id=None, filename="personal.txt",
                storage_path="personal.txt", status="completed", size_bytes=8192,
            ),
        ])
        organization = db.get(Organization, admin.organization_id)
        db.commit()
        organization_name = organization.name
    finally:
        db.close()

    response = client.get("/api/v1/admin/analytics", headers=headers)
    assert response.status_code == 200
    analytics = response.json()
    assert analytics["organization_name"] == organization_name
    assert analytics["organization_active"] is True
    assert analytics["users"] == 2
    assert analytics["active_users"] == 1
    assert analytics["inactive_users"] == 1
    assert analytics["documents"] == 2
    assert analytics["document_statuses"] == {"completed": 1, "failed": 1}
    assert analytics["storage_bytes"] == 1536


def test_admin_without_an_organization_sees_only_their_own_numbers(client):
    _headers(client, "personal-other@example.com")
    headers = _headers(client, "personal-admin@example.com")
    db = AccountSession()
    try:
        user = db.query(User).filter_by(email="personal-admin@example.com").one()
        user.role = "ADMIN"
        db.commit()
    finally:
        db.close()
    analytics = client.get("/api/v1/admin/analytics", headers=headers).json()
    assert analytics["organization_id"] is None
    assert analytics["users"] == 1  # not every account without an organization
    audit = client.get("/api/v1/admin/audit", headers=headers).json()
    own_id = client.get("/api/v1/users/me", headers=headers).json()["id"]
    assert audit and all(item["user_id"] == own_id for item in audit)
