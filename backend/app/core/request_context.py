"""Request ids and the per-request access log (pure ASGI, so streaming is untouched)."""
from __future__ import annotations

import logging
import re
import time
import uuid

from app.core.logging import request_id_var

logger = logging.getLogger("app.request")
_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


class RequestContextMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = next((value.decode("latin-1") for key, value in scope.get("headers", []) if key == b"x-request-id"), "")
        request_id = incoming if _VALID_ID.match(incoming) else uuid.uuid4().hex[:16]
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status_holder = {"status": 500}

        async def send_with_id(message):
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            path = scope.get("path", "")
            method = scope.get("method", "-")
            if not path.startswith("/health"):
                duration_ms = int((time.perf_counter() - started) * 1000)
                status = status_holder["status"]
                logger.log(
                    _request_log_level(method, status, duration_ms),
                    "%s %s -> %s (%d ms)", method, path, status, duration_ms,
                    extra={"http_method": method, "http_path": path, "http_status": status, "duration_ms": duration_ms},
                )
            request_id_var.reset(token)


SLOW_REQUEST_MS = 1000
_READ_METHODS = {"GET", "HEAD", "OPTIONS"}


def _request_log_level(method: str, status: int, duration_ms: int) -> int:
    """Changes, failures and slow requests at INFO and above; routine reads
    (page loads, polling, CORS preflights) only at DEBUG."""
    if status >= 500:
        return logging.ERROR
    if status >= 400 and status not in (401, 404):
        return logging.WARNING
    if method not in _READ_METHODS or duration_ms >= SLOW_REQUEST_MS or status >= 400:
        return logging.INFO
    return logging.DEBUG
