"""Claude through the official Anthropic SDK (LLM_PROVIDER=anthropic).

The SDK retries transient failures itself (LLM_MAX_RETRIES) and applies
LLM_TIMEOUT_SECONDS. On models that support it, a request the model declines
is re-run on a fallback model server-side (`fallbacks: "default"`).
"""
from __future__ import annotations

from collections.abc import Iterator
import time

from app.ai.llm_provider import LLMProvider, traced_generate, traced_stream
from app.core.config import settings

# Models that accept server-side refusal fallbacks.
FALLBACK_MODELS = frozenset({
    "claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5",
})
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(self, max_retries: int | None = None) -> None:
        super().__init__(max_retries)
        import anthropic

        self._client = anthropic.Anthropic(
            api_key=settings.anthropic_api_key or None,  # None: SDK resolves ANTHROPIC_API_KEY / `ant auth login`
            timeout=settings.llm_timeout_seconds,
            max_retries=max(0, settings.llm_max_retries if max_retries is None else max_retries),
        )

    @property
    def model(self) -> str:
        return settings.anthropic_model

    def _params(self, system_prompt: str, user_prompt: str) -> dict:
        params = {
            "model": self.model,
            # Thinking tokens count toward max_tokens; leave room for both.
            "max_tokens": max(settings.llm_max_tokens, 16000),
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        if self.model in FALLBACK_MODELS:
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params

    @staticmethod
    def _check(message) -> None:
        if message.stop_reason == "refusal":
            raise RuntimeError("The AI provider declined to answer this request.")

    def _record(self, message, started: float) -> None:
        usage = message.usage
        self._usage(usage.input_tokens + (usage.cache_read_input_tokens or 0) + (usage.cache_creation_input_tokens or 0),
                    usage.output_tokens, started, message.model)

    @traced_generate
    def generate(self, system_prompt: str, user_prompt: str) -> str:
        started = time.perf_counter()
        message = self._client.beta.messages.create(**self._params(system_prompt, user_prompt))
        self._record(message, started)
        self._check(message)
        return "".join(block.text for block in message.content if block.type == "text").strip()

    @traced_stream
    def stream(self, system_prompt: str, user_prompt: str) -> Iterator[str]:
        started = time.perf_counter()
        with self._client.beta.messages.stream(**self._params(system_prompt, user_prompt)) as stream:
            for text in stream.text_stream:
                yield text
            message = stream.get_final_message()
        self._record(message, started)
        self._check(message)
