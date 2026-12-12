"""LLM providers: Groq (and other OpenAI-compatible servers), Anthropic, Ollama.

Every provider offers `generate()` (whole answer) and `stream()` (answer as it
is written), retries transient failures (timeouts, connection errors, 429 and
5xx) with exponential backoff, and leaves the token usage of its last call in
`last_usage` for cost tracking.

With LLM_FALLBACK_PROVIDERS set, `get_llm_provider()` returns a
`FallbackProvider` that moves on to the next provider when one is rate limited
or fails transiently. Every call is traced (app/core/tracing.py).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
import functools
import json
import logging
import random
import time

import httpx

from app.core.config import settings
from app.core.tracing import end_span, set_attributes, span, start_span

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504, 529})


class LLMProvider(ABC):
    name = "base"

    def __init__(self, max_retries: int | None = None) -> None:
        self.last_usage: dict | None = None
        # None = LLM_MAX_RETRIES. Optional extras (the search overview) pass 0
        # so a rate limit fails fast instead of keeping the user waiting.
        self.max_retries = max_retries

    @property
    @abstractmethod
    def model(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def generate(self, system_prompt: str, user_prompt: str) -> str:
        raise NotImplementedError

    def stream(self, system_prompt: str, user_prompt: str) -> Iterator[str]:
        """Yield the answer in pieces. Providers without streaming yield it whole."""
        yield self.generate(system_prompt, user_prompt)

    def _usage(self, input_tokens: int | None, output_tokens: int | None, started: float, model: str | None = None) -> None:
        self.last_usage = {
            "provider": self.name,
            "model": model or self.model,
            "input_tokens": int(input_tokens or 0),
            "output_tokens": int(output_tokens or 0),
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }


def _trace_usage(current, provider: LLMProvider, started: float) -> None:
    usage = provider.last_usage or {}
    set_attributes(
        current,
        **{
            "llm.provider": usage.get("provider") or provider.name,
            "llm.model": usage.get("model") or provider.model,
            "llm.input_tokens": usage.get("input_tokens"),
            "llm.output_tokens": usage.get("output_tokens"),
            "llm.latency_ms": int((time.perf_counter() - started) * 1000),
        },
    )


def traced_generate(method):
    """Wrap a provider's generate() in an "llm.generate" span (provider, model, tokens, latency)."""

    @functools.wraps(method)
    def wrapper(self, system_prompt: str, user_prompt: str) -> str:
        with span("llm.generate", **{"llm.provider": self.name, "llm.model": self.model}) as current:
            started = time.perf_counter()
            result = method(self, system_prompt, user_prompt)
            _trace_usage(current, self, started)
            return result

    return wrapper


def traced_stream(method):
    """Wrap a provider's stream() in an "llm.stream" span. The span is not made
    current: a streamed response may resume the generator on another thread."""

    @functools.wraps(method)
    def wrapper(self, system_prompt: str, user_prompt: str) -> Iterator[str]:
        current = start_span("llm.stream", **{"llm.provider": self.name, "llm.model": self.model})
        started = time.perf_counter()
        error: BaseException | None = None
        try:
            yield from method(self, system_prompt, user_prompt)
        except Exception as exc:
            error = exc
            raise
        finally:
            _trace_usage(current, self, started)
            end_span(current, error)

    return wrapper


def _backoff(attempt: int, retry_after: str | None = None) -> float:
    if retry_after:
        try:
            return min(float(retry_after), 20.0)
        except ValueError:
            pass
    return min(0.5 * (2 ** attempt), 8.0) + random.uniform(0, 0.25)


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
        return True
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in RETRYABLE_STATUS


def _with_retries(call, description: str, max_retries: int | None = None):
    attempts = max(0, settings.llm_max_retries if max_retries is None else max_retries) + 1
    for attempt in range(attempts):
        try:
            return call()
        except Exception as exc:
            if attempt + 1 >= attempts or not _is_retryable(exc):
                raise
            retry_after = exc.response.headers.get("retry-after") if isinstance(exc, httpx.HTTPStatusError) else None
            delay = _backoff(attempt, retry_after)
            logger.warning("%s failed (%s); retrying in %.1fs", description, exc.__class__.__name__, delay)
            time.sleep(delay)
    raise RuntimeError("unreachable")


