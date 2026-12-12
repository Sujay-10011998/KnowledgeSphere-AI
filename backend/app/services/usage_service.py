"""Token and cost accounting for LLM calls."""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.models.llm_usage import LLMUsage

logger = logging.getLogger(__name__)

# USD per 1M tokens (input, output). The longest matching prefix wins, so
# "gpt-4o-mini-2024-07-18" is priced as gpt-4o-mini. Unknown models and local
# providers (Ollama) count tokens at no cost.
PRICING_PER_MILLION: dict[str, tuple[float, float]] = {
    # Groq paid tier (groq.com/pricing); calls on Groq's free tier cost nothing.
    "openai/gpt-oss-120b": (0.15, 0.60),
    "openai/gpt-oss-20b": (0.075, 0.30),
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "llama-3.1-8b-instant": (0.05, 0.08),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
    "claude-fable-5-2": (8.00, 40.00),
    "claude-fable-5-1": (10.00, 50.00),
    "claude-fable-5": (10.00, 50.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4": (5.00, 25.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-sonnet-4": (3.00, 15.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.00, 5.00),
}


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    name = (model or "").lower()
    match = max((prefix for prefix in PRICING_PER_MILLION if name.startswith(prefix)), key=len, default=None)
    if match is None:
        return 0.0
    input_price, output_price = PRICING_PER_MILLION[match]
    return round((input_tokens * input_price + output_tokens * output_price) / 1_000_000, 6)


def record(db: Session, user, operation: str, usage: dict | None) -> LLMUsage | None:
    """Store one call's usage (as reported by the provider). The caller commits."""
    if not usage:
        return None
    input_tokens = int(usage.get("input_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or 0)
    model = str(usage.get("model") or "unknown")
    entry = LLMUsage(
        organization_id=getattr(user, "organization_id", None),
        user_id=getattr(user, "id", None),
        operation=operation,
        provider=str(usage.get("provider") or "unknown"),
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=estimate_cost(model, input_tokens, output_tokens),
        latency_ms=int(usage.get("latency_ms") or 0),
    )
    db.add(entry)
    return entry


def record_all(db: Session, user, calls: list[tuple[str, dict]]) -> list[dict]:
    """Record several (operation, usage) pairs; return per-call summaries."""
    summaries = []
    for operation, usage in calls:
        entry = record(db, user, operation, usage)
        if entry is not None:
            summaries.append({
                "operation": operation,
                "model": entry.model,
                "input_tokens": entry.input_tokens,
                "output_tokens": entry.output_tokens,
                "cost_usd": entry.cost_usd,
            })
    return summaries
