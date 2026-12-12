"""Optical character recognition for images and scanned PDF pages.

Uses RapidOCR (ONNX models bundled with the pip package: no system install)
when available, otherwise Tesseract through pytesseract. Detected text boxes
are put back into reading order: top to bottom, left to right within a line.
"""
from __future__ import annotations

import logging
import threading

from app.core.config import settings

logger = logging.getLogger(__name__)

_engine = None
_engine_name: str | None = None
_lock = threading.Lock()


class OcrUnavailable(RuntimeError):
    pass


def _load_engine():
    global _engine, _engine_name
    with _lock:
        if _engine is not None:
            return _engine
        try:
            from rapidocr_onnxruntime import RapidOCR

            _engine, _engine_name = RapidOCR(), "rapidocr"
            return _engine
        except Exception:
            logger.info("RapidOCR is unavailable; trying Tesseract", exc_info=True)
        try:
            import pytesseract

            pytesseract.get_tesseract_version()
            _engine, _engine_name = pytesseract, "tesseract"
            return _engine
        except Exception as exc:
            raise OcrUnavailable(
                "No OCR engine is installed (pip install rapidocr_onnxruntime, or install Tesseract and pytesseract)"
            ) from exc


def ocr_available() -> bool:
    if not settings.ocr_enabled:
        return False
    try:
        _load_engine()
        return True
    except OcrUnavailable:
        return False


def _join_line(boxes: list[tuple[float, float, float, float, str]]) -> str:
    """Join one line's boxes left to right. The detector sometimes returns
    overlapping boxes that both contain the characters where they overlap
    ("Warranty lasts 36" + "6 months"); drop the repeated characters."""
    text = ""
    previous_right = None
    for _top, left, _height, right, piece in sorted(boxes, key=lambda item: item[1]):
        if not text:
            text = piece
        elif previous_right is not None and left < previous_right:
            overlap = next((k for k in range(min(len(piece), len(text), 12), 0, -1) if text.endswith(piece[:k])), 0)
            text += piece[overlap:] if overlap else " " + piece
        else:
            text += " " + piece
        previous_right = right if previous_right is None else max(previous_right, right)
    return text


def _reading_order(boxes: list[tuple[float, float, float, float, str]]) -> str:
    """boxes: (top, left, height, right, text). Group boxes on the same line, then sort."""
    lines: list[list[tuple[float, float, float, float, str]]] = []
    for box in sorted(boxes, key=lambda item: (item[0], item[1])):
        top, _left, height, _right, _text = box
        if lines:
            last = lines[-1]
            last_top = sum(item[0] for item in last) / len(last)
            last_height = max(item[2] for item in last)
            if abs(top - last_top) < max(height, last_height) * 0.6:
                last.append(box)
                continue
        lines.append([box])
    # Keep the page's layout: a wide vertical gap separates parts of the page
    # (a certificate's recipient name far below the instructors line), so it
    # becomes a blank line instead of reading as a continuation of the line above.
    text = ""
    previous_bottom = previous_height = None
    for line in lines:
        top = min(item[0] for item in line)
        height = max(item[2] for item in line)
        if previous_bottom is not None:
            gap = top - previous_bottom
            text += "\n\n" if gap > max(height, previous_height) * 1.2 else "\n"
        text += _join_line(line)
        previous_bottom = max(item[0] + item[2] for item in line)
        previous_height = height
    return text


def ocr_image_bytes(data: bytes) -> str:
    """Text found in an image (PNG/JPEG/... bytes)."""
    if not settings.ocr_enabled:
        raise OcrUnavailable("OCR is turned off (OCR_ENABLED=false)")
    engine = _load_engine()
    if _engine_name == "rapidocr":
        with _lock:  # the ONNX session is not guaranteed thread-safe
            result, _elapsed = engine(data)
        boxes = []
        for points, text, score in result or []:
            if not text or not text.strip() or float(score) < 0.5:
                continue
            ys = [point[1] for point in points]
            xs = [point[0] for point in points]
            boxes.append((min(ys), min(xs), max(ys) - min(ys), max(xs), text.strip()))
        return _reading_order(boxes)
    from io import BytesIO

    from PIL import Image

    with Image.open(BytesIO(data)) as image:
        return engine.image_to_string(image).strip()
