from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (registers all tables)
from app.core.database import Base, get_db
from app.document_processing.pipeline.processing_pipeline import DocumentProcessingPipeline
from app.main import app as fastapi_app
from app.models.document import Document

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
Base.metadata.create_all(bind=engine)
UploadTestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class FakeEmbeddingService:
    model_name = "test-embedding-model"

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0] for _ in texts]


@pytest.fixture
def client(tmp_path, monkeypatch):
    def override_db():
        db = UploadTestSession()
        try:
            yield db
        finally:
            db.close()

    # The override is app-global; restore whatever another test module set.
    previous = fastapi_app.dependency_overrides.get(get_db)
    fastapi_app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr("app.services.document_storage.settings.upload_dir", str(tmp_path))
    yield TestClient(fastapi_app)
    if previous is None:
        fastapi_app.dependency_overrides.pop(get_db, None)
    else:
        fastapi_app.dependency_overrides[get_db] = previous


def _headers(client: TestClient, email: str) -> dict[str, str]:
    client.post("/api/v1/auth/register", json={
        "email": email,
        "full_name": "Upload Tester",
        "password": "Secure123",
    })
    login = client.post("/api/v1/auth/login", json={"email": email, "password": "Secure123"})
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _upload(
    client: TestClient,
    headers: dict[str, str],
    name: str = "notes.txt",
    content: bytes = b"Records are retained for seven years.",
    query: str = "",
):
    with patch("app.api.v1.endpoints.upload.enqueue_document") as enqueue:
        response = client.post(
            f"/api/v1/documents/upload{query}",
            files={"file": (name, content, "text/plain")},
            headers=headers,
        )
    return response, enqueue


def test_upload_returns_immediately_and_queues_processing(client):
    headers = _headers(client, "upload.queue@knowledgesphere.com")

    response, enqueue = _upload(client, headers)

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "queued"
    enqueue.assert_called_once_with(body["id"])

    status = client.get(f"/api/v1/documents/{body['id']}/status", headers=headers)
    assert status.status_code == 200
    assert status.json()["status"] == "queued"
    assert status.json()["semantic_indexed"] is False


def test_multiple_files_each_get_their_own_document(client):
    headers = _headers(client, "upload.multi@knowledgesphere.com")

    ids = {
        _upload(client, headers, f"file-{index}.txt", f"Distinct content {index}".encode())[0].json()["id"]
        for index in range(3)
    }

    assert len(ids) == 3


def test_queued_document_is_indexed_by_the_pipeline(client):
    headers = _headers(client, "upload.pipeline@knowledgesphere.com")
    document_id = _upload(client, headers)[0].json()["id"]

    db = UploadTestSession()
    try:
        with patch(
            "app.document_processing.pipeline.processing_pipeline.EmbeddingService",
            FakeEmbeddingService,
        ):
            result = DocumentProcessingPipeline(db=db).process(document_id)
    finally:
        db.close()

    assert result["semantic_indexed"] is True
    status = client.get(f"/api/v1/documents/{document_id}/status", headers=headers).json()
    assert status["status"] == "completed"
    assert status["semantic_indexed"] is True


def test_failed_document_can_be_reprocessed(client):
    headers = _headers(client, "upload.retry@knowledgesphere.com")
    document_id = _upload(client, headers)[0].json()["id"]

    db = UploadTestSession()
    try:
        db.get(Document, document_id).status = "failed"
        db.commit()
    finally:
        db.close()

    with patch("app.api.v1.endpoints.documents.enqueue_document") as enqueue:
        response = client.post(f"/api/v1/documents/{document_id}/reprocess", headers=headers)

    assert response.status_code == 202
    assert response.json()["status"] == "queued"
    enqueue.assert_called_once_with(document_id)


