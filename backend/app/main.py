from contextlib import asynccontextmanager
import hashlib
import hmac
import logging
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.v1.router import api_router
from app.core.config import settings, validate_security_settings
from app.core.database import engine
from app.core.logging import configure_logging, request_id_var
from app.core.migrations import run_migrations
from app.core.request_context import RequestContextMiddleware
from app.workers import document_queue

configure_logging(settings.log_level, settings.log_format)
# Outside development, refuse to start with a guessable JWT signing key.
validate_security_settings()
logger = logging.getLogger("app")

OPENAPI_URL = "/openapi.json"
FAVICON_PATH = Path(__file__).resolve().parent.parent / "static" / "favicon.png"
OVERVIEW_PATH = Path(__file__).resolve().parent.parent / "static" / "index.html"
SWAGGER_UI_PARAMETERS = {"displayRequestDuration": True}

# Import all models so SQLAlchemy can register them
from app.models import (
    audit_log,
    chat,
    document,
    document_chunk,
    document_version,
    knowledge_base,
    oauth,
    organization,
    refresh_token,
    user,
    workspace,
)


@asynccontextmanager
async def lifespan(application: FastAPI):
    # Apply schema migrations (Alembic); see app/core/migrations.py.
    run_migrations(engine)

    # Load the local embedding model in the background so the first upload or
    # search doesn't pay the multi-second load, then resume any documents a
    # previous run left queued or half-processed.
    document_queue.warm_up_embedding_model()
    document_queue.warm_up_reranker()
    document_queue.sync_vector_index()
    # Bind to the same `engine` as the migrations above (not SessionLocal), so
    # startup always inspects the database it just migrated.
    with Session(bind=engine) as session:
        pending_ids = session.scalars(
            select(document.Document.id).where(
                document.Document.status.in_(document_queue.IN_FLIGHT_STATUSES),
                document.Document.is_deleted.is_(False),
            )
        ).all()
        # Images stored before image description existed get one now.
        pending_ids = [*pending_ids, *document_queue.requeue_images_without_description(session)]
    for pending_id in pending_ids:
        document_queue.enqueue_document(pending_id)

    # Scheduled connector re-syncs (no-op when CONNECTOR_SYNC_ENABLED is false).
    from app.workers.connector_scheduler import start_connector_scheduler, stop_connector_scheduler

    start_connector_scheduler()
    yield
    stop_connector_scheduler()
    document_queue.shutdown()


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    lifespan=lifespan,
    openapi_url=OPENAPI_URL,
    docs_url=None,
    redoc_url=None,
    swagger_ui_parameters=SWAGGER_UI_PARAMETERS,
)

# OpenTelemetry tracing (no-op when OTEL_ENABLED is false); see app/core/tracing.py.
from app.core.tracing import setup_tracing  # noqa: E402

setup_tracing(app)

oauth_session_secret = hmac.new(
    settings.jwt_secret_key.encode("utf-8"),
    b"knowledgesphere-oauth-session-v1",
    hashlib.sha256,
).hexdigest()
app.add_middleware(
    SessionMiddleware,
    secret_key=oauth_session_secret,
    session_cookie="ks_oauth_state",
    max_age=600,
    same_site="lax",
    https_only=settings.backend_url.startswith("https://"),
)


@app.get("/favicon.png", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(FAVICON_PATH, media_type="image/png")


@app.get("/favicon.ico", include_in_schema=False)
def favicon_ico() -> RedirectResponse:
    return RedirectResponse(url="/favicon.png")


@app.get("/docs", include_in_schema=False)
def swagger_docs(request: Request) -> HTMLResponse:
    root_path = request.scope.get("root_path", "").rstrip("/")
    return get_swagger_ui_html(
        openapi_url=f"{root_path}{OPENAPI_URL}",
        title=f"{app.title} - Swagger UI",
        swagger_favicon_url=f"{root_path}/favicon.png",
        swagger_ui_parameters=SWAGGER_UI_PARAMETERS,
    )


@app.get("/redoc", include_in_schema=False)
def redoc_docs(request: Request) -> HTMLResponse:
    root_path = request.scope.get("root_path", "").rstrip("/")
    return get_redoc_html(
        openapi_url=f"{root_path}{OPENAPI_URL}",
        title=f"{app.title} - ReDoc",
        redoc_favicon_url=f"{root_path}/favicon.png",
    )


# CORS Configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in settings.cors_origins.split(",")
        if origin.strip()
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "Content-Disposition", "Retry-After", "X-Total-Count"],
)
# Outermost: every request (and its log lines) gets an X-Request-ID.
app.add_middleware(RequestContextMiddleware)


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error", "request_id": request_id_var.get()},
    )


# Exception Handler
@app.exception_handler(ValueError)
async def value_error_handler(request: Request, exc: ValueError):
    return JSONResponse(
        status_code=422,
        content={"detail": str(exc)},
    )


# Root Endpoint
@app.get("/", response_class=HTMLResponse, tags=["System"])
def root() -> FileResponse:
    return FileResponse(OVERVIEW_PATH, media_type="text/html")


# Health checks: /health is liveness (the process answers); /health/ready
# checks the dependencies a request needs.
@app.get("/health", tags=["System"])
def health():
    return {"status": "healthy", "version": app.version}


@app.get("/health/ready", tags=["System"])
def readiness():
    checks: dict[str, dict] = {}

    started = time.perf_counter()
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            revision = None
            try:
                revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
            except Exception:
                pass
        checks["database"] = {"ok": True, "latency_ms": int((time.perf_counter() - started) * 1000), "revision": revision}
    except Exception as exc:
        checks["database"] = {"ok": False, "error": exc.__class__.__name__}

    from app.ai.vector_store.index_manager import vector_store_enabled

    if vector_store_enabled():
        started = time.perf_counter()
        try:
            from app.ai.vector_store.chroma_client import get_chroma_client

            get_chroma_client().heartbeat()
            checks["vector_store"] = {"ok": True, "mode": settings.chroma_mode, "latency_ms": int((time.perf_counter() - started) * 1000)}
        except Exception as exc:
            checks["vector_store"] = {"ok": False, "mode": settings.chroma_mode, "error": exc.__class__.__name__}
    else:
        checks["vector_store"] = {"ok": True, "mode": "disabled"}

    checks["queue"] = document_queue.status()
    checks["llm"] = {
        "ok": True,
        "provider": settings.llm_provider,
        "configured": _llm_configured(),
    }
    ready = checks["database"]["ok"] and checks["vector_store"]["ok"] and checks["queue"]["ok"]
    return JSONResponse(
        status_code=200 if ready else 503,
        content={"status": "ready" if ready else "degraded", "checks": checks},
    )


def _llm_configured() -> bool:
    provider = settings.llm_provider.strip().lower()
    if provider in {"openai_compatible", "openai-compatible", "groq", "openai"}:
        from app.ai.llm_provider import openai_compatible_configured

        return openai_compatible_configured()
    if provider in {"anthropic", "claude"}:
        import os

        return bool(settings.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY"))
    return True


# Include API Routes
app.include_router(api_router, prefix="/api/v1")