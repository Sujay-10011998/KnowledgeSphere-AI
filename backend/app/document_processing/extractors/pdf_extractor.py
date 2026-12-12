import logging
from pathlib import Path

from app.core.config import settings
from app.document_processing.extractors.base import BaseExtractor

logger = logging.getLogger(__name__)
OCR_DPI = 200


class PdfExtractor(BaseExtractor):
    """Text of each page; scanned pages (little or no text layer) are OCR'd."""

    def extract(self, path: Path) -> str:
        try:
            import pymupdf
        except ImportError as exc:
            raise RuntimeError("PyMuPDF is required for PDF extraction") from exc
        from app.document_processing.ocr.ocr_service import OcrUnavailable, ocr_image_bytes

        text_parts: list[str] = []
        ocr_budget = settings.ocr_max_pages if settings.ocr_enabled else 0
        ocr_failed = False
        with pymupdf.open(path) as document:
            for page_number, page in enumerate(document, start=1):
                page_text = page.get_text("text").strip()
                if len(page_text) < settings.ocr_min_page_chars and ocr_budget > 0 and not ocr_failed:
                    try:
                        recognized = ocr_image_bytes(page.get_pixmap(dpi=OCR_DPI).tobytes("png")).strip()
                        ocr_budget -= 1
                        if len(recognized) > len(page_text):
                            page_text = recognized
                    except OcrUnavailable:
                        ocr_failed = True
                        logger.warning("Scanned pages in %s were not OCR'd: no OCR engine is available", path.name)
                    except Exception:
                        logger.warning("OCR failed on page %s of %s", page_number, path.name, exc_info=True)
                if page_text:
                    text_parts.append(f"\n[Page {page_number}]\n{page_text}")
        return "\n".join(text_parts).strip()
