"""In-memory sliding-window rate limiting for the authentication endpoints.

Limits are per process: with several API workers each enforces its own
window, which still bounds guessing to a small multiple of the limit. The
per-account lockout (users.failed_login_attempts) is stored in the database
and applies across workers.
"""
from __future__ import annotations

from collections import defaultdict, deque
import math
import threading
import time

from fastapi import HTTPException, Request

from app.core.config import settings


class SlidingWindowLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_seconds: float) -> float | None:
        """Record one attempt; return seconds to wait when over the limit, else None."""
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and hits[0] <= now - window_seconds:
                hits.popleft()
            if len(hits) >= limit:
                return max(0.0, hits[0] + window_seconds - now)
            hits.append(now)
            if len(self._hits) > 50_000:  # drop idle keys so memory stays bounded
                for stale in [k for k, v in self._hits.items() if not v or v[-1] <= now - 3600]:
                    del self._hits[stale]
            return None

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = SlidingWindowLimiter()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def enforce(key: str, limit: int | None = None, window_seconds: float = 60.0) -> None:
    if not settings.rate_limit_enabled:
        return
    wait = limiter.hit(key, limit or settings.auth_rate_limit_per_minute, window_seconds)
    if wait is not None:
        retry_after = max(1, math.ceil(wait))
        raise HTTPException(
            status_code=429,
            detail=f"Too many attempts. Try again in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )


def auth_rate_limit(scope: str, limit: int | None = None):
    """FastAPI dependency: limit one auth endpoint per client IP (per minute)."""

    def dependency(request: Request) -> None:
        enforce(f"{scope}:ip:{client_ip(request)}", limit)

    return dependency
