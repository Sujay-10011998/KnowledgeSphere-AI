"""Collaboration: shared chats, comments with @mentions, flagged answers, FAQ answers, saved searches."""
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (registers all tables)
from app.core.database import Base, get_db
from app.main import app as fastapi_app
from app.models.chat import ChatMessage, ChatSession
from app.models.collaboration import FaqEntry
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.notification import Notification
from app.models.user import User
from app.models.workspace import Workspace
from app.services import faq_service, role_service, saved_search_alerts

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(bind=engine)
CollabSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
PASSWORD = "Secure123"


class TopicEmbeddingService:
    model_name = "faq-topic-model"

    def embed(self, texts):
        return [[
            1.0 if ("vpn" in text.lower() or "remote access" in text.lower()) else 0.0,
            1.0 if "leave" in text.lower() or "holiday" in text.lower() else 0.0,
            0.05,
        ] for text in texts]


class BrokenEmbeddingService:
    model_name = "broken"

    def embed(self, texts):
        raise RuntimeError("no embeddings here")


@pytest.fixture
def client(monkeypatch):
    def override_db():
        db = CollabSession()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(faq_service, "EmbeddingService", TopicEmbeddingService)
    previous = fastapi_app.dependency_overrides.get(get_db)
    fastapi_app.dependency_overrides[get_db] = override_db
    yield TestClient(fastapi_app)
    if previous is None:
        fastapi_app.dependency_overrides.pop(get_db, None)
    else:
        fastapi_app.dependency_overrides[get_db] = previous


def _headers(client, email, name=None):
    client.post("/api/v1/auth/register", json={"email": email, "full_name": name or email.split("@")[0], "password": PASSWORD})
    token = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _user(email) -> User:
    with CollabSession() as db:
        return db.scalar(select(User).where(User.email == email))


def _team(client, prefix):
    """An administrator, a member of the same organization, and an outsider in another one."""
    admin = _headers(client, f"{prefix}.admin@example.com", "Ada Admin")
    assert client.post("/api/v1/organizations/", json={"name": f"{prefix} Corp"}, headers=admin).status_code == 201
    member = _headers(client, f"{prefix}.member@example.com", "Bob Member")
    outsider = _headers(client, f"{prefix}.outsider@example.com", "Olga Outsider")
    assert client.post("/api/v1/organizations/", json={"name": f"{prefix} Other"}, headers=outsider).status_code == 201
    with CollabSession() as db:
        admin_user = db.scalar(select(User).where(User.email == f"{prefix}.admin@example.com"))
        role_service.change_role(db, None, admin_user, "ADMIN", source="cli")
        member_user = db.scalar(select(User).where(User.email == f"{prefix}.member@example.com"))
        member_user.organization_id = admin_user.organization_id
        db.commit()
        ids = SimpleNamespace(admin=admin_user.id, member=member_user.id, org=admin_user.organization_id,
                              outsider=_user(f"{prefix}.outsider@example.com").id)
    return SimpleNamespace(admin=admin, member=member, outsider=outsider, ids=ids)


