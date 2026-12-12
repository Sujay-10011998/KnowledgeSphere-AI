"""OpenTelemetry tracing.

With OTEL_ENABLED=true, `setup_tracing(app)` (called from app/main.py)
configures a tracer provider named OTEL_SERVICE_NAME that exports spans to
OTEL_EXPORTER_OTLP_ENDPOINT over OTLP/gRPC (or prints them to the console when
no endpoint is set), and adds a middleware that opens one server span per HTTP
request (W3C `traceparent` headers are honoured).

Application code marks interesting work with

    with span("retrieval", question_length=len(question)) as current:
        ...
        set_attributes(current, chunks=len(chunks))

which is a no-op (yields None) while tracing is off. `start_span()` returns a
span that is *not* made current, for work that runs inside a generator whose
steps may resume on different threads (streamed answers); end it yourself.
"""
from __future__ import annotations

from contextlib import contextmanager
import logging
from typing import Any

from app.core.config import settings

logger = logging.getLogger(__name__)

_tracer = None  # opentelemetry Tracer while tracing is on
_provider = None  # its TracerProvider (to flush/shut down)


def tracing_enabled() -> bool:
    return _tracer is not None


def _clean(attributes: dict[str, Any]) -> dict[str, Any]:
    """OpenTelemetry accepts str/bool/int/float (or lists of them); drop None, stringify the rest."""
    cleaned: dict[str, Any] = {}
    for key, value in attributes.items():
        if value is None:
            continue
        if isinstance(value, (str, bool, int, float)):
            cleaned[key] = value
        elif isinstance(value, (list, tuple)) and all(isinstance(item, (str, bool, int, float)) for item in value):
            cleaned[key] = list(value)
        else:
            cleaned[key] = str(value)
    return cleaned


def configure_tracing(exporter=None, *, service_name: str | None = None):
    """Create the tracer provider. `exporter` (tests: an in-memory exporter) is exported synchronously."""
    global _tracer, _provider
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter, SimpleSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": service_name or settings.otel_service_name}))
    if exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    elif settings.otel_exporter_otlp_endpoint.strip():
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

        endpoint = settings.otel_exporter_otlp_endpoint.strip()
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=endpoint.startswith("http://"))))
    else:
        provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
    _provider = provider
    _tracer = provider.get_tracer("knowledgesphere")
    return provider


def shutdown_tracing() -> None:
    """Flush and switch tracing off (tests; process exit)."""
    global _tracer, _provider
    provider, _provider, _tracer = _provider, None, None
    if provider is not None:
        try:
            provider.shutdown()
        except Exception:
            logger.debug("Tracer provider shutdown failed", exc_info=True)


@contextmanager
def span(name: str, **attributes):
    """A span around the block, current for its duration; yields None when tracing is off."""
    tracer = _tracer
    if tracer is None:
        yield None
        return
    with tracer.start_as_current_span(name, attributes=_clean(attributes)) as current:
        yield current


def start_span(name: str, **attributes):
    """A span that is not made current (end it with `end_span`); None when tracing is off."""
    tracer = _tracer
    if tracer is None:
        return None
    return tracer.start_span(name, attributes=_clean(attributes))


def end_span(current, error: BaseException | None = None) -> None:
    if current is None:
        return
    if error is not None:
        from opentelemetry.trace import Status, StatusCode

        current.record_exception(error)
        current.set_status(Status(StatusCode.ERROR, error.__class__.__name__))
    current.end()


def set_attributes(current, **attributes) -> None:
    """Add attributes to a span from `span()`/`start_span()`; no-op for None."""
    if current is None:
        return
    try:
        current.set_attributes(_clean(attributes))
    except Exception:
        logger.debug("Could not set span attributes", exc_info=True)


class TracingMiddleware:
    """Pure ASGI middleware: one SERVER span per HTTP request (safe with streaming responses)."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        tracer = _tracer
        if tracer is None or scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        from opentelemetry import propagate
        from opentelemetry.trace import SpanKind, Status, StatusCode

        headers = {key.decode("latin-1"): value.decode("latin-1") for key, value in scope.get("headers") or []}
        parent = propagate.extract(headers)
        method = scope.get("method", "GET")
        path = scope.get("path", "")
        attributes = _clean({
            "http.request.method": method,
            "url.path": path,
            "url.scheme": scope.get("scheme"),
            "user_agent.original": headers.get("user-agent"),
            "client.address": (scope.get("client") or (None,))[0],
        })
        with tracer.start_as_current_span(f"{method} {path}", context=parent, kind=SpanKind.SERVER, attributes=attributes) as current:

            async def send_with_status(message):
                if message.get("type") == "http.response.start":
                    status = int(message.get("status", 0))
                    current.set_attribute("http.response.status_code", status)
                    if status >= 500:
                        current.set_status(Status(StatusCode.ERROR))
                await send(message)

            try:
                await self.app(scope, receive, send_with_status)
            finally:
                route = scope.get("route")
                route_path = getattr(route, "path", None)
                if route_path:
                    current.set_attribute("http.route", route_path)
                    current.update_name(f"{method} {route_path}")


def setup_tracing(app) -> None:
    """Configure OpenTelemetry for the app when OTEL_ENABLED is true."""
    if not settings.otel_enabled:
        return
    try:
        from opentelemetry import trace

        provider = configure_tracing()
        trace.set_tracer_provider(provider)
        app.add_middleware(TracingMiddleware)
        logger.info(
            "OpenTelemetry tracing on (service %s, exporter %s)",
            settings.otel_service_name, "otlp" if settings.otel_exporter_otlp_endpoint.strip() else "console",
        )
    except Exception:
        logger.warning("OpenTelemetry tracing could not be set up; continuing without it", exc_info=True)
