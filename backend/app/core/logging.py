"""Logging setup: plain text for development, JSON lines for production.

Every record carries the id of the HTTP request it was logged in (or "-"),
so one request can be followed through the API, retrieval and the LLM call.
"""
from __future__ import annotations

from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
import os
import sys

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

# Attributes every LogRecord has; anything else was passed through `extra=`.
_STANDARD_ATTRIBUTES = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime", "request_id"}


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRIBUTES and not key.startswith("_"):
                payload[key] = value if isinstance(value, (str, int, float, bool, type(None))) else repr(value)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


_configured = False


def configure_logging(level: str = "INFO", fmt: str = "text") -> None:
    global _configured
    if _configured:
        return
    _configured = True
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RequestIdFilter())
    if fmt.strip().lower() == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)-7s [%(request_id)s] %(name)s: %(message)s",
            datefmt="%H:%M:%S",
        ))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(level.upper())
    # Uvicorn's access log duplicates the request log written by the middleware.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    # HTTP client loggers print full URLs (OAuth codes, tokens in query strings) at INFO.
    for noisy in ("httpx", "httpx2", "httpcore", "anthropic", "chromadb", "sentence_transformers", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # Alembic's per-start dialect notes; the "Running upgrade" lines stay.
    logging.getLogger("alembic.runtime.migration").addFilter(_DropMessages("Context impl", "Will assume"))
    quiet_model_libraries()


class _DropMessages(logging.Filter):
    def __init__(self, *prefixes: str) -> None:
        super().__init__()
        self.prefixes = prefixes

    def filter(self, record: logging.LogRecord) -> bool:
        return not str(record.msg).startswith(self.prefixes)


def quiet_model_libraries() -> None:
    """Keep the terminal to the app's own log lines while models load.

    Hugging Face prints download/"Loading weights" progress bars and advisory
    warnings (such as the unauthenticated-requests notice) on every start;
    only their errors are kept. An HF_TOKEN in the environment still works.
    """
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    os.environ.setdefault("HF_HUB_VERBOSITY", "error")
    os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
    os.environ.setdefault("TRANSFORMERS_NO_ADVISORY_WARNINGS", "1")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    for name in ("huggingface_hub", "transformers", "filelock"):
        logging.getLogger(name).setLevel(logging.ERROR)
    # If a library was imported before this ran, its import-time settings are already fixed.
    if "huggingface_hub" in sys.modules:
        from huggingface_hub.utils import disable_progress_bars, logging as hub_logging

        disable_progress_bars()
        hub_logging.set_verbosity_error()
    if "transformers" in sys.modules:
        from transformers.utils import logging as transformers_logging

        transformers_logging.set_verbosity_error()
        transformers_logging.disable_progress_bar()