def _documents_and_chat(owner_id, org_id, prefix):
    """A public document, one in a workspace nobody else is in, and the owner's chat citing both."""
    with CollabSession() as db:
        workspace = Workspace(organization_id=org_id, name=f"{prefix} Private", slug=f"{prefix}-private")
        db.add(workspace)
        db.flush()
        public = Document(owner_id=owner_id, organization_id=org_id, filename="Leave Policy.pdf", storage_path="x",
                          status="completed", extracted_text="Employees get 24 days of annual leave.")
        private = Document(owner_id=owner_id, organization_id=org_id, workspace_id=workspace.id, filename="Salaries.xlsx",
                           storage_path="y", status="completed", extracted_text="Salary bands")
        db.add_all([public, private])
        db.flush()
        session = ChatSession(user_id=owner_id, organization_id=org_id, title="Leave questions")
        db.add(session)
        db.flush()
        question = ChatMessage(session_id=session.id, role="user", content="How many leave days do I get?",
                               citation_metadata={"attachments": [{"document_id": private.id, "filename": "Salaries.xlsx"}]})
        db.add(question)
        db.flush()
        answer = ChatMessage(session_id=session.id, role="assistant", content="You get 24 days [1]. Bands are in [2].",
                             citation_metadata={
                                 "citations": [{"document_id": public.id, "filename": "Leave Policy.pdf", "page_number": 1},
                                               {"document_id": private.id, "filename": "Salaries.xlsx", "page_number": None}],
                                 "sources": [
                                     {"index": 1, "document_id": public.id, "filename": "Leave Policy.pdf", "page_number": 1,
                                      "chunk_index": 0, "excerpt": "Employees get 24 days of annual leave.", "relevance": "high", "cited": True},
                                     {"index": 2, "document_id": private.id, "filename": "Salaries.xlsx", "page_number": None,
                                      "chunk_index": 0, "excerpt": "Salary bands", "relevance": "low", "cited": True},
                                 ],
                                 "confidence": "high",
                             })
        db.add(answer)
        db.commit()
        return SimpleNamespace(public=public.id, private=private.id, session=session.id, question=question.id, answer=answer.id)


def _notifications(user_id, kind):
    with CollabSession() as db:
        return list(db.scalars(select(Notification).where(Notification.user_id == user_id, Notification.type == kind)).all())


# ------------------------------------------------------------ shared chats

def test_shared_chat_is_read_only_for_the_organization_and_hides_unreadable_sources(client):
    team = _team(client, "share")
    chat = _documents_and_chat(team.ids.admin, team.ids.org, "share")

    assert client.get(f"/api/v1/shared-chats/sessions/{chat.session}", headers=team.admin).json()["token"] is None
    assert client.post(f"/api/v1/shared-chats/{chat.session}", headers=team.member).status_code == 404  # not theirs
    created = client.post(f"/api/v1/shared-chats/{chat.session}", headers=team.admin).json()
    token = created["token"]
    assert created["path"] == f"/shared/{token}"
    assert client.post(f"/api/v1/shared-chats/{chat.session}", headers=team.admin).json()["token"] == token  # idempotent

    shared = client.get(f"/api/v1/shared-chats/{token}", headers=team.member)
    assert shared.status_code == 200
    body = shared.json()
    assert body["title"] == "Leave questions" and body["owner"]["name"] == "Ada Admin" and body["is_owner"] is False
    answer = body["messages"][1]
    readable = {item["filename"]: item["readable"] for item in answer["citations"]["sources"]}
    assert readable == {"Leave Policy.pdf": True, "Salaries.xlsx": False}
    assert answer["citations"]["sources"][1]["excerpt"] == "Salary bands"  # kept: the owner chose to share it
    assert body["messages"][0]["citations"]["attachments"][0]["readable"] is False
    # The owner (an administrator) can read both.
    owner_view = client.get(f"/api/v1/shared-chats/{token}", headers=team.admin).json()
    assert all(item["readable"] for item in owner_view["messages"][1]["citations"]["sources"])

    assert client.get(f"/api/v1/shared-chats/{token}", headers=team.outsider).status_code == 404
    assert client.get(f"/api/v1/shared-chats/{token}").status_code == 401

    assert client.delete(f"/api/v1/shared-chats/{chat.session}", headers=team.admin).status_code == 204
    assert client.get(f"/api/v1/shared-chats/{token}", headers=team.member).status_code == 404


# ---------------------------------------------------------------- comments

