from pathlib import Path

from app.document_processing.extractors.base import BaseExtractor

# Marks text that includes the vision model's description (see requeue_images_without_description).
DESCRIPTION_HEADING = "Image description (AI-generated from the picture):"


class ImageExtractor(BaseExtractor):
    """What a photo, screenshot or diagram shows (vision model) plus the text in it (OCR)."""

    def extract(self, path: Path) -> str:
        from app.ai.vision import describe_image
        from app.document_processing.ocr.ocr_service import OcrUnavailable, ocr_image_bytes

        data = path.read_bytes()
        if path.suffix.lower() in {".tif", ".tiff", ".bmp", ".webp"}:
            data = _as_png(data)
        description = describe_image(data)
        try:
            text = ocr_image_bytes(data).strip()
        except OcrUnavailable:
            if not description:
                raise
            text = ""
        parts = []
        if description:
            parts.append(f"{DESCRIPTION_HEADING}\n{description}")
        if text:
            parts.append(f"Text in the image (OCR):\n{text}" if description else text)
        return "[Page 1]\n" + "\n\n".join(parts) if parts else ""


def _as_png(data: bytes) -> bytes:
    """Normalize less common formats to PNG (first frame of a multi-page TIFF)."""
    from io import BytesIO

    try:
        from PIL import Image
    except ImportError:
        return data
    with Image.open(BytesIO(data)) as image:
        buffer = BytesIO()
        image.convert("RGB").save(buffer, format="PNG")
        return buffer.getvalue()
