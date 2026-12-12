"""Test-wide settings, applied before the application is imported.

- The vector store lives in a throwaway directory, never the real chroma_data.
- The cross-encoder reranker is disabled: unit tests must not download models.
"""
import os
import tempfile

os.environ.setdefault("CHROMA_PERSIST_DIRECTORY", tempfile.mkdtemp(prefix="ks-test-chroma-"))
# Never the real database: code that opens its own session (SessionLocal in
# background hooks, webhooks, schedulers) uses this throwaway SQLite file.
# Assigned, not setdefault: a DATABASE_URL in the shell must not leak in.
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(prefix="ks-test-db-"), "test.db").replace("\\", "/")
os.environ.setdefault("RERANKER_ENABLED", "false")
os.environ.setdefault("QUERY_REWRITE_ENABLED", "true")
# Every test signs in from the same client address; rate limits are covered
# by their own tests, which switch them on explicitly.
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")
os.environ.setdefault("EMAIL_PROVIDER", "console")
os.environ.setdefault("APP_ENV", "test")
# File conversion uses only the built-in converters in tests (never launches
# LibreOffice or Microsoft Office); test_convert.py has an opt-in office test.
os.environ.setdefault("CONVERSION_OFFICE_ENGINE", "none")
# Uploaded test images are never sent to a vision model.
os.environ.setdefault("IMAGE_DESCRIPTION_ENABLED", "false")
# Features that call the LLM or the network in the background: off unless a test turns them on.
os.environ.setdefault("AUTO_TAGGING_ENABLED", "false")
os.environ.setdefault("TRANSCRIPTION_ENABLED", "false")
os.environ.setdefault("CONNECTOR_SYNC_ENABLED", "false")
os.environ.setdefault("ANSWER_CACHE_ENABLED", "false")
os.environ.setdefault("FOLLOW_UP_SUGGESTIONS_ENABLED", "false")
os.environ.setdefault("MULTILINGUAL_ENABLED", "false")
os.environ.setdefault("OTEL_ENABLED", "false")
os.environ.setdefault("LLM_FALLBACK_PROVIDERS", "")

import pytest  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _throwaway_database():
    import app.models  # noqa: F401  (registers all tables)
    from app.core.database import Base, engine

    assert engine.url.get_backend_name() == "sqlite", "tests must never use the real database"
    Base.metadata.create_all(bind=engine)
    yield


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    from app.core.rate_limit import limiter

    limiter.reset()
    yield
    limiter.reset()