def test_document_comments_with_mentions_notify_colleagues_only(client):
    team = _team(client, "comment")
    chat = _documents_and_chat(team.ids.admin, team.ids.org, "comment")

    mentionable = client.get("/api/v1/comments/mentionable?q=bob", headers=team.admin).json()
    assert [item["id"] for item in mentionable] == [team.ids.member]
    assert client.get("/api/v1/comments/mentionable?q=olga", headers=team.admin).json() == []

    body = f"@[Bob Member](user:{team.ids.member}) please check, also @[Olga](user:{team.ids.outsider})"
    created = client.post("/api/v1/comments/", json={"target_type": "document", "target_id": chat.public, "body": body},
                          headers=team.admin)
    assert created.status_code == 201
    comment = created.json()
    assert [item["id"] for item in comment["mentions"]] == [team.ids.member]  # outsider dropped
    mentions = _notifications(team.ids.member, "mention")
    assert len(mentions) == 1 and mentions[0].link == f"/documents/{chat.public}"
    assert "@Bob Member" in mentions[0].body
    assert _notifications(team.ids.outsider, "mention") == []

    listed = client.get(f"/api/v1/comments/?target_type=document&target_id={chat.public}", headers=team.member).json()
    assert len(listed) == 1 and listed[0]["can_edit"] is False and listed[0]["can_delete"] is False
    # A document the member can't read: 404, also for comments.
    assert client.get(f"/api/v1/comments/?target_type=document&target_id={chat.private}", headers=team.member).status_code == 404
    assert client.get(f"/api/v1/comments/?target_type=document&target_id={chat.public}", headers=team.outsider).status_code == 404

    # Only the author edits; editing doesn't notify again for an existing mention.
    assert client.patch(f"/api/v1/comments/{comment['id']}", json={"body": "nope"}, headers=team.member).status_code == 404
    edited = client.patch(f"/api/v1/comments/{comment['id']}", json={"body": body + " (edited)"}, headers=team.admin).json()
    assert edited["updated_at"] is not None
    assert len(_notifications(team.ids.member, "mention")) == 1

    own = client.post("/api/v1/comments/", json={"target_type": "document", "target_id": chat.public, "body": "Looks right",
                                                  "mentions": [team.ids.admin]}, headers=team.member).json()
    assert len(_notifications(team.ids.admin, "mention")) == 1  # via the explicit mentions field
    # Administrators may delete anyone's comment; members only their own.
    assert client.delete(f"/api/v1/comments/{comment['id']}", headers=team.member).status_code == 404
    assert client.delete(f"/api/v1/comments/{own['id']}", headers=team.admin).status_code == 204
    assert client.delete(f"/api/v1/comments/{comment['id']}", headers=team.admin).status_code == 204


def test_answer_comments_need_the_chat_or_its_share_link(client):
    team = _team(client, "answercomment")
    chat = _documents_and_chat(team.ids.admin, team.ids.org, "answercomment")
    payload = {"target_type": "message", "target_id": chat.answer, "body": f"@[Bob](user:{team.ids.member}) see this"}

    # Not shared yet: the member can't see it, the owner can't mention anyone.
    assert client.post("/api/v1/comments/", json=payload, headers=team.member).status_code == 404
    assert client.post("/api/v1/comments/", json=payload, headers=team.admin).status_code == 400
    assert client.post("/api/v1/comments/", json={**payload, "body": "Note to self"}, headers=team.admin).status_code == 201

    token = client.post(f"/api/v1/shared-chats/{chat.session}", headers=team.admin).json()["token"]
    assert client.post("/api/v1/comments/", json=payload, headers=team.admin).status_code == 201
    notification = _notifications(team.ids.member, "mention")[-1]
    assert notification.link == f"/shared/{token}#message-{chat.answer}"
    reply = client.post("/api/v1/comments/", json={"target_type": "message", "target_id": chat.answer, "body": "Thanks!",
                                                   "share_token": token}, headers=team.member)
    assert reply.status_code == 201
    assert client.post("/api/v1/comments/", json={**payload, "share_token": "wrong"}, headers=team.member).status_code == 404
    assert client.get(f"/api/v1/comments/?target_type=message&target_id={chat.answer}", headers=team.outsider).status_code == 404
    assert len(client.get(f"/api/v1/comments/?target_type=message&target_id={chat.answer}&share_token={token}",
                          headers=team.member).json()) == 3


# ----------------------------------------------------------------- reviews

