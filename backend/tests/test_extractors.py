"""Text extraction for each supported file type, including OCR."""
import json

import httpx
import pytest

from app.document_processing.chunking.text_chunker import split_text
from app.document_processing.extractors.html_extractor import HtmlExtractor
from app.document_processing.extractors.json_extractor import JsonExtractor
from app.document_processing.extractors.powerpoint_extractor import PowerPointExtractor
from app.document_processing.extractors.txt_extractor import TxtExtractor
from app.document_processing.extractors.xml_extractor import XmlExtractor
from app.document_processing.ingestion.file_registry import FILE_TYPES, get_extractor, validate_content
from app.document_processing.ocr.ocr_service import ocr_available


def test_html_keeps_visible_text_and_drops_scripts(tmp_path):
    path = tmp_path / "page.html"
    path.write_text(
        "<html><head><title>Runbook</title><style>.x{}</style><script>alert('x')</script></head>"
        "<body><h1>Restart</h1><p>Run <b>systemctl restart app</b>.</p>"
        "<table><tr><td>Port</td><td>8080</td></tr></table></body></html>",
        encoding="utf-8",
    )

    text = HtmlExtractor().extract(path)

    assert text.startswith("# Runbook")
    assert "# Restart" in text and "Run systemctl restart app." in text
    assert "Port | 8080" in text
    assert "alert" not in text and ".x{}" not in text


def test_json_is_flattened_to_searchable_paths(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"service": {"name": "api", "ports": [80, 443]}, "replicas": [{"zone": "eu"}]}), encoding="utf-8")

    lines = JsonExtractor().extract(path).splitlines()

    assert "service.name: api" in lines
    assert "service.ports: 80, 443" in lines
    assert "replicas[0].zone: eu" in lines


def test_xml_includes_paths_attributes_and_refuses_entities(tmp_path):
    path = tmp_path / "catalog.xml"
    path.write_text('<catalog><book id="b1"><title>Dune</title></book></catalog>', encoding="utf-8")
    assert XmlExtractor().extract(path).splitlines() == ["catalog/book [id=b1]", "catalog/book/title: Dune"]

    bomb = tmp_path / "bomb.xml"
    bomb.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>', encoding="utf-8")
    with pytest.raises(Exception):
        XmlExtractor().extract(bomb)


def test_powerpoint_slides_become_pages(tmp_path):
    from pptx import Presentation

    presentation = Presentation()
    for title, body in (("Roadmap", "Ship search in Q3"), ("Risks", "Hiring is behind plan")):
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = body
    path = tmp_path / "deck.pptx"
    presentation.save(path)

    text = PowerPointExtractor().extract(path)
    chunks = split_text(text, 1000, 100)

    assert "[Page 2]\nRisks\nHiring is behind plan" in text
    assert [chunk.page_number for chunk in chunks] == [1, 2]


