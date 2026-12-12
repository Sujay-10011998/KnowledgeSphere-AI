from pathlib import Path

from app.document_processing.extractors.base import BaseExtractor


class PowerPointExtractor(BaseExtractor):
    """Slide text, tables and speaker notes; each slide is a page."""

    def extract(self, path: Path) -> str:
        try:
            from pptx import Presentation
        except ImportError as exc:
            raise RuntimeError("python-pptx is required for PPTX extraction") from exc
        presentation = Presentation(str(path))
        slides: list[str] = []
        for number, slide in enumerate(presentation.slides, start=1):
            lines: list[str] = []
            for shape in slide.shapes:
                lines.extend(_shape_text(shape))
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
                notes = slide.notes_slide.notes_text_frame.text.strip()
                if notes:
                    lines.append(f"Notes: {notes}")
            body = "\n".join(line for line in lines if line.strip())
            if body:
                slides.append(f"[Page {number}]\n{body}")
        return "\n\n".join(slides)


def _shape_text(shape) -> list[str]:
    lines: list[str] = []
    if hasattr(shape, "shapes"):  # group shape
        for child in shape.shapes:
            lines.extend(_shape_text(child))
        return lines
    if getattr(shape, "has_text_frame", False):
        for paragraph in shape.text_frame.paragraphs:
            text = "".join(run.text for run in paragraph.runs).strip()
            if text:
                lines.append(("  " * paragraph.level) + text)
    if getattr(shape, "has_table", False):
        for row in shape.table.rows:
            lines.append(" | ".join(cell.text.strip() for cell in row.cells))
    return lines