def test_flagged_answers_reach_the_admin_queue_and_the_reporter_hears_back(client):
    team = _team(client, "flag")
    chat = _documents_and_chat(team.ids.member, team.ids.org, "flag")  # the member asked

    assert client.post("/api/v1/reviews/flags", json={"message_id": chat.question, "reason": "x"}, headers=team.member).status_code == 422
    assert client.post("/api/v1/reviews/flags", json={"message_id": chat.answer}, headers=team.outsider).status_code == 404
    created = client.post("/api/v1/reviews/flags", json={"message_id": chat.answer, "reason": "It's 25 days now"}, headers=team.member)
    assert created.status_code == 201
    flag = created.json()
    assert flag["status"] == "open" and flag["message"]["question"] == "How many leave days do I get?"
    again = client.post("/api/v1/reviews/flags", json={"message_id": chat.answer, "reason": "again"}, headers=team.member)
    assert again.status_code == 200 and again.json()["id"] == flag["id"]
    alerts = _notifications(team.ids.admin, "answer_flagged")
    assert len(alerts) == 1 and alerts[0].link == f"/admin/reviews?flag={flag['id']}"

    queue = client.get("/api/v1/reviews/flags?status=open", headers=team.admin).json()
    assert queue["is_admin_view"] is True and queue["counts"]["open"] == 1
    item = queue["items"][0]
    assert item["reason"] == "It's 25 days now" and item["reporter"]["name"] == "Bob Member"
    assert item["message"]["answer"].startswith("You get 24 days")
    assert {source["filename"] for source in item["message"]["sources"]} == {"Leave Policy.pdf", "Salaries.xlsx"}
    assert client.get("/api/v1/reviews/flags", headers=team.outsider).json()["items"] == []
    own = client.get("/api/v1/reviews/flags", headers=team.member).json()
    assert own["is_admin_view"] is False and len(own["items"]) == 1

    assert client.patch(f"/api/v1/reviews/flags/{flag['id']}", json={"status": "resolved"}, headers=team.member).status_code == 403
    resolved = client.patch(f"/api/v1/reviews/flags/{flag['id']}", json={"status": "resolved", "note": "Policy updated, FAQ pinned"},
                            headers=team.admin).json()
    assert resolved["status"] == "resolved" and resolved["resolved_by"]["id"] == team.ids.admin
    told = _notifications(team.ids.member, "flag_reviewed")
    assert len(told) == 1 and told[0].body == "Policy updated, FAQ pinned"
    assert client.get("/api/v1/reviews/flags?status=open", headers=team.admin).json()["items"] == []


def test_a_viewer_of_a_shared_chat_can_flag_it(client):
    team = _team(client, "sharedflag")
    chat = _documents_and_chat(team.ids.admin, team.ids.org, "sharedflag")
    assert client.post("/api/v1/reviews/flags", json={"message_id": chat.answer}, headers=team.member).status_code == 404
    token = client.post(f"/api/v1/shared-chats/{chat.session}", headers=team.admin).json()["token"]
    response = client.post("/api/v1/reviews/flags", json={"message_id": chat.answer, "reason": "Outdated", "share_token": token},
                           headers=team.member)
    assert response.status_code == 201
    assert response.json()["message"]["sources"][1]["readable"] is False  # the reporter can't open Salaries.xlsx


# --------------------------------------------------------------------- FAQ

