"""Describe what an image shows, so photos and diagrams can be searched and summarized.

OCR only reads the text in an image; a photo of a dog or a chart without labels
gives OCR nothing to read. At upload time each image is also sent once to a
vision model, and its description is stored with the OCR text.

Providers:
- openai_compatible (Groq by default): OPENAI_MODEL_FOR_IMAGE at OPENAI_BASE_URL.
- anthropic: ANTHROPIC_MODEL (every current Claude model reads images).
- anything else, or IMAGE_DESCRIPTION_ENABLED=false: no description.
"""
from __future__ import annotations

import base64
from io import BytesIO
import logging

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

MAX_SIDE = 1568  # longest side sent to the model; larger images are scaled down

DESCRIBE_PROMPT = (
    "Describe this image so that someone who cannot see it can search for it, summarize it "
    "and answer questions about it.\n"
    "- First say what kind of image it is (photo, screenshot, diagram, chart, document scan, "
    "logo, illustration...).\n"
    "- Then describe the main subjects, what is happening, the setting, notable colors and objects.\n"
    "- For charts, tables and diagrams, give the title, axes or columns, and the key values or steps.\n"
    "- Quote any clearly readable text exactly.\n"
    "Write 80-250 words of plain prose. Do not add a preamble, and do not guess names of real people."
)


def _prepared(data: bytes) -> tuple[bytes, str]:
    """Scale the image down and re-encode it as JPEG (small, accepted everywhere)."""
    from PIL import Image

    with Image.open(BytesIO(data)) as image:
        image.seek(0)  # first frame of an animated GIF or multi-page TIFF
        image = image.convert("RGB")
        image.thumbnail((MAX_SIDE, MAX_SIDE))
        buffer = BytesIO()
        image.save(buffer, format="JPEG", quality=85)
        return buffer.getvalue(), "image/jpeg"


def _describe_openai_compatible(b64: str, media_type: str) -> str:
    from app.ai.llm_provider import _timeout, _with_retries, openai_compatible_configured

    if not openai_compatible_configured():
        return ""
    base_url = settings.openai_base_url.rstrip("/")
    headers = {"Content-Type": "application/json"}
    if settings.openai_api_key:
        headers["Authorization"] = f"Bearer {settings.openai_api_key}"
    body = {
        "model": settings.openai_model_for_image,
        "temperature": 0.1,
        "max_tokens": 800,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": DESCRIBE_PROMPT},
            {"type": "image_url", "image_url": {"url": f"data:{media_type};base64,{b64}"}},
        ]}],
    }
    if "groq.com" in base_url:
        body["reasoning_format"] = "hidden"  # Groq: keep the model's thinking out of the text

    def call():
        response = httpx.post(f"{base_url}/chat/completions", headers=headers, json=body, timeout=_timeout())
        response.raise_for_status()
        return response.json()

    data = _with_retries(call, "Image description request")
    return (data["choices"][0]["message"].get("content") or "").strip()


def _describe_anthropic(b64: str, media_type: str) -> str:
    import anthropic

    client = anthropic.Anthropic(
        api_key=settings.anthropic_api_key or None,
        timeout=settings.llm_timeout_seconds,
        max_retries=max(0, settings.llm_max_retries),
    )
    message = client.messages.create(
        model=settings.anthropic_model,
        max_tokens=1024,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": b64}},
            {"type": "text", "text": DESCRIBE_PROMPT},
        ]}],
    )
    return "".join(block.text for block in message.content if block.type == "text").strip()


def image_description_available() -> bool:
    """Whether uploads can currently be described (enabled, and the provider is set up)."""
    if not settings.image_description_enabled:
        return False
    provider = settings.llm_provider.strip().lower()
    if provider in {"openai_compatible", "openai-compatible", "groq", "openai"}:
        from app.ai.llm_provider import openai_compatible_configured

        return openai_compatible_configured() and bool(settings.openai_model_for_image)
    return provider in {"anthropic", "claude"}


def describe_image(data: bytes) -> str:
    """A prose description of the image, or "" when no vision model is available.

    Never raises: a failed description must not fail the upload (OCR still runs).
    """
    if not settings.image_description_enabled:
        return ""
    provider = settings.llm_provider.strip().lower()
    try:
        prepared, media_type = _prepared(data)
        b64 = base64.b64encode(prepared).decode("ascii")
        if provider in {"openai_compatible", "openai-compatible", "groq", "openai"}:
            return _describe_openai_compatible(b64, media_type)
        if provider in {"anthropic", "claude"}:
            return _describe_anthropic(b64, media_type)
    except Exception:
        logger.warning("Image description failed; keeping the OCR text only", exc_info=True)
    return ""