def _timeout() -> httpx.Timeout:
    return httpx.Timeout(settings.llm_timeout_seconds, connect=10.0)


def is_local_url(url: str) -> bool:
    host = httpx.URL(url).host
    return host in {"localhost", "127.0.0.1", "::1", "0.0.0.0", "host.docker.internal"}


def openai_compatible_configured() -> bool:
    """A hosted endpoint (Groq) needs OPENAI_API_KEY; a local server (LM Studio, vLLM) may not."""
    return bool(settings.openai_api_key) or is_local_url(settings.openai_base_url)


class OpenAICompatibleProvider(LLMProvider):
    """Chat Completions API at OPENAI_BASE_URL: Groq by default, or any compatible server."""

    name = "openai_compatible"

    @property
    def model(self) -> str:
        return settings.openai_model

    def _api_key(self) -> str:
        return settings.openai_api_key

    def _base_url(self) -> str:
        return settings.openai_base_url

    def configured(self) -> bool:
        return bool(self._api_key()) or is_local_url(self._base_url())

    def _request(self, system_prompt: str, user_prompt: str, stream: bool) -> tuple[str, dict, dict]:
        base_url = self._base_url().rstrip("/")
        if not self.configured():
            if self.name == "openai_compatible":
                raise RuntimeError("OPENAI_API_KEY (your Groq API key) is not configured")
            raise RuntimeError("OPENAI_API_KEY_SECONDARY (the fallback API key) is not configured")
        headers = {"Content-Type": "application/json"}
        api_key = self._api_key()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        body = {
            "model": self.model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if stream:
            body["stream"] = True
            body["stream_options"] = {"include_usage": True}
        return f"{base_url}/chat/completions", headers, body

    @traced_generate
    def generate(self, system_prompt: str, user_prompt: str) -> str:
        url, headers, body = self._request(system_prompt, user_prompt, stream=False)
        started = time.perf_counter()

        def call():
            response = httpx.post(url, headers=headers, json=body, timeout=_timeout())
            response.raise_for_status()
            return response.json()

        data = _with_retries(call, "Chat request", self.max_retries)
        usage = data.get("usage") or {}
        self._usage(usage.get("prompt_tokens"), usage.get("completion_tokens"), started, data.get("model"))
        return (data["choices"][0]["message"]["content"] or "").strip()

    @traced_stream
    def stream(self, system_prompt: str, user_prompt: str) -> Iterator[str]:
        url, headers, body = self._request(system_prompt, user_prompt, stream=True)
        started = time.perf_counter()
        input_tokens = output_tokens = None
        model = None

        def open_stream():
            client = httpx.Client(timeout=_timeout())
            try:
                response = client.send(client.build_request("POST", url, headers=headers, json=body), stream=True)
                if response.status_code >= 400:
                    response.read()
                    response.raise_for_status()
                return client, response
            except Exception:
                client.close()
                raise

        client, response = _with_retries(open_stream, "Chat stream", self.max_retries)
        try:
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    event = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                model = event.get("model") or model
                # OpenAI-style servers send "usage"; Groq also reports it in "x_groq".
                usage = event.get("usage") or (event.get("x_groq") or {}).get("usage")
                if usage:
                    input_tokens = usage.get("prompt_tokens")
                    output_tokens = usage.get("completion_tokens")
                for choice in event.get("choices") or []:
                    text = (choice.get("delta") or {}).get("content")
                    if text:
                        yield text
        finally:
            response.close()
            client.close()
            self._usage(input_tokens, output_tokens, started, model)


class OllamaProvider(LLMProvider):
    name = "ollama"

    @property
    def model(self) -> str:
        return settings.ollama_llm_model

    def _body(self, system_prompt: str, user_prompt: str, stream: bool) -> dict:
        return {
            "model": self.model,
            "stream": stream,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "options": {"temperature": 0.1},
        }

    def _url(self) -> str:
        return f"{settings.ollama_base_url.rstrip('/')}/api/chat"

    @traced_generate
    def generate(self, system_prompt: str, user_prompt: str) -> str:
        started = time.perf_counter()
        body = self._body(system_prompt, user_prompt, stream=False)

        def call():
            response = httpx.post(self._url(), json=body, timeout=httpx.Timeout(max(settings.llm_timeout_seconds, 120.0), connect=10.0))
            response.raise_for_status()
            return response.json()

        data = _with_retries(call, "Ollama request", self.max_retries)
        self._usage(data.get("prompt_eval_count"), data.get("eval_count"), started)
        return data["message"]["content"].strip()

    @traced_stream
    def stream(self, system_prompt: str, user_prompt: str) -> Iterator[str]:
        started = time.perf_counter()
        body = self._body(system_prompt, user_prompt, stream=True)
        input_tokens = output_tokens = None

        def open_stream():
            client = httpx.Client(timeout=httpx.Timeout(max(settings.llm_timeout_seconds, 120.0), connect=10.0))
            try:
                response = client.send(client.build_request("POST", self._url(), json=body), stream=True)
                if response.status_code >= 400:
                    response.read()
                    response.raise_for_status()
                return client, response
            except Exception:
                client.close()
                raise

        client, response = _with_retries(open_stream, "Ollama stream", self.max_retries)
        try:
            for line in response.iter_lines():
                if not line.strip():
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                text = (event.get("message") or {}).get("content")
                if text:
                    yield text
                if event.get("done"):
                    input_tokens = event.get("prompt_eval_count")
                    output_tokens = event.get("eval_count")
                    break
        finally:
            response.close()
            client.close()
            self._usage(input_tokens, output_tokens, started)


class SecondaryOpenAICompatibleProvider(OpenAICompatibleProvider):
    """A second OpenAI-compatible key (another Groq key or server) used as a fallback.

    OPENAI_API_KEY_SECONDARY, and OPENAI_BASE_URL_SECONDARY / OPENAI_MODEL_SECONDARY
    (empty = the primary's base URL / model).
    """

    name = "openai_compatible_secondary"

    @property
    def model(self) -> str:
        return settings.openai_model_secondary.strip() or settings.openai_model

    def _api_key(self) -> str:
        return settings.openai_api_key_secondary

    def _base_url(self) -> str:
        return settings.openai_base_url_secondary.strip() or settings.openai_base_url


PROVIDER_ALIASES = {
    "ollama": "ollama",
    "openai_compatible": "openai_compatible",
    "openai-compatible": "openai_compatible",
    "groq": "openai_compatible",
    "openai": "openai_compatible",
    "anthropic": "anthropic",
    "claude": "anthropic",
    "openai_compatible_secondary": "openai_compatible_secondary",
    "openai-compatible-secondary": "openai_compatible_secondary",
    "secondary": "openai_compatible_secondary",
    "groq_secondary": "openai_compatible_secondary",
}


def canonical_provider_name(name: str) -> str:
    key = name.strip().lower()
    if key not in PROVIDER_ALIASES:
        raise RuntimeError(f"Unsupported LLM provider: {key}")
    return PROVIDER_ALIASES[key]


def build_provider(name: str, max_retries: int | None = None) -> LLMProvider:
    canonical = canonical_provider_name(name)
    if canonical == "ollama":
        return OllamaProvider(max_retries)
    if canonical == "openai_compatible":
        return OpenAICompatibleProvider(max_retries)
    if canonical == "openai_compatible_secondary":
        return SecondaryOpenAICompatibleProvider(max_retries)
    from app.ai.providers.anthropic_provider import AnthropicProvider

    return AnthropicProvider(max_retries)


def provider_configured(name: str) -> bool:
    """Whether a provider has what it needs to be called (never reveals the credentials)."""
    import os

    canonical = canonical_provider_name(name)
    if canonical == "openai_compatible":
        return openai_compatible_configured()
    if canonical == "openai_compatible_secondary":
        base = settings.openai_base_url_secondary.strip() or settings.openai_base_url
        return bool(settings.openai_api_key_secondary) or (bool(settings.openai_base_url_secondary.strip()) and is_local_url(base))
    if canonical == "anthropic":
        return bool(settings.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY"))
    return bool(settings.ollama_base_url.strip())


def fallback_provider_names() -> list[str]:
    """LLM_FALLBACK_PROVIDERS, canonical, without duplicates or the primary itself."""
    try:
        primary = canonical_provider_name(settings.llm_provider)
    except RuntimeError:
        primary = None
    names: list[str] = []
    for raw in (settings.llm_fallback_providers or "").split(","):
        if not raw.strip():
            continue
        try:
            name = canonical_provider_name(raw)
        except RuntimeError:
            logger.warning("Ignoring unknown LLM fallback provider %r", raw.strip())
            continue
        if name != primary and name not in names:
            names.append(name)
    return names


def _anthropic_retryable(exc: Exception) -> bool:
    try:
        import anthropic
    except ImportError:
        return False
    if isinstance(exc, (anthropic.APIConnectionError, anthropic.APITimeoutError)):
        return True
    return isinstance(exc, anthropic.APIStatusError) and exc.status_code in RETRYABLE_STATUS


def should_fall_back(exc: Exception) -> bool:
    """Rate limits and transient failures move on to the next provider; other errors are final."""
    return is_rate_limited(exc) or _is_retryable(exc) or _anthropic_retryable(exc)


class FallbackProvider(LLMProvider):
    """Tries the primary provider, then each fallback when the previous one is
    rate limited or fails transiently. If every provider fails, the primary's
    error is raised (so `is_rate_limited` / `provider_error_detail` describe it).
    `last_usage`, `name` and `model` follow the provider that answered."""

    def __init__(self, providers: list[LLMProvider]) -> None:
        if not providers:
            raise ValueError("FallbackProvider needs at least one provider")
        super().__init__(providers[0].max_retries)
        self.providers = providers
        self.active = providers[0]

    @property
    def name(self) -> str:  # type: ignore[override]
        return self.active.name

    @property
    def model(self) -> str:
        return self.active.model

    def _answered(self, index: int, provider: LLMProvider) -> None:
        self.active = provider
        usage = dict(provider.last_usage) if provider.last_usage else None
        if usage is not None and index > 0:
            usage["fallback_from"] = self.providers[0].name
        self.last_usage = usage
        provider.last_usage = None

    def _failed(self, index: int, provider: LLMProvider, exc: Exception, primary_error: Exception | None) -> Exception:
        """Log the failure; re-raise it when it may not fall back. Returns the primary's error."""
        if index == 0 and not should_fall_back(exc):
            raise exc
        nxt = self.providers[index + 1].name if index + 1 < len(self.providers) else None
        if nxt:
            logger.warning("LLM provider %s failed (%s); falling back to %s", provider.name, exc.__class__.__name__, nxt)
        else:
            logger.warning("LLM provider %s failed (%s); no fallback left", provider.name, exc.__class__.__name__)
        return primary_error if primary_error is not None else exc

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        primary_error: Exception | None = None
        for index, provider in enumerate(self.providers):
            try:
                text = provider.generate(system_prompt, user_prompt)
            except Exception as exc:
                primary_error = self._failed(index, provider, exc, primary_error)
                continue
            self._answered(index, provider)
            return text
        assert primary_error is not None
        raise primary_error

    def stream(self, system_prompt: str, user_prompt: str) -> Iterator[str]:
        """Falls back only while nothing has been yielded yet: a half-written
        answer cannot be continued by another model."""
        primary_error: Exception | None = None
        for index, provider in enumerate(self.providers):
            pieces = provider.stream(system_prompt, user_prompt)
            started_output = False
            try:
                for piece in pieces:
                    started_output = True
                    yield piece
            except Exception as exc:
                if started_output:
                    raise
                primary_error = self._failed(index, provider, exc, primary_error)
                continue
            finally:
                close = getattr(pieces, "close", None)
                if close is not None:
                    close()
                if started_output:  # also when the caller stops reading early
                    self._answered(index, provider)
            if not started_output:  # an empty answer is still an answer
                self._answered(index, provider)
            return
        assert primary_error is not None
        raise primary_error


def get_llm_provider(max_retries: int | None = None) -> LLMProvider:
    """The configured provider, wrapped in a `FallbackProvider` when
    LLM_FALLBACK_PROVIDERS lists configured fallbacks. max_retries overrides
    LLM_MAX_RETRIES (0 = fail fast) for every provider in the chain."""
    primary = build_provider(settings.llm_provider, max_retries)
    fallbacks: list[LLMProvider] = []
    for name in fallback_provider_names():
        if not provider_configured(name):
            logger.debug("LLM fallback provider %s is not configured; skipping it", name)
            continue
        try:
            fallbacks.append(build_provider(name, max_retries))
        except Exception:
            logger.warning("Could not create LLM fallback provider %s", name, exc_info=True)
    return FallbackProvider([primary, *fallbacks]) if fallbacks else primary


def llm_status() -> dict:
    """Which providers are configured, for the admin page (no credentials)."""

    def describe(name: str, role: str) -> dict:
        canonical = canonical_provider_name(name)
        model = {
            "openai_compatible": settings.openai_model,
            "openai_compatible_secondary": settings.openai_model_secondary.strip() or settings.openai_model,
            "anthropic": settings.anthropic_model,
            "ollama": settings.ollama_llm_model,
        }[canonical]
        base_url = {
            "openai_compatible": settings.openai_base_url,
            "openai_compatible_secondary": settings.openai_base_url_secondary.strip() or settings.openai_base_url,
            "ollama": settings.ollama_base_url,
        }.get(canonical)
        host = None
        if base_url:
            try:
                host = httpx.URL(base_url).host or None
            except Exception:
                host = None
        return {"name": canonical, "role": role, "model": model, "host": host, "configured": provider_configured(canonical)}

    try:
        primary = describe(settings.llm_provider, "primary")
    except RuntimeError as exc:
        primary = {"name": settings.llm_provider, "role": "primary", "model": None, "host": None, "configured": False, "error": str(exc)}
    fallbacks = [describe(name, "fallback") for name in fallback_provider_names()]
    return {
        "primary": primary,
        "fallbacks": fallbacks,
        "fallback_active": any(item["configured"] for item in fallbacks),
        "max_retries": settings.llm_max_retries,
        "timeout_seconds": settings.llm_timeout_seconds,
    }


def _status_code(exc: Exception) -> int | None:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code
    return getattr(exc, "status_code", None) if type(exc).__module__.startswith("anthropic") else None


def is_rate_limited(exc: Exception) -> bool:
    """True when the provider refused because a usage limit (e.g. Groq's tokens per minute) was reached."""
    return _status_code(exc) == 429


def retry_after_seconds(exc: Exception) -> int | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) or {}
    try:
        value = float(headers.get("retry-after"))
    except (TypeError, ValueError):
        return None
    return max(1, int(value + 0.999))


def provider_error_detail(exc: Exception) -> str:
    """A short, user-safe description of why the LLM call failed."""
    if is_rate_limited(exc):
        wait = retry_after_seconds(exc)
        when = f"in about {wait} second{'s' if wait != 1 else ''}" if wait and wait <= 120 else "in a minute"
        return f"The AI usage limit was reached (too many requests or tokens per minute). Try again {when}."
    if isinstance(exc, httpx.TimeoutException):
        return "The AI provider timed out."
    if isinstance(exc, httpx.HTTPStatusError):
        return f"The AI provider returned HTTP {exc.response.status_code}."
    try:
        import anthropic

        if isinstance(exc, anthropic.APITimeoutError):
            return "The AI provider timed out."
        if isinstance(exc, anthropic.APIStatusError):
            return f"The AI provider returned HTTP {exc.status_code}."
    except ImportError:
        pass
    if isinstance(exc, RuntimeError) and "declined" in str(exc).lower():
        return str(exc)
    return "The AI provider is unavailable or not configured correctly."
