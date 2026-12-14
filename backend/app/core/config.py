from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]

import os
from dotenv import load_dotenv
load_dotenv(ROOT / ".env")


class Settings(BaseSettings):
    app_name: str = "KnowledgeSphere AI"
    app_env: str = "development"
    debug: bool = True
    database_url: str = os.environ.get("DATABASE_URL") or "sqlite:///./knowledge_sphere.db"
    backend_url: str = os.environ.get("BACKEND_URL") or "http://localhost:8002"
    frontend_url: str = os.environ.get("FRONTEND_URL") or "http://localhost:3000"
    jwt_secret_key: str = os.environ.get("JWT_SECRET_KEY") or "replace-with-a-random-secret"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    google_client_id: str = os.environ.get("GOOGLE_CLIENT_ID") or ""
    google_client_secret: str = os.environ.get("GOOGLE_CLIENT_SECRET") or ""
    microsoft_client_id: str = os.environ.get("MICROSOFT_CLIENT_ID") or ""
    microsoft_client_secret: str = os.environ.get("MICROSOFT_CLIENT_SECRET") or ""
    microsoft_tenant_id: str = "common"
    github_client_id: str = os.environ.get("GITHUB_CLIENT_ID") or ""
    github_client_secret: str = os.environ.get("GITHUB_CLIENT_SECRET") or ""
    github_redirect_uri: str = os.environ.get("GITHUB_REDIRECT_URI") or "http://localhost:8002/api/v1/auth/github/callback"
    redis_url: str = "redis://localhost:6379/0"
    cors_origins: str = "http://localhost:3000"
    upload_dir: str = str(ROOT / "storage" / "uploads")
    max_upload_size_mb: int = 100
    chroma_persist_directory: str = str(ROOT / "chroma_data")
    chroma_collection_name: str = "knowledge_documents"
    embedding_provider: str = "sentence_transformers"  # local; Groq has no embeddings API
    embedding_model: str = "BAAI/bge-large-en-v1.5"
    ollama_base_url: str = "http://localhost:11434"
    ollama_embedding_model: str = "nomic-embed-text"
    # Chat model: Groq through its OpenAI-compatible API. OPENAI_API_KEY holds
    # the Groq key (gsk_...); the OPENAI_ names are the protocol's, not the vendor's.
    llm_provider: str = "openai_compatible"
    openai_api_key: str = ""
    openai_model: str = "openai/gpt-oss-120b"
    ollama_llm_model: str = "llama3.1"
    chunk_size: int = 1000
    chunk_overlap: int = 200
    top_k: int = 5
    rerank_top_k: int = 3
    # Documents attached to a chat question (max 3) are read in full when their
    # text fits this budget; larger ones are searched. ~4 characters per token:
    # keep prompt + answer under the provider's per-minute token limit (Groq
    # free tier: 8,000 tokens/minute). Raise it on a paid plan.
    attached_full_context_chars: int = 14000
    max_attached_documents: int = 3
    # RAG pipeline
    vector_store: str = "chroma"  # "chroma" or "none" (in-database cosine scoring)
    retrieval_candidates: int = 40  # dense + keyword candidates scored per query
    reranker_enabled: bool = True
    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    query_rewrite_enabled: bool = True  # condense follow-ups into standalone queries
    # AI Search: a short cited overview above the results, written by the LLM
    # after the (instant, AI-free) results are shown. Cached per user and query.
    search_overview_enabled: bool = True
    search_overview_cache_seconds: int = 600
    # LLM providers: "openai_compatible" (Groq by default; any server that speaks
    # the Chat Completions API via OPENAI_BASE_URL), "anthropic", "ollama".
    openai_base_url: str = "https://api.groq.com/openai/v1"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-opus-5-5"
    llm_timeout_seconds: float = 60.0
    llm_max_retries: int = 2
    llm_max_tokens: int = 4096
    # Operational
    log_level: str = "INFO"
    log_format: str = "text"  # "text" or "json" (structured, one object per line)
    task_queue: str = "thread"  # "thread" (in-process) or "celery" (needs REDIS_URL + a worker)
    chroma_mode: str = "embedded"  # "embedded" (local files) or "http" (Chroma server)
    chroma_host: str = "localhost"
    chroma_port: int = 8000
    chroma_ssl: bool = False
    # Email: "console" logs messages (development); "smtp" sends them.
    email_provider: str = "console"
    email_from: str = "KnowledgeSphere AI <no-reply@knowledgesphere.local>"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = True  # STARTTLS on smtp_port
    smtp_use_ssl: bool = False  # implicit TLS (usually port 465)
    # Account security
    password_reset_token_minutes: int = 30
    invitation_expire_days: int = 7
    # Organization administrators also see accounts that belong to no
    # organization (people who signed up on their own), so they can invite
    # them. Turn off when several unrelated organizations share one server.
    admins_see_unassigned_accounts: bool = True
    rate_limit_enabled: bool = True
    auth_rate_limit_per_minute: int = 10  # per client IP, per auth endpoint
    login_max_failed_attempts: int = 5  # then the account is locked
    login_lockout_minutes: int = 15
    # OCR (images and scanned PDF pages)
    ocr_enabled: bool = True
    ocr_min_page_chars: int = 30  # PDF pages with less text than this are OCR'd
    ocr_max_pages: int = 100
    # Image uploads are also described by a vision model, so photos and diagrams
    # (not only the text in them) can be searched and summarized.
    image_description_enabled: bool = True
    # Vision model for image analysis on the openai_compatible provider (Groq), env OPENAI_MODEL_FOR_IMAGE.
    openai_model_for_image: str = "qwen/qwen3.8-27b"
    # File conversion (/convert)
    conversion_dir: str = str(ROOT / "storage" / "conversions")
    max_conversion_size_mb: int = 50
    conversion_result_ttl_minutes: int = 120  # converted files are deleted after this
    # Office suite for exact DOC/PPT/XLS/ODF conversions: "auto" (LibreOffice, else
    # Microsoft Office on Windows), "libreoffice", "msoffice" or "none" (built-in only).
    conversion_office_engine: str = "auto"

    # ---------------------------------------------------------------- ingestion
    # Key that encrypts connector credentials at rest (Fernet; derived from SECRET_KEY when empty).
    secrets_encryption_key: str = ""
    connector_sync_enabled: bool = True  # scheduled re-syncs of connectors
    connector_sync_check_seconds: int = 300  # how often to look for connectors due for a sync
    url_import_max_mb: int = 20
    # Audio/video transcription (Groq Whisper on the OPENAI_BASE_URL key).
    transcription_enabled: bool = True
    transcription_model: str = "whisper-large-v3-turbo"
    max_media_size_mb: int = 100
    # AI-suggested category, tags, summary and entities after processing.
    auto_tagging_enabled: bool = True
    # Near-duplicates: SimHash Hamming distance (of 64 bits) at or below this is flagged.
    near_duplicate_max_distance: int = 6

    # ------------------------------------------------------------- answers/chat
    answer_cache_enabled: bool = True
    answer_cache_ttl_seconds: int = 86400
    follow_up_suggestions_enabled: bool = True
    # Ask in Hindi/Bengali/...: translate the question to English for retrieval, answer in the user's language.
    multilingual_enabled: bool = True
    deep_research_max_steps: int = 3
    faq_match_threshold: float = 0.88  # cosine similarity for serving an approved FAQ answer
    tabular_max_rows: int = 200000

    # --------------------------------------------------------------- platform
    # Fallback when the primary LLM fails or is rate-limited, tried in order:
    # comma list of "openai_compatible_secondary", "ollama", "anthropic".
    llm_fallback_providers: str = ""
    openai_api_key_secondary: str = ""  # a second Groq key (or other OpenAI-compatible key)
    openai_base_url_secondary: str = ""  # empty = OPENAI_BASE_URL
    openai_model_secondary: str = ""  # empty = OPENAI_MODEL
    webhook_timeout_seconds: float = 10.0
    otel_enabled: bool = False
    otel_exporter_otlp_endpoint: str = ""  # e.g. http://localhost:4317; empty = log spans to the console
    otel_service_name: str = "knowledgesphere-backend"

    model_config = SettingsConfigDict(
        env_file=ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    def model_post_init(self, __context):
        if not self.database_url:
            object.__setattr__(self, "database_url", "sqlite:///./knowledge_sphere.db")
        # A relative CHROMA_PERSIST_DIRECTORY (e.g. "chroma_data") must not
        # depend on the directory the server happens to be started from.
        chroma_path = Path(self.chroma_persist_directory)
        if not chroma_path.is_absolute():
            object.__setattr__(self, "chroma_persist_directory", str(ROOT / chroma_path))


settings = Settings()

DEFAULT_JWT_SECRETS = frozenset({
    "replace-with-a-random-secret",
    "replace_with_random_secret",
    "change-me",
    "changeme",
    "secret",
    "your-secret-key",
})
DEVELOPMENT_ENVIRONMENTS = frozenset({"development", "dev", "local", "test", "testing"})
GENERATE_HINT = 'python -c "import secrets; print(secrets.token_urlsafe(48))"'


def is_development() -> bool:
    return settings.app_env.strip().lower() in DEVELOPMENT_ENVIRONMENTS


def jwt_secret_problem(secret: str) -> str | None:
    """Why a JWT secret is unsafe for production, or None when it is fine."""
    if secret.strip().lower() in DEFAULT_JWT_SECRETS:
        return "JWT_SECRET_KEY is the default placeholder"
    if len(secret) < 32:
        return "JWT_SECRET_KEY is shorter than 32 characters"
    if len(set(secret)) < 10:
        return "JWT_SECRET_KEY is too repetitive"
    return None


def validate_security_settings() -> None:
    """Refuse to run outside development with a guessable token-signing key."""
    import logging

    problem = jwt_secret_problem(settings.jwt_secret_key)
    if problem is None:
        return
    if is_development():
        logging.getLogger(__name__).warning(
            "%s. This is tolerated only because APP_ENV=%s. Generate one with: %s",
            problem, settings.app_env, GENERATE_HINT,
        )
        return
    raise RuntimeError(
        f"Refusing to start with APP_ENV={settings.app_env}: {problem}. "
        f"Set JWT_SECRET_KEY to a random value of at least 32 characters ({GENERATE_HINT})."
    )
