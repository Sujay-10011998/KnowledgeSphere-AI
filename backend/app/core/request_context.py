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
            if not path.startswith("/health"):
                logger.info(
                    "%s %s -> %s (%d ms)",
                    scope.get("method", "-"), path, status_holder["status"],
                    int((time.perf_counter() - started) * 1000),
                    extra={
                        "http_method": scope.get("method"),
                        "http_path": path,
                        "http_status": status_holder["status"],
                        "duration_ms": int((time.perf_counter() - started) * 1000),
                    },
                )
            request_id_var.reset(token)
