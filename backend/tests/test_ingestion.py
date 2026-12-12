"""Getting documents in: URL import (with SSRF protection), audio/video transcription,
media playback links, same-name uploads as versions, comparing versions, automatic
tags/categories and near-duplicate detection. All network calls are mocked."""
import io
import json
from pathlib import Path
from unittest.mock import patch
import wave

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (registers all tables)
from app.core.config import settings
from app.core.database import Base, get_db
from app.document_processing.chunking.text_chunker import split_text
from app.document_processing.extractors import media_extractor
from app.document_processing.extractors.media_extractor import Segment, TranscriptionError, format_transcript, transcribe_file
from app.document_processing.pipeline.processing_pipeline import DocumentProcessingPipeline
from app.main import app as fastapi_app
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.llm_usage import LLMUsage
from app.models.processing_job import ProcessingJob
from app.services import document_enrichment, url_import
from app.services.document_enrichment import enrich_document, hamming, parse_enrichment, simhash
from app.services.url_import import UrlImportError

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(bind=engine)
TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)

MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 64


class FakeEmbeddingService:
    model_name = "ingestion-test-model"

    def embed(self, texts):
        return [[1.0, 0.0, 0.5] for _ in texts]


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
    client.post("/api/v1/auth/register", json={"email": email, "full_name": "Ingestion Tester", "password": "Secure123"})
    login = client.post("/api/v1/auth/login", json={"email": email, "password": "Secure123"})
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    return headers, client.get("/api/v1/auth/me", headers=headers).json()["id"]


def _upload(client, headers, name, content, content_type="application/octet-stream"):
    return client.post("/api/v1/documents/upload", files={"file": (name, content, content_type)}, headers=headers)