def test_pinned_answers_are_found_by_meaning_or_exact_text(client, monkeypatch):
    team = _team(client, "faq")
    chat = _documents_and_chat(team.ids.member, team.ids.org, "faq")

    # A plain member can't approve answers organization-wide.
    assert client.post("/api/v1/faq/", json={"message_id": chat.answer}, headers=team.member).status_code == 403
    # The administrator pins it from the review queue with a corrected answer.
    pinned = client.post("/api/v1/faq/", json={"message_id": chat.answer, "answer": "You get 25 days of annual leave."},
                         headers=team.admin)
    assert pinned.status_code == 201
    entry = pinned.json()
    assert entry["question"] == "How many leave days do I get?" and entry["has_embedding"] is True
    assert [source["filename"] for source in entry["sources"]] == ["Leave Policy.pdf", "Salaries.xlsx"]

    with CollabSession() as db:
        member = db.get(User, team.ids.member)
        match = faq_service.find_approved_answer(db, member, "how much holiday leave is there", None)
        assert match is not None and match.answer == "You get 25 days of annual leave."
        db.commit()
        assert faq_service.find_approved_answer(db, member, "How do I connect to the VPN?", None) is None
        outsider = db.get(User, team.ids.outsider)
        assert faq_service.find_approved_answer(db, outsider, "how much holiday leave is there", None) is None
        # Without embeddings, only the exact question (ignoring case and punctuation) matches.
        monkeypatch.setattr(faq_service, "EmbeddingService", BrokenEmbeddingService)
        assert faq_service.find_approved_answer(db, member, "how much holiday leave is there", None) is None
        assert faq_service.find_approved_answer(db, member, "how many LEAVE days do I get", None) is not None
        db.commit()
        assert db.get(FaqEntry, entry["id"]).use_count == 2

    listed = client.get("/api/v1/faq/", headers=team.member).json()
    assert len(listed) == 1 and listed[0]["can_manage"] is False and listed[0]["use_count"] == 2
    assert client.get("/api/v1/faq/", headers=team.outsider).json() == []
    assert client.patch(f"/api/v1/faq/{entry['id']}", json={"is_active": False}, headers=team.member).status_code == 403
    assert client.patch(f"/api/v1/faq/{entry['id']}", json={"is_active": False}, headers=team.admin).json()["is_active"] is False
    with CollabSession() as db:
        assert faq_service.find_approved_answer(db, db.get(User, team.ids.member), "how many leave days do i get", None) is None
    assert client.delete(f"/api/v1/faq/{entry['id']}", headers=team.admin).status_code == 204
    assert client.get("/api/v1/faq/", headers=team.admin).json() == []


def test_knowledge_base_owner_pins_answers_to_their_knowledge_base(client, monkeypatch):
    monkeypatch.setattr(faq_service, "EmbeddingService", BrokenEmbeddingService)
    team = _team(client, "kbfaq")
    chat = _documents_and_chat(team.ids.member, team.ids.org, "kbfaq")
    with CollabSession() as db:
        from app.models.knowledge_base import KnowledgeBase

        kb = KnowledgeBase(organization_id=team.ids.org, created_by=team.ids.member, name="HR", slug="hr", description="")
        other = KnowledgeBase(organization_id=team.ids.org, created_by=team.ids.admin, name="IT", slug="it", description="")
        db.add_all([kb, other])
        db.commit()
        kb_id, other_id = kb.id, other.id

    pinned = client.post("/api/v1/faq/", json={"message_id": chat.answer, "knowledge_base_id": kb_id}, headers=team.member)
    assert pinned.status_code == 201 and pinned.json()["has_embedding"] is False
    assert pinned.json()["knowledge_base_name"] == "HR" and pinned.json()["can_manage"] is True
    with CollabSession() as db:
        member = db.get(User, team.ids.member)
        assert faq_service.find_approved_answer(db, member, "How many leave days do I get?", kb_id) is not None
        assert faq_service.find_approved_answer(db, member, "How many leave days do I get?", other_id) is None
    edited = client.patch(f"/api/v1/faq/{pinned.json()['id']}", json={"question": "Annual leave days?"}, headers=team.member).json()
    assert edited["question"] == "Annual leave days?"


# ---------------------------------------------------------- saved searches