def test_utf16_text_files_are_decoded(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_bytes("Café opening hours".encode("utf-16"))
    assert TxtExtractor().extract(path) == "Café opening hours"


def test_registry_validates_content_against_the_extension():
    assert validate_content(b"%PDF-1.7 ...", ".pdf") is None
    assert validate_content(b"hello", ".pdf") == "The file is not a valid PDF"
    assert validate_content(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest", ".doc") is None
    assert validate_content(b"binary\x00data", ".json") is not None
    assert validate_content(b"x", ".exe").startswith("Unsupported")
    assert {".pptx", ".doc", ".html", ".json", ".xml", ".png", ".jpg"} <= set(FILE_TYPES)


needs_ocr = pytest.mark.skipif(not ocr_available(), reason="no OCR engine installed")


def _text_image(text: str) -> bytes:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=420, height=120)
    page.insert_text((20, 70), text, fontsize=22)
    return page.get_pixmap(dpi=200).tobytes("png")


@needs_ocr
def test_images_are_read_with_ocr(tmp_path):
    path = tmp_path / "receipt.png"
    path.write_bytes(_text_image("Invoice total 4821 EUR"))

    text = get_extractor(path).extract(path)

    assert text.startswith("[Page 1]")
    assert "4821" in text and "Invoice" in text


@needs_ocr
def test_scanned_pdf_pages_are_ocrd(tmp_path):
    import pymupdf

    scanned = pymupdf.open()
    page = scanned.new_page(width=420, height=120)
    page.insert_image(page.rect, stream=_text_image("Warranty lasts 36 months"))  # an image, no text layer
    typed = scanned.new_page(width=420, height=120)
    typed.insert_text((20, 70), "This page has a normal text layer with enough characters.", fontsize=11)
    path = tmp_path / "scan.pdf"
    scanned.save(path)

    text = get_extractor(path).extract(path)

    assert "[Page 1]" in text and "36 months" in text
    assert "[Page 2]\nThis page has a normal text layer" in text


def _photo_bytes(fmt: str = "PNG", size=(3000, 2000)) -> bytes:
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", size, "skyblue").save(buffer, format=fmt)
    return buffer.getvalue()


def test_images_get_an_ai_description_with_the_ocr_text(tmp_path, monkeypatch):
    """A photo with no text is still searchable: the vision model says what it shows."""
    from app.ai import vision
    from app.core.config import settings
    from app.document_processing.ocr import ocr_service

    monkeypatch.setattr(settings, "image_description_enabled", True)
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "openai_base_url", "https://api.groq.com/openai/v1")
    monkeypatch.setattr(settings, "openai_api_key", "test-key")
    monkeypatch.setattr(settings, "openai_model_for_image", "qwen/qwen3.8-27b")
    monkeypatch.setattr(ocr_service, "ocr_image_bytes", lambda _data: "SALE 50%")
    sent = {}

    def fake_post(url, headers, json, timeout):
        sent.update(url=url, body=json)
        request = httpx.Request("POST", url)
        return httpx.Response(200, request=request, json={
            "choices": [{"message": {"content": "A photo of a golden retriever on a beach."}}],
        })

    monkeypatch.setattr(vision.httpx, "post", fake_post)
    path = tmp_path / "8131880.png"
    path.write_bytes(_photo_bytes())

    text = get_extractor(path).extract(path)

    assert text.startswith("[Page 1]\nImage description (AI-generated from the picture):\n")
    assert "golden retriever" in text and "Text in the image (OCR):\nSALE 50%" in text
    assert sent["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert sent["body"]["model"] == "qwen/qwen3.8-27b" and sent["body"]["reasoning_format"] == "hidden"
    image_part = sent["body"]["messages"][0]["content"][1]["image_url"]["url"]
    assert image_part.startswith("data:image/jpeg;base64,")
    # The 3000x2000 photo was scaled down before upload.
    from io import BytesIO
    import base64

    from PIL import Image

    with Image.open(BytesIO(base64.b64decode(image_part.split(",", 1)[1]))) as sent_image:
        assert max(sent_image.size) == vision.MAX_SIDE


def test_image_description_failure_keeps_the_ocr_text(tmp_path, monkeypatch):
    from app.ai import vision
    from app.core.config import settings
    from app.document_processing.ocr import ocr_service

    monkeypatch.setattr(settings, "image_description_enabled", True)
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "openai_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_max_retries", 0)
    monkeypatch.setattr(ocr_service, "ocr_image_bytes", lambda _data: "Invoice total 4821 EUR")

    def failing_post(*_args, **_kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(vision.httpx, "post", failing_post)
    path = tmp_path / "receipt.png"
    path.write_bytes(_photo_bytes(size=(200, 100)))

    assert get_extractor(path).extract(path) == "[Page 1]\nInvoice total 4821 EUR"


def test_image_description_is_skipped_when_disabled(monkeypatch):
    from app.ai import vision
    from app.core.config import settings

    monkeypatch.setattr(settings, "image_description_enabled", False)
    monkeypatch.setattr(vision.httpx, "post", lambda *_a, **_k: pytest.fail("no request expected"))
    assert vision.describe_image(_photo_bytes(size=(50, 50))) == ""


def test_images_without_a_description_are_requeued_at_startup(tmp_path, monkeypatch):
    """Images uploaded before image description existed are re-processed once."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.core.config import settings
    from app.core.database import Base
    from app.document_processing.extractors.image_extractor import DESCRIPTION_HEADING
    from app.models.document import Document
    from app.workers import document_queue

    engine = create_engine(f"sqlite:///{tmp_path / 'requeue.db'}")  # throwaway database
    Base.metadata.create_all(engine)
    stored = tmp_path / "file.bin"
    stored.write_bytes(b"x")
    rows = {
        "old.png": ("completed", "[Page 1]\nAI", str(stored)),            # OCR only: requeued
        "blank.jpg": ("completed_without_text", "", str(stored)),          # no text at all: requeued
        "new.png": ("completed", f"[Page 1]\n{DESCRIPTION_HEADING}\nA dog.", str(stored)),
        "report.pdf": ("completed", "[Page 1]\nText", str(stored)),        # not an image
        "missing.png": ("completed", "[Page 1]\nAI", str(tmp_path / "gone.png")),
        "busy.png": ("processing", "", str(stored)),                       # already in flight
    }
    with Session(engine) as session:
        for name, (status, text, path) in rows.items():
            session.add(Document(owner_id=1, filename=name, storage_path=path, status=status, extracted_text=text))
        session.commit()

        monkeypatch.setattr(settings, "image_description_enabled", False)
        assert document_queue.requeue_images_without_description(session) == []

        monkeypatch.setattr(settings, "image_description_enabled", True)
        monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
        monkeypatch.setattr(settings, "openai_api_key", "test-key")
        ids = document_queue.requeue_images_without_description(session)

        names = {session.get(Document, document_id).filename for document_id in ids}
        assert names == {"old.png", "blank.jpg"}
        assert {session.get(Document, document_id).status for document_id in ids} == {"queued"}
    engine.dispose()