def _web(monkeypatch, routes, addresses=None):
    """Serve `routes` {url: httpx.Response or callable} for URL import; DNS answers `addresses`."""
    def handler(request):
        route = routes.get(str(request.url))
        if route is None:
            return httpx.Response(404)
        return route(request) if callable(route) else route

    resolved = addresses or {}
    monkeypatch.setattr(url_import, "resolve_host", lambda host, port: resolved.get(host, ["93.184.216.34"]))
    monkeypatch.setattr(url_import, "make_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))


# -------------------------------------------------------------- URL import

def test_a_web_page_is_imported_as_an_html_document(client, monkeypatch):
    headers, _ = _account(client, "url-import@knowledgesphere.com")
    html = "<html><head><title>Remote Work Policy</title></head><body><h1>Policy</h1><p>Work from anywhere.</p></body></html>"
    _web(monkeypatch, {
        "https://example.com/policy": httpx.Response(301, headers={"location": "/policies/remote"}),
        "https://example.com/policies/remote": httpx.Response(200, text=html, headers={"content-type": "text/html; charset=utf-8"}),
    })
    response = client.post("/api/v1/connectors/import-url", json={"url": "https://example.com/policy"}, headers=headers)
    assert response.status_code == 201, response.text
    with TestSession() as db:
        document = db.get(Document, response.json()["id"])
        assert document.filename == "Remote Work Policy.html"
        assert document.source_type == "url" and document.source_url == "https://example.com/policies/remote"
        assert document.content_type == "text/html"
        assert Path(document.storage_path).read_text(encoding="utf-8") == html

    again = client.post("/api/v1/connectors/import-url", json={"url": "https://example.com/policies/remote"}, headers=headers)
    assert again.status_code == 409 and again.json()["code"] == "duplicate"
    detail = client.get(f"/api/v1/documents/{response.json()['id']}", headers=headers).json()
    assert detail["source_type"] == "url" and detail["source_url"].endswith("/policies/remote")


@pytest.mark.parametrize("url, addresses, message", [
    ("ftp://example.com/file", None, "Only http"),
    ("http://127.0.0.1:8002/api/v1/users", None, "local or internal"),
    ("http://localhost/admin", None, "local or internal"),
    ("http://[::1]/", None, "local or internal"),
    ("http://169.254.169.254/latest/meta-data/", None, "local or internal"),
    ("http://intranet.example.com/", {"intranet.example.com": ["10.0.0.5"]}, "local or internal"),
    ("http://mixed.example.com/", {"mixed.example.com": ["93.184.216.34", "192.168.1.1"]}, "local or internal"),
    ("http://user:pass@example.com/", None, "user name or password"),
])
def test_urls_on_internal_networks_are_refused(client, monkeypatch, url, addresses, message):
    headers, _ = _account(client, "ssrf@knowledgesphere.com")
    _web(monkeypatch, {}, addresses)
    response = client.post("/api/v1/connectors/import-url", json={"url": url}, headers=headers)
    assert response.status_code == 422 and message in response.json()["detail"]


def test_redirects_to_internal_addresses_and_oversized_pages_are_refused(client, monkeypatch):
    headers, _ = _account(client, "ssrf-redirect@knowledgesphere.com")
    monkeypatch.setattr(settings, "url_import_max_mb", 1)
    _web(monkeypatch, {
        "https://example.com/go": httpx.Response(302, headers={"location": "http://127.0.0.1/secret"}),
        "https://example.com/big": httpx.Response(200, content=b"<p>" + b"x" * (1024 * 1024 + 10), headers={"content-type": "text/html"}),
        "https://example.com/app.exe": httpx.Response(200, content=b"MZ", headers={"content-type": "application/x-msdownload"}),
    })
    redirect = client.post("/api/v1/connectors/import-url", json={"url": "https://example.com/go"}, headers=headers)
    assert redirect.status_code == 422 and "local or internal" in redirect.json()["detail"]
    big = client.post("/api/v1/connectors/import-url", json={"url": "https://example.com/big"}, headers=headers)
    assert big.status_code == 422 and "1 MB" in big.json()["detail"]
    binary = client.post("/api/v1/connectors/import-url", json={"url": "https://example.com/app.exe"}, headers=headers)
    assert binary.status_code == 422 and "can't be imported" in binary.json()["detail"]


def test_url_import_can_add_to_a_knowledge_base(client, monkeypatch):
    headers, _ = _account(client, "url-kb@knowledgesphere.com")
    base = client.post("/api/v1/knowledge-bases/", json={"name": "Web", "description": ""}, headers=headers).json()
    _web(monkeypatch, {"https://example.com/faq.pdf": httpx.Response(200, content=b"%PDF-1.4 test", headers={"content-type": "application/pdf"})})
    response = client.post("/api/v1/connectors/import-url", json={"url": "https://example.com/faq.pdf", "knowledge_base_id": base["id"]}, headers=headers)
    assert response.status_code == 201, response.text
    assert response.json()["filename"] == "faq.pdf"
    detail = client.get(f"/api/v1/knowledge-bases/{base['id']}", headers=headers).json()
    assert [item["filename"] for item in detail["documents"]] == ["faq.pdf"]
    with pytest.raises(UrlImportError):
        url_import.check_public_url("http://0.0.0.0/")


# ------------------------------------------------------- audio and video

def test_media_files_are_accepted_with_their_own_size_limit(client, monkeypatch):
    headers, _ = _account(client, "media-upload@knowledgesphere.com")
    response = _upload(client, headers, "standup.mp3", MP3)
    assert response.status_code == 201, response.text
    with TestSession() as db:
        assert db.get(Document, response.json()["id"]).content_type == "audio/mpeg"
    detail = client.get(f"/api/v1/documents/{response.json()['id']}", headers=headers).json()
    assert detail["media"] == "audio" and detail["file_type"] == "Audio"
    fake_video = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32
    assert _upload(client, headers, "demo.mov", fake_video).status_code == 201
    assert _upload(client, headers, "fake.mp3", b"not audio at all").status_code == 415
    monkeypatch.setattr(settings, "max_media_size_mb", 0)
    too_big = _upload(client, headers, "long.mp3", MP3)
    assert too_big.status_code == 413 and "0 MB" in too_big.json()["detail"]


def test_transcripts_have_minute_pages_and_timestamped_lines():
    text = format_transcript(
        [Segment(0.0, "Welcome everyone."), Segment(7.4, "Budget first."), Segment(195.2, "The deadline moves to March."), Segment(200, " ")],
        duration=3725, language="en",
    )
    assert text.splitlines()[:4] == ["[Page 1]", "Transcript · duration 01:02:05 · language en", "[00:00:00] Welcome everyone.", "[00:00:07] Budget first."]
    assert "[Page 4]\n[00:03:15] The deadline moves to March." in text
    chunks = split_text(text)
    assert [chunk.page_number for chunk in chunks] == [1, 4]
    assert chunks[1].text.startswith("[00:03:15]")


def test_transcription_calls_the_whisper_api_with_verbose_json(tmp_path, monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"text": "Hello. Bye.", "duration": 75.0, "language": "english", "segments": [
            {"start": 0.5, "end": 2.0, "text": " Hello."}, {"start": 61.0, "end": 62.0, "text": " Bye."},
        ]})

    monkeypatch.setattr(settings, "transcription_enabled", True)
    monkeypatch.setattr(settings, "openai_api_key", "test-key")
    monkeypatch.setattr(settings, "openai_base_url", "https://api.groq.test/openai/v1")
    monkeypatch.setattr(media_extractor, "http_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    path = tmp_path / "clip.mkv"
    path.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 100)
    monkeypatch.setattr(media_extractor, "_ffmpeg", lambda: None)
    text = transcribe_file(path)
    assert "[Page 1]" in text and "[00:00:00] Hello." in text and "[Page 2]\n[00:01:01] Bye." in text
    [request] = requests
    assert str(request.url) == "https://api.groq.test/openai/v1/audio/transcriptions"
    assert request.headers["authorization"] == "Bearer test-key"
    body = request.content
    assert b'name="response_format"\r\n\r\nverbose_json' in body
    assert f'name="model"\r\n\r\n{settings.transcription_model}'.encode() in body
    assert b'filename="clip.webm"' in body  # MKV is sent as WebM (same container family)


