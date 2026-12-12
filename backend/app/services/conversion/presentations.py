"""Built-in presentation conversions (used when no office suite is available).

They rebuild each slide from its content - title, text, tables, pictures and
speaker notes - in a simple layout; slide design, positions and animations are
not reproduced. LibreOffice or Microsoft Office give exact results.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import html as html_lib
import io

from app.services.conversion.documents import NS, html_to_pdf, image_data_uri, read_odf_xml


@dataclass
class Slide:
    title: str = ""
    paragraphs: list[tuple[int, str]] = field(default_factory=list)  # (indent level, text)
    tables: list[list[list[str]]] = field(default_factory=list)
    images: list[bytes] = field(default_factory=list)
    notes: str = ""


def read_pptx(data: bytes) -> list[Slide]:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER

    presentation = Presentation(io.BytesIO(data))
    slides = []

    def visit(shape, slide: Slide) -> None:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            for child in shape.shapes:
                visit(child, slide)
            return
        if shape.is_placeholder and shape.placeholder_format.type in (PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE) and shape.has_text_frame:
            slide.title = slide.title or shape.text_frame.text.strip()
            return
        if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
            for paragraph in shape.text_frame.paragraphs:
                text = "".join(run.text for run in paragraph.runs).strip()
                if text:
                    slide.paragraphs.append((paragraph.level, text))
        if getattr(shape, "has_table", False) and shape.has_table:
            slide.tables.append([[cell.text.strip() for cell in row.cells] for row in shape.table.rows])
        if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
            try:
                slide.images.append(shape.image.blob)
            except (AttributeError, ValueError, KeyError):
                pass

    for source in presentation.slides:
        slide = Slide()
        for shape in source.shapes:
            visit(shape, slide)
        if source.has_notes_slide and source.notes_slide.notes_text_frame is not None:
            slide.notes = source.notes_slide.notes_text_frame.text.strip()
        slides.append(slide)
    return slides


def read_odp(data: bytes) -> list[Slide]:
    root = read_odf_xml(data)
    draw, text_ns, presentation_ns = NS["draw"], NS["text"], NS["presentation"]
    slides = []
    for page in root.iter(f"{{{draw}}}page"):
        slide = Slide()
        for frame in page.iter(f"{{{draw}}}frame"):
            if frame.getparent() is not None and frame.getparent().tag == f"{{{presentation_ns}}}notes":
                continue
            kind = frame.get(f"{{{presentation_ns}}}class", "")
            paragraphs = []
            for paragraph in frame.iter(f"{{{text_ns}}}p", f"{{{text_ns}}}h"):
                text = "".join(paragraph.itertext()).strip()
                if text:
                    depth = sum(1 for ancestor in paragraph.iterancestors(f"{{{text_ns}}}list")) - 1
                    paragraphs.append((max(depth, 0), text))
            if kind == "title" and paragraphs and not slide.title:
                slide.title = " ".join(text for _, text in paragraphs)
            else:
                slide.paragraphs.extend(paragraphs)
        notes = page.find(f"{{{presentation_ns}}}notes")
        if notes is not None:
            slide.notes = "\n".join("".join(p.itertext()).strip() for p in notes.iter(f"{{{text_ns}}}p")).strip()
        slides.append(slide)
    if not slides:
        raise ValueError("The file is not an OpenDocument presentation")
    return slides


def slides_to_pdf(slides: list[Slide]) -> bytes:
    esc = html_lib.escape
    parts = []
    for number, slide in enumerate(slides, start=1):
        body = [f"<h1>{esc(slide.title)}</h1>" if slide.title else f"<h1>Slide {number}</h1>"]
        if slide.paragraphs:
            body.append("<ul>" + "".join(
                f'<li style="margin-left:{level * 18}pt">{esc(text)}</li>' for level, text in slide.paragraphs
            ) + "</ul>")
        for table in slide.tables:
            body.append("<table>" + "".join("<tr>" + "".join(f"<td>{esc(cell)}</td>" for cell in row) + "</tr>" for row in table) + "</table>")
        for blob in slide.images:
            uri = image_data_uri(blob)
            if uri:
                body.append(f'<p><img src="{uri}" alt=""/></p>')
        if slide.notes:
            body.append(f"<p><i>Notes: {esc(slide.notes)}</i></p>")
        attribute = ' data-break="page"' if number > 1 else ""
        parts.append(f"<div{attribute}>{''.join(body)}</div>")
    return html_to_pdf("".join(parts) or "<p></p>", landscape=True, extra_css="body { font-size: 14pt; } h1 { font-size: 24pt; }")


def slides_to_pptx(slides: list[Slide]) -> bytes:
    from pptx import Presentation

    presentation = Presentation()
    for slide in slides:
        layout = presentation.slide_layouts[1]  # Title and Content
        created = presentation.slides.add_slide(layout)
        created.shapes.title.text = slide.title
        body = created.placeholders[1].text_frame
        lines = list(slide.paragraphs) + [(0, " | ".join(row)) for table in slide.tables for row in table]
        for index, (level, text) in enumerate(lines):
            paragraph = body.paragraphs[0] if index == 0 else body.add_paragraph()
            paragraph.text = text
            paragraph.level = min(level, 4)
        if slide.notes:
            created.notes_slide.notes_text_frame.text = slide.notes
    buffer = io.BytesIO()
    presentation.save(buffer)
    return buffer.getvalue()