def test_saved_searches_crud_and_alerts_once_per_document(client, monkeypatch):
    team = _team(client, "saved")
    headers = team.member
    assert client.post("/api/v1/saved-searches/", json={"name": "Empty"}, headers=headers).status_code == 422
    created = client.post("/api/v1/saved-searches/", json={
        "name": "Leave policies", "query": "annual leave", "alert": True,
        "filters": {"file_types": [".PDF"], "categories": [], "knowledge_base_id": None},
    }, headers=headers)
    assert created.status_code == 201
    search = created.json()
    assert search["filters"] == {"file_types": [".PDF"]}
    assert client.post("/api/v1/saved-searches/", json={"name": "leave policies", "query": "x"}, headers=headers).status_code == 409
    other = client.post("/api/v1/saved-searches/", json={"name": "Docker", "query": "docker containers", "alert": True}, headers=headers).json()
    quiet = client.post("/api/v1/saved-searches/", json={"name": "Quiet", "query": "annual leave", "alert": False}, headers=headers).json()
    assert [item["name"] for item in client.get("/api/v1/saved-searches/", headers=headers).json()] == ["Docker", "Leave policies", "Quiet"]
    assert client.patch(f"/api/v1/saved-searches/{search['id']}", json={"name": "Hijack"}, headers=team.admin).status_code == 404
    assert client.patch(f"/api/v1/saved-searches/{quiet['id']}", json={"alert": False, "name": "Still quiet"}, headers=headers).json()["name"] == "Still quiet"
    # The outsider's alert must never see the organization's documents.
    client.post("/api/v1/saved-searches/", json={"name": "Spy", "query": "annual leave", "alert": True}, headers=team.outsider)

    with CollabSession() as db:
        document = Document(owner_id=team.ids.admin, organization_id=team.ids.org, filename="Leave 2027.pdf", storage_path="z",
                            status="completed", extracted_text="")
        spreadsheet = Document(owner_id=team.ids.admin, organization_id=team.ids.org, filename="Leave.xlsx", storage_path="w",
                               status="completed", extracted_text="Annual leave balances")
        db.add_all([document, spreadsheet])
        db.flush()
        db.add(DocumentChunk(document_id=document.id, chunk_index=0, chunk_text="Every employee gets annual leaves of 25 days.",
                             stable_chunk_id="saved-0"))
        db.commit()
        document_id, spreadsheet_id = document.id, spreadsheet.id

    monkeypatch.setattr("app.core.database.SessionLocal", CollabSession)
    saved_search_alerts.check_new_document(document_id)
    saved_search_alerts.check_new_document(document_id)  # reprocessed: no second alert
    saved_search_alerts.check_new_document(spreadsheet_id)  # filtered out: not a PDF
    saved_search_alerts.check_new_document(999_999)  # missing: no error

    alerts = _notifications(team.ids.member, "saved_search_match")
    assert len(alerts) == 1
    assert alerts[0].link == f"/documents/{document_id}" and alerts[0].data["saved_search_id"] == search["id"]
    assert _notifications(team.ids.outsider, "saved_search_match") == []
    assert client.get("/api/v1/saved-searches/", headers=headers).json()[1]["last_alerted_at"] is not None
    assert other["id"]  # the docker search did not match

    assert client.delete(f"/api/v1/saved-searches/{search['id']}", headers=headers).status_code == 204
    assert client.delete(f"/api/v1/saved-searches/{search['id']}", headers=headers).status_code == 404


def test_saved_search_matching_rules():
    tokens = set(saved_search_alerts.tokenize("Docker containers run images; compose files"))
    assert saved_search_alerts.matches_query("docker container", tokens)
    assert not saved_search_alerts.matches_query("docker kubernetes", tokens)
    assert saved_search_alerts.matches_query("", tokens)
    assert saved_search_alerts.matches_query("docker containers images compose kubernetes", tokens)  # 4 of 5


def test_faq_embedding_is_stored_as_json():
    stored = faq_service.embed_question("Where is the VPN guide?", TopicEmbeddingService())
    data = json.loads(stored)
    assert data["model"] == "faq-topic-model" and data["vector"][0] == 1.0
    assert faq_service.embed_question("x", BrokenEmbeddingService()) is None
    assert faq_service.normalize_question("  What's the   VPN?! ") == "whats the vpn"


def test_saved_search_tag_filter_is_any_of_and_case_insensitive():
    owner = SimpleNamespace(id=1, organization_id=None, role="USER")
    with CollabSession() as db:
        document = Document(owner_id=1, filename="Handbook.pdf", storage_path="t", status="completed",
                            tags=["HR", "Policies"], category="hr")
        db.add(document)
        db.flush()
        assert saved_search_alerts.passes_filters(db, owner, document, {"tags": ["finance", "hr"]})
        assert not saved_search_alerts.passes_filters(db, owner, document, {"tags": ["finance"]})
        assert saved_search_alerts.passes_filters(db, owner, document, {"file_types": ["pdf"], "categories": ["HR"]})
        assert not saved_search_alerts.passes_filters(db, owner, document, {"file_types": ["docx"]})
        db.rollback()