def test_status_of_another_users_document_is_not_found(client):
    owner = _headers(client, "upload.owner@knowledgesphere.com")
    stranger = _headers(client, "upload.stranger@knowledgesphere.com")
    document_id = _upload(client, owner)[0].json()["id"]

    response = client.get(f"/api/v1/documents/{document_id}/status", headers=stranger)

    assert response.status_code == 404


def test_identical_upload_is_reported_as_duplicate(client):
    headers = _headers(client, "upload.duplicate@knowledgesphere.com")
    first = _upload(client, headers, "policy.txt")[0].json()

    duplicate, enqueue = _upload(client, headers, "policy-copy.txt")

    assert duplicate.status_code == 409
    body = duplicate.json()
    assert body["code"] == "duplicate"
    assert body["existing_document_id"] == first["id"]
    enqueue.assert_not_called()
    forced = _upload(client, headers, "policy-copy.txt", query="?allow_duplicate=true")[0]
    assert forced.status_code == 201


def test_duplicates_of_other_users_documents_are_not_revealed(client):
    owner = _headers(client, "upload.dup.owner@knowledgesphere.com")
    stranger = _headers(client, "upload.dup.stranger@knowledgesphere.com")
    _upload(client, owner, "secret.txt", b"Quarterly numbers nobody else may see")

    response = _upload(client, stranger, "mine.txt", b"Quarterly numbers nobody else may see")[0]

    assert response.status_code == 201


def test_new_version_replaces_content_and_keeps_history(client):
    headers = _headers(client, "upload.version@knowledgesphere.com")
    document_id = _upload(client, headers, "handbook.txt", b"Version one of the handbook")[0].json()["id"]
    with patch("app.api.v1.endpoints.upload.enqueue_document"):
        busy = client.post(
            f"/api/v1/documents/{document_id}/versions",
            files={"file": ("handbook.txt", b"Version two of the handbook", "text/plain")},
            headers=headers,
        )
    assert busy.status_code == 409  # still queued from the first upload
    db = UploadTestSession()
    try:
        db.get(Document, document_id).status = "completed"
        db.commit()
    finally:
        db.close()

    with patch("app.api.v1.endpoints.upload.enqueue_document") as enqueue:
        same = client.post(
            f"/api/v1/documents/{document_id}/versions",
            files={"file": ("handbook.txt", b"Version one of the handbook", "text/plain")},
            headers=headers,
        )
        wrong_type = client.post(
            f"/api/v1/documents/{document_id}/versions",
            files={"file": ("handbook.csv", b"a,b", "text/csv")},
            headers=headers,
        )
        updated = client.post(
            f"/api/v1/documents/{document_id}/versions",
            files={"file": ("handbook.txt", b"Version two of the handbook", "text/plain")},
            data={"change_summary": "Updated leave policy"},
            headers=headers,
        )

    assert same.status_code == 409
    assert wrong_type.status_code == 422
    assert updated.status_code == 201
    assert updated.json()["version_number"] == 2
    enqueue.assert_called_once_with(document_id)

    versions = client.get(f"/api/v1/documents/{document_id}/versions", headers=headers).json()
    assert [item["version_number"] for item in versions] == [2, 1]
    assert versions[0]["is_current"] is True and versions[1]["is_current"] is False
    assert versions[0]["change_summary"] == "Updated leave policy"
    old = client.get(f"/api/v1/documents/{document_id}/versions/{versions[1]['id']}/download", headers=headers)
    assert old.status_code == 200
    assert old.content == b"Version one of the handbook"


def test_unsupported_and_mislabeled_files_are_rejected(client):
    headers = _headers(client, "upload.reject@knowledgesphere.com")

    exe = _upload(client, headers, "tool.exe", b"MZ binary")[0]
    fake_pdf = _upload(client, headers, "report.pdf", b"not really a pdf")[0]

    assert exe.status_code == 415
    assert fake_pdf.status_code == 415


# ------------------------------------------------------------ fast indexing

LONG_TEXT = " ".join(
    f"Section {index}. Employees accrue annual leave monthly and may carry over five unused days into the next quarter."
    for index in range(300)
).encode()