def test_large_wav_files_are_split_and_timestamps_continue(tmp_path, monkeypatch):
    offsets = []

    def handler(request):
        offsets.append(len(request.content))
        return httpx.Response(200, json={"segments": [{"start": 1.0, "text": f"part {len(offsets)}"}]})

    monkeypatch.setattr(settings, "transcription_enabled", True)
    monkeypatch.setattr(settings, "openai_api_key", "k")
    monkeypatch.setattr(media_extractor, "API_LIMIT_BYTES", 40_000)
    monkeypatch.setattr(media_extractor, "http_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(1000)  # 2000 bytes per second
        audio.writeframes(b"\x00\x00" * 50_000)  # 50 seconds, 100 KB
    path = tmp_path / "meeting.wav"
    path.write_bytes(buffer.getvalue())
    text = transcribe_file(path)
    assert len(offsets) == 3
    # Each piece holds 19.488 s of audio (40 KB limit), so the offsets are 0, 19.488 and 38.976 s.
    assert "[00:00:01] part 1" in text and "[00:00:20] part 2" in text and "[00:00:39] part 3" in text


def test_disabled_transcription_and_oversized_media_fail_with_a_clear_message(client, monkeypatch, tmp_path):
    headers, _ = _account(client, "media-disabled@knowledgesphere.com")
    document_id = _upload(client, headers, "call.mp3", MP3).json()["id"]
    with TestSession() as db, pytest.raises(TranscriptionError):
        DocumentProcessingPipeline(db=db).process(document_id)
    with TestSession() as db:
        assert db.get(Document, document_id).status == "failed"
        job = db.scalar(select(ProcessingJob).where(ProcessingJob.document_id == document_id))
        assert "transcription is turned off" in job.error
    status = client.get(f"/api/v1/documents/{document_id}/status", headers=headers).json()
    assert status["status"] == "failed" and "TRANSCRIPTION_ENABLED" in status["error"]

    monkeypatch.setattr(settings, "transcription_enabled", True)
    monkeypatch.setattr(settings, "openai_api_key", "k")
    monkeypatch.setattr(media_extractor, "API_LIMIT_BYTES", 10)
    monkeypatch.setattr(media_extractor, "_ffmpeg", lambda: None)
    path = tmp_path / "long.mp3"
    path.write_bytes(MP3)
    with pytest.raises(TranscriptionError, match="25 MB"):
        transcribe_file(path)


def test_media_is_streamed_with_a_signed_link_that_supports_seeking(client):
    headers, _ = _account(client, "media-stream@knowledgesphere.com")
    other_headers, _ = _account(client, "media-other@knowledgesphere.com")
    document_id = _upload(client, headers, "talk.mp3", MP3).json()["id"]
    link = client.get(f"/api/v1/documents/{document_id}/media-url", headers=headers)
    assert link.status_code == 200 and link.json()["kind"] == "audio"
    url = link.json()["url"]
    ranged = client.get(url, headers={"Range": "bytes=0-9"})
    assert ranged.status_code == 206 and ranged.content == MP3[:10]
    assert ranged.headers["content-type"] == "audio/mpeg"
    assert client.get(url.replace(f"/{document_id}/", f"/{document_id + 1}/")).status_code in {401, 404}
    assert client.get(url[:-3] + "abc").status_code == 401
    assert client.get(f"/api/v1/documents/{document_id}/media-url", headers=other_headers).status_code == 404
    text_id = _upload(client, headers, "notes.txt", b"plain text", "text/plain").json()["id"]
    assert client.get(f"/api/v1/documents/{text_id}/media-url", headers=headers).status_code == 415


# ------------------------------------------------------ versions and names

def test_same_name_check_offers_saving_as_a_new_version(client):
    headers, _ = _account(client, "same-name@knowledgesphere.com")
    other, _ = _account(client, "same-name-other@knowledgesphere.com")
    document_id = _upload(client, headers, "Budget.txt", b"Budget 2026: 100", "text/plain").json()["id"]
    _upload(client, other, "Budget.txt", b"Someone else's budget", "text/plain")
    check = client.post("/api/v1/documents/upload/check", json={"filenames": ["budget.TXT", "new.txt"]}, headers=headers).json()
    assert list(check["matches"]) == ["budget.TXT"] and check["matches"]["budget.TXT"]["id"] == document_id
    with TestSession() as db:
        db.get(Document, document_id).status = "completed"
        db.commit()
    version = client.post(f"/api/v1/documents/{document_id}/versions", files={"file": ("Budget.txt", b"Budget 2026: 120", "text/plain")}, headers=headers)
    assert version.status_code == 201 and version.json()["version_number"] == 2


def test_an_earlier_version_can_be_compared_with_the_current_one(client):
    headers, _ = _account(client, "version-compare@knowledgesphere.com")
    v1 = b"Payment terms\nThe fee is $1,200 per month, payable within 30 days.\nNotice period is 30 days."
    v2 = b"Payment terms\nThe fee is $1,500 per month, payable within 45 days.\nNotice period is 60 days."
    document_id = _upload(client, headers, "contract.txt", v1, "text/plain").json()["id"]
    with TestSession() as db, patch("app.document_processing.pipeline.processing_pipeline.EmbeddingService", FakeEmbeddingService):
        DocumentProcessingPipeline(db=db).process(document_id)
    client.post(f"/api/v1/documents/{document_id}/versions", files={"file": ("contract.txt", v2, "text/plain")}, headers=headers)
    with TestSession() as db, patch("app.document_processing.pipeline.processing_pipeline.EmbeddingService", FakeEmbeddingService):
        DocumentProcessingPipeline(db=db).process(document_id)
    versions = client.get(f"/api/v1/documents/{document_id}/versions", headers=headers).json()
    previous = next(item for item in versions if not item["is_current"])

    class LLM:
        last_usage = {"provider": "test", "model": "test", "input_tokens": 1, "output_tokens": 1}
        prompts = []

        def generate(self, system_prompt, user_prompt):
            self.prompts.append(user_prompt)
            return "The fee rose to $1,500 [1]."

        def stream(self, system_prompt, user_prompt):
            yield self.generate(system_prompt, user_prompt)

    llm = LLM()
    with patch("app.api.v1.endpoints.comparisons.get_llm_provider", return_value=llm), \
            patch("app.api.v1.endpoints.comparisons.EmbeddingService", FakeEmbeddingService):
        response = client.post(f"/api/v1/documents/{document_id}/versions/{previous['id']}/compare", json={}, headers=headers)
    body = response.json()
    assert response.status_code == 200, body
    assert body["mode"] == "versions" and body["id"] > 0
    assert body["title"] == "contract (v1).txt vs contract (v2).txt"
    assert "1,500" in llm.prompts[-1]
    assert client.get(f"/api/v1/comparison/saved/{body['id']}", headers=headers).status_code == 200
    current = next(item for item in versions if item["is_current"])
    assert client.post(f"/api/v1/documents/{document_id}/versions/{current['id']}/compare", headers=headers).status_code == 422


# ------------------------------------------------ tags and near-duplicates

POLICY = (
    "Annual leave policy. Every employee receives twenty five days of paid annual leave each calendar year. "
    "Leave must be requested through the HR portal at least two weeks in advance and approved by the line manager. "
    "Unused leave up to five days may be carried over into the first quarter of the following year."
)


def _document(user_id, filename, text, checksum, **fields):
    with TestSession() as db:
        document = Document(owner_id=user_id, filename=filename, storage_path=filename, extracted_text=text,
                            status="completed", checksum=checksum, **fields)
        db.add(document)
        db.commit()
        return document.id


def test_simhash_is_close_for_small_edits_and_far_for_different_texts():
    base = simhash(POLICY)
    edited = simhash(POLICY.replace("twenty five", "twenty six") + " Contact HR with questions.")
    other = simhash("Docker cheat sheet. docker ps lists running containers; docker images lists images; docker rmi removes an image.")
    assert len(base) == 16
    assert hamming(base, edited) <= 12 < hamming(base, other)
    assert simhash("too short") is None
    assert simhash("[Page 1]\n" + POLICY) == simhash(POLICY)


def test_enrichment_tags_without_overriding_choices_and_flags_near_duplicates(client, monkeypatch):
    headers, user_id = _account(client, "enrich@knowledgesphere.com")
    monkeypatch.setattr(document_enrichment, "SessionLocal", TestSession)
    monkeypatch.setattr(settings, "near_duplicate_max_distance", 12)
    original_id = _document(user_id, "leave-2025.txt", POLICY, "a" * 64)
    copy_id = _document(user_id, "leave-2026.txt", POLICY.replace("twenty five", "twenty six"), "b" * 64, category="HR")
    unrelated_id = _document(user_id, "docker.txt", "Docker cheat sheet. docker ps lists running containers and docker images lists all local images.", "c" * 64)

    # Tagging off: only the hashes are computed.
    enrich_document(original_id)
    enrich_document(copy_id)
    enrich_document(unrelated_id)
    with TestSession() as db:
        assert db.get(Document, original_id).simhash and db.get(Document, original_id).near_duplicate_of_id is None
        assert db.get(Document, copy_id).near_duplicate_of_id == original_id
        assert db.get(Document, unrelated_id).near_duplicate_of_id is None
        assert db.get(Document, copy_id).tags in (None, [])

    class LLM:
        last_usage = {"provider": "openai_compatible", "model": "openai/gpt-oss-120b", "input_tokens": 900, "output_tokens": 80}

        def generate(self, system_prompt, user_prompt):
            assert "JSON" in system_prompt and "Annual leave policy" in user_prompt
            return "```json\n" + json.dumps({
                "category": "Policy", "tags": ["Leave", "HR", "leave", "#holidays"] + [f"t{i}" for i in range(10)],
                "summary": "Explains annual leave. Requests need two weeks notice.",
                "entities": {"people": [], "organizations": ["HR"], "dates": ["first quarter"]},
            }) + "\n```"

    monkeypatch.setattr(settings, "auto_tagging_enabled", True)
    with patch("app.ai.llm_provider.get_llm_provider", return_value=LLM()):
        enrich_document(original_id)
        enrich_document(copy_id)
    with TestSession() as db:
        original = db.get(Document, original_id)
        assert original.category == "Policy"
        assert original.tags == ["leave", "hr", "holidays", "t0", "t1", "t2", "t3", "t4"]
        assert original.ai_summary.startswith("Explains annual leave")
        assert original.entities == {"people": [], "organizations": ["HR"], "dates": ["first quarter"]}
        assert db.get(Document, copy_id).category == "HR"  # the user's choice stays
        usage = db.scalars(select(LLMUsage).where(LLMUsage.operation == "auto_tagging", LLMUsage.user_id == user_id)).all()
        assert len(usage) == 2

    detail = client.get(f"/api/v1/documents/{copy_id}", headers=headers).json()
    assert detail["near_duplicate_of"] == {"id": original_id, "filename": "leave-2025.txt"}
    assert detail["tags"] and detail["ai_summary"] and detail["entities"]["organizations"] == ["HR"]

    # Users edit tags; the list shows and filters by them.
    edited = client.patch(f"/api/v1/documents/{original_id}", json={"tags": ["Leave", " leave ", "Benefits", ""]}, headers=headers)
    assert edited.status_code == 200 and edited.json()["tags"] == ["leave", "benefits"]
    listed = client.get("/api/v1/documents/", params={"tag": "benefits"}, headers=headers).json()
    assert [item["id"] for item in listed] == [original_id] and listed[0]["tags"] == ["leave", "benefits"]

    # A failing model never breaks processing.
    with patch("app.ai.llm_provider.get_llm_provider", side_effect=RuntimeError("down")):
        enrich_document(unrelated_id)
    enrich_document(999_999)


def test_enrichment_reply_is_parsed_defensively():
    result = parse_enrichment('Here you go: {"category": "  Meeting   Notes ", "tags": "budget", "summary": 3, "entities": []}')
    assert result == {"category": "Meeting Notes", "tags": ["budget"], "summary": "3", "entities": {"people": [], "organizations": [], "dates": []}}
    with pytest.raises(ValueError):
        parse_enrichment("no json here")


def test_chunks_of_processed_media_point_to_minutes(client, monkeypatch):
    headers, _ = _account(client, "media-pages@knowledgesphere.com")
    document_id = _upload(client, headers, "allhands.mp3", MP3).json()["id"]

    def handler(request):
        return httpx.Response(200, json={"duration": 130, "segments": [
            {"start": 2, "text": "Welcome to the all hands."}, {"start": 125, "text": "Questions at the end."},
        ]})

    monkeypatch.setattr(settings, "transcription_enabled", True)
    monkeypatch.setattr(settings, "openai_api_key", "k")
    monkeypatch.setattr(media_extractor, "http_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    with TestSession() as db, patch("app.document_processing.pipeline.processing_pipeline.EmbeddingService", FakeEmbeddingService):
        result = DocumentProcessingPipeline(db=db).process(document_id)
    assert result["status"] == "completed"
    with TestSession() as db:
        chunks = db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == document_id).order_by(DocumentChunk.chunk_index)).all()
        assert [(chunk.page_number, chunk.chunk_text.split("\n")[-1]) for chunk in chunks] == [
            (1, "[00:00:02] Welcome to the all hands."), (3, "[00:02:05] Questions at the end."),
        ]