def test_document_is_searchable_by_keyword_while_vectors_are_computed(client):
    headers = _headers(client, "upload.fast@knowledgesphere.com")
    document_id = _upload(client, headers, "leave.txt", LONG_TEXT)[0].json()["id"]
    seen: dict = {}

    class WatchingEmbeddingService(FakeEmbeddingService):
        def embed(self, texts):
            # While the (slow) embedding runs, the text and chunks are already stored.
            with UploadTestSession() as other:
                from app.models.document_chunk import DocumentChunk

                seen["status"] = other.get(Document, document_id).status
                seen["chunks"] = other.query(DocumentChunk).filter_by(document_id=document_id).count()
            return super().embed(texts)

    db = UploadTestSession()
    try:
        with patch("app.document_processing.pipeline.processing_pipeline.EmbeddingService", WatchingEmbeddingService):
            result = DocumentProcessingPipeline(db=db).process(document_id)
    finally:
        db.close()

    assert seen["status"] == "indexing" and seen["chunks"] == result["chunk_count"] > 10
    status = client.get(f"/api/v1/documents/{document_id}/status", headers=headers).json()
    assert status["status"] == "completed" and status["semantic_indexed"] is True


def test_chunks_and_vectors_are_written_in_batches(client):
    from sqlalchemy import event

    headers = _headers(client, "upload.batch@knowledgesphere.com")
    document_id = _upload(client, headers, "batch.txt", LONG_TEXT)[0].json()["id"]
    writes: list[str] = []

    def record(_conn, _cursor, statement, _parameters, _context, _executemany):
        verb = statement.lstrip().split(" ", 1)[0].upper()
        if verb in {"INSERT", "UPDATE"} and "document_chunks" in statement:
            writes.append(verb)

    event.listen(engine, "before_cursor_execute", record)
    db = UploadTestSession()
    try:
        with patch("app.document_processing.pipeline.processing_pipeline.EmbeddingService", FakeEmbeddingService):
            result = DocumentProcessingPipeline(db=db).process(document_id)
    finally:
        db.close()
        event.remove(engine, "before_cursor_execute", record)

    assert result["chunk_count"] > 10
    # A handful of batched statements, not one (or two) per chunk.
    assert len(writes) <= 4, writes


def test_documents_still_indexing_are_matched_by_keyword_without_embedding_inline(monkeypatch):
    from app.ai.retrieval import relevance
    from app.core.config import settings
    from app.models.document_chunk import DocumentChunk
    from app.models.user import User

    monkeypatch.setattr(settings, "vector_store", "none")
    embedded: list[list[str]] = []

    class CountingEmbeddingService(FakeEmbeddingService):
        def embed(self, texts):
            embedded.append(list(texts))
            return super().embed(texts)

    db = UploadTestSession()
    try:
        owner = User(email="indexing.owner@knowledgesphere.com", full_name="Owner", hashed_password="x")
        db.add(owner)
        db.flush()
        document = Document(owner_id=owner.id, filename="leave.txt", storage_path="leave.txt", status="indexing")
        db.add(document)
        db.flush()
        chunk = DocumentChunk(document_id=document.id, chunk_index=0, chunk_text="Annual leave is twenty four days.", stable_chunk_id=f"indexing-{document.id}")
        db.add(chunk)
        db.commit()

        result = relevance.retrieve(db, "annual leave days", [chunk], embedding_service_factory=CountingEmbeddingService, rerank=False)
        assert [item.chunk.id for item in result.chunks] == [chunk.id]
        assert result.mode == "keyword_fallback" and embedded == []

        document.status = "completed"
        db.commit()
        relevance.retrieve(db, "annual leave days", [chunk], embedding_service_factory=CountingEmbeddingService, rerank=False)
        assert embedded  # once indexed, semantic scoring runs again
    finally:
        db.close()
