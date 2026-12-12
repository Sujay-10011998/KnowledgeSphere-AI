"""File conversion: every route in the catalog, safety of untrusted input, and the API."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.services.conversion import office
from app.services.conversion.engine import ConversionError, convert
from app.services.conversion.formats import FORMATS, OFFICE_ONLY, ROUTES
from test_upload import UploadTestSession, _headers, client  # noqa: F401  (fixture)

DATA = Path(__file__).parent / "data"
MARK = "Quarterly Report"
PNG_DOT = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c63f8cfc0f01f0005000201a0e2a6740000000049454e44ae426082"
)


# ---------------------------------------------------------------- sample files


def _docx() -> bytes:
    from docx import Document

    document = Document()
    document.add_heading(MARK, level=1)
    paragraph = document.add_paragraph("Revenue grew ")
    paragraph.add_run("12 percent").bold = True
    document.add_paragraph("First point", style="List Bullet")
    document.add_paragraph("Second point", style="List Bullet")
    document.add_paragraph("Step one", style="List Number")
    table = document.add_table(rows=2, cols=2)
    for (row, column), text in {(0, 0): "Metric", (0, 1): "Value", (1, 0): "Revenue", (1, 1): "120"}.items():
        table.cell(row, column).text = text
    document.add_picture(io.BytesIO(_png(40, 20)))
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _png(width=32, height=16, mode="RGBA") -> bytes:
    from PIL import Image

    image = Image.new(mode, (width, height), (30, 120, 200, 180) if mode == "RGBA" else (30, 120, 200))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def _image(fmt: str) -> bytes:
    from PIL import Image

    if fmt == "tiff":  # two pages
        pages = [Image.new("RGB", (24, 24), color) for color in ("red", "blue")]
        buffer = io.BytesIO()
        pages[0].save(buffer, "TIFF", save_all=True, append_images=pages[1:])
        return buffer.getvalue()
    image = Image.new("RGB", (24, 24), (10, 200, 90))
    buffer = io.BytesIO()
    image.save(buffer, {"jpg": "JPEG", "webp": "WEBP", "bmp": "BMP"}[fmt])
    return buffer.getvalue()


def _odf(kind: str, body: str) -> bytes:
    mime = f"application/vnd.oasis.opendocument.{kind}"
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
        'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
        'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0" '
        'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
        'xmlns:presentation="urn:oasis:names:tc:opendocument:xmlns:presentation:1.0">'
        '<office:automatic-styles><style:style style:name="B" style:family="text">'
        '<style:text-properties fo:font-weight="bold"/></style:style></office:automatic-styles>'
        f"<office:body>{body}</office:body></office:document-content>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(zipfile.ZipInfo("mimetype"), mime)
        archive.writestr("content.xml", content)
    return buffer.getvalue()


def _xlsx() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    summary = workbook.active
    summary.title = "Summary"
    summary.append(["Metric", "Value"])
    summary.append(["Revenue", 120])
    summary.append(["Formula-looking text", "=1+1"])
    data = workbook.create_sheet("Data")
    data.append(["Region", "Sales"])
    data.append(["North", 75.5])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _xls() -> bytes:
    import xlwt

    workbook = xlwt.Workbook()
    sheet = workbook.add_sheet("Summary")
    for row, values in enumerate([["Metric", "Value"], ["Revenue", 120]]):
        for column, value in enumerate(values):
            sheet.write(row, column, value)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _pptx() -> bytes:
    from pptx import Presentation
    from pptx.util import Inches

    presentation = Presentation()
    first = presentation.slides.add_slide(presentation.slide_layouts[1])
    first.shapes.title.text = "Roadmap"
    first.placeholders[1].text_frame.text = "Launch in March"
    first.shapes.add_picture(io.BytesIO(_png(60, 30)), Inches(1), Inches(5))
    second = presentation.slides.add_slide(presentation.slide_layouts[1])
    second.shapes.title.text = "Budget"
    second.placeholders[1].text_frame.text = "Revenue 120"
    buffer = io.BytesIO()
    presentation.save(buffer)
    return buffer.getvalue()


def _pdf() -> bytes:
    from app.services.conversion.documents import html_to_pdf

    return html_to_pdf(f'<h1>{MARK}</h1><p>Revenue grew 12 percent.</p><div data-break="page"><p>Page two</p></div>')


SVG = (
    b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="40" height="20">'
    b'<script>alert(1)</script><rect width="40" height="20" fill="#36c" onclick="steal()"/>'
    b'<image href="file:///C:/Windows/win.ini" width="10" height="10"/>'
    b'<image xlink:href="https://example.com/track.png" width="10" height="10"/></svg>'
)

SAMPLES: dict[str, tuple[str, bytes]] = {
    "pdf": ("report.pdf", b""),  # built lazily (needs PyMuPDF)
    "docx": ("report.docx", b""),
    "doc": ("report.doc", (DATA / "sample.doc").read_bytes()),
    "txt": ("report.txt", f"{MARK}\n\nRevenue grew 12 percent.\nCosts stayed flat.\n".encode()),
    "rtf": ("report.rtf", ("{\\rtf1\\ansi{\\fonttbl\\f0 Arial;}\\f0\\b " + MARK + "\\b0\\par Revenue grew 12 percent.\\par}").encode()),
    "odt": ("report.odt", _odf("text", (
        f'<office:text><text:h text:outline-level="1">{MARK}</text:h>'
        '<text:p>Revenue grew <text:span text:style-name="B">12 percent</text:span>.</text:p>'
        "<text:list><text:list-item><text:p>First point</text:p></text:list-item></text:list>"
        "<table:table><table:table-row><table:table-cell><text:p>Metric</text:p></table:table-cell>"
        "<table:table-cell><text:p>Value</text:p></table:table-cell></table:table-row></table:table></office:text>"
    ))),
    "md": ("report.md", f"# {MARK}\n\n**Revenue** grew 12 percent.\n\n- First\n- Second\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n<script>alert(1)</script>\n".encode()),
    "html": ("report.html", (
        f"<html><head><title>x</title><script>alert('xss')</script></head><body><h1>{MARK}</h1>"
        "<p onclick=\"steal()\">Revenue grew <b>12 percent</b>.</p>"
        "<img src=\"https://example.com/track.png\"><iframe src=\"https://example.com\"></iframe>"
        "<ul><li>First</li><li>Second</li></ul><table><tr><th>A</th></tr><tr><td>1</td></tr></table></body></html>"
    ).encode()),
    "xlsx": ("figures.xlsx", b""),
    "xls": ("figures.xls", b""),
    "csv": ("figures.csv", b"Metric,Value\r\nRevenue,120\r\nCode,007\r\n"),
    "ods": ("figures.ods", _odf("spreadsheet", (
        '<office:spreadsheet><table:table table:name="Summary">'
        '<table:table-row><table:table-cell office:value-type="string"><text:p>Metric</text:p></table:table-cell>'
        '<table:table-cell office:value-type="string"><text:p>Value</text:p></table:table-cell></table:table-row>'
        '<table:table-row><table:table-cell office:value-type="string"><text:p>Revenue</text:p></table:table-cell>'
        '<table:table-cell office:value-type="float" office:value="120"><text:p>120</text:p></table:table-cell>'
        '<table:table-cell table:number-columns-repeated="16000"/></table:table-row>'
        '<table:table-row table:number-rows-repeated="1048000"><table:table-cell/></table:table-row>'
        "</table:table></office:spreadsheet>"
    ))),
    "json": ("figures.json", json.dumps([{"Metric": "Revenue", "Value": 120}, {"Metric": "Costs", "Value": 80, "Extra": {"a": 1}}]).encode()),
    "pptx": ("deck.pptx", b""),
    "ppt": ("deck.ppt", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 512),
    "odp": ("deck.odp", _odf("presentation", (
        '<office:presentation><draw:page draw:name="p1">'
        '<draw:frame presentation:class="title"><draw:text-box><text:p>Roadmap</text:p></draw:text-box></draw:frame>'
        '<draw:frame presentation:class="outline"><draw:text-box><text:list><text:list-item><text:p>Launch in March</text:p>'
        "</text:list-item></text:list></draw:text-box></draw:frame></draw:page></office:presentation>"
    ))),
    "png": ("picture.png", b""),
    "jpg": ("picture.jpg", b""),
    "webp": ("picture.webp", b""),
    "bmp": ("picture.bmp", b""),
    "tiff": ("scan.tiff", b""),
    "svg": ("logo.svg", SVG),
}


def sample(source: str) -> tuple[str, bytes]:
    name, data = SAMPLES[source]
    if data:
        return name, data
    builders = {
        "pdf": _pdf, "docx": _docx, "xlsx": _xlsx, "xls": _xls, "pptx": _pptx,
        "png": _png, "jpg": lambda: _image("jpg"), "webp": lambda: _image("webp"),
        "bmp": lambda: _image("bmp"), "tiff": lambda: _image("tiff"),
    }
    return name, builders[source]()


# ---------------------------------------------------------------- output checks


def _text_of(target: str, data: bytes) -> str:
    """Readable text of a converted file, proving it opens in its format."""
    if target == "pdf":
        import pymupdf

        with pymupdf.open(stream=data, filetype="pdf") as document:
            assert document.page_count >= 1
            return "\n".join(page.get_text() for page in document)
    if target == "docx":
        from docx import Document

        document = Document(io.BytesIO(data))
        parts = [p.text for p in document.paragraphs]
        parts += [cell.text for table in document.tables for row in table.rows for cell in row.cells]
        return "\n".join(parts)
    if target in {"txt", "md", "html", "csv", "json"}:
        text = data.decode("utf-8-sig")
        if target == "json":
            json.loads(text)
        return text
    if target == "rtf":
        from striprtf.striprtf import rtf_to_text

        assert data.startswith(b"{\\rtf1")
        return rtf_to_text(data.decode("ascii"))
    if target == "xlsx":
        from openpyxl import load_workbook

        workbook = load_workbook(io.BytesIO(data))
        return "\n".join(str(cell.value) for sheet in workbook for row in sheet.iter_rows() for cell in row if cell.value is not None)
    if target == "xls":
        import xlrd

        book = xlrd.open_workbook(file_contents=data)
        return "\n".join(str(value) for sheet in book.sheets() for r in range(sheet.nrows) for value in sheet.row_values(r))
    if target == "ods":
        from app.services.conversion.spreadsheets import read_ods

        return "\n".join(str(value) for sheet in read_ods(data) for row in sheet.rows for value in row)
    if target == "pptx":
        from pptx import Presentation

        presentation = Presentation(io.BytesIO(data))
        return "\n".join(shape.text_frame.text for slide in presentation.slides for shape in slide.shapes if shape.has_text_frame)
    if target in {"png", "jpg", "webp", "bmp", "tiff"}:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as image:
            assert image.format == {"jpg": "JPEG"}.get(target, target.upper())
            assert image.size[0] > 0
        return ""
    raise AssertionError(f"no check for {target}")


EXPECTED_TEXT = {"document": MARK, "spreadsheet": "Revenue", "presentation": "Roadmap"}
CASES = [(source, target) for source, targets in ROUTES.items() for target in targets]


@pytest.mark.parametrize(("source", "target"), CASES, ids=[f"{s}-to-{t}" for s, t in CASES])
def test_every_conversion_in_the_catalog(source, target):
    name, data = sample(source)
    if (source, target) in OFFICE_ONLY:
        with pytest.raises(ConversionError, match="LibreOffice or Microsoft Office"):
            convert(data, name, source, target)
        return
    result = convert(data, name, source, target)
    assert result.data, "empty output"
    assert result.engine == "Built-in converter"
    if result.target == "zip":
        with zipfile.ZipFile(io.BytesIO(result.data)) as archive:
            members = archive.namelist()
            assert len(members) >= 2
            texts = [_text_of(target, archive.read(member)) for member in members]
        assert result.filename.endswith(".zip") and result.note
        text = "\n".join(texts)
    else:
        assert result.filename.endswith(FORMATS[target].extension)
        text = _text_of(target, result.data)
    category = FORMATS[source].category
    if category in EXPECTED_TEXT and target not in {"png", "jpg"}:
        assert EXPECTED_TEXT[category] in text, text[:500]


def test_untrusted_html_and_markdown_lose_scripts_and_remote_resources():
    for source in ("html", "md"):
        name, data = sample(source)
        for target in ("pdf", "docx", "txt") + (("html",) if source == "md" else ()):
            text = _text_of(target, convert(data, name, source, target).data)
            assert "steal" not in text and "example.com" not in text
            if target != "txt" and source == "html":
                assert "alert" not in text
    name, data = sample("md")
    page = convert(data, name, "md", "html").data.decode()
    assert "<script>" not in page  # raw HTML in Markdown is shown as text, never run


def test_svg_scripts_and_external_references_are_removed_before_rendering():
    from app.services.conversion.images import sanitize_svg

    cleaned = sanitize_svg(SVG).decode()
    assert "script" not in cleaned and "onclick" not in cleaned
    assert "win.ini" not in cleaned and "example.com" not in cleaned
    assert "<rect" in cleaned


def test_csv_values_keep_their_meaning_in_xlsx():
    from openpyxl import load_workbook

    data = b"Metric,Value\r\nRevenue,120\r\nCode,007\r\nInjected,\"=HYPERLINK(\"\"http://x\"\")\"\r\n"
    output = convert(data, "figures.csv", "csv", "xlsx").data
    sheet = load_workbook(io.BytesIO(output)).active
    assert sheet["B2"].value == 120  # numbers are numbers
    assert sheet["B3"].value == "007"  # leading zeros are not lost
    assert sheet["B4"].data_type == "s"  # formula-looking text stays text (no formula injection)
    assert sheet["B4"].value.startswith("=HYPERLINK")


def test_repeated_empty_ods_cells_do_not_explode():
    name, data = sample("ods")
    result = convert(data, name, "ods", "csv")
    lines = result.data.decode("utf-8-sig").strip().splitlines()
    assert lines == ["Metric,Value", "Revenue,120"]


def test_unreadable_files_report_a_clear_error():
    with pytest.raises(ConversionError, match="could not be read"):
        convert(b"PK\x03\x04 not really a zip", "broken.docx", "docx", "pdf")
    with pytest.raises(ConversionError, match="can't be converted"):
        convert(b"x", "a.txt", "txt", "xlsx")


@pytest.mark.skipif(os.environ.get("RUN_OFFICE_TESTS") != "1", reason="launches LibreOffice/Microsoft Office; set RUN_OFFICE_TESTS=1")
@pytest.mark.parametrize(("source", "target"), [("doc", "pdf"), ("docx", "pdf"), ("xlsx", "xls"), ("pptx", "ppt"), ("pptx", "png")])
def test_office_engine_conversions(monkeypatch, source, target):
    monkeypatch.setattr(office.settings, "conversion_office_engine", "auto")
    office.detect.cache_clear()
    try:
        if office.engine_name() is None:
            pytest.skip("no office suite installed")
        name, data = sample(source)
        result = convert(data, name, source, target)
        assert result.engine == office.engine_name()
        if result.target == "zip":
            with zipfile.ZipFile(io.BytesIO(result.data)) as archive:
                assert len(archive.namelist()) == 2
        elif target == "ppt":
            assert result.data.startswith(b"\xd0\xcf\x11\xe0")
        else:
            text = _text_of(target, result.data)
            assert EXPECTED_TEXT[FORMATS[source].category] in text or target == "png"
    finally:
        office.detect.cache_clear()


# ---------------------------------------------------------------- API


@pytest.fixture
def conversion_dir(tmp_path, monkeypatch):
    folder = tmp_path / "conversions"
    monkeypatch.setattr("app.services.conversion.results.settings.conversion_dir", str(folder))
    return folder


def _convert(client: TestClient, headers, name: str, data: bytes, target: str):
    return client.post("/api/v1/convert", files={"file": (name, data, "application/octet-stream")}, data={"target": target}, headers=headers)


def test_any_signed_in_user_can_convert_download_and_add_to_documents(client, conversion_dir):
    from unittest.mock import patch

    headers = _headers(client, "converter@example.com")
    formats = client.get("/api/v1/convert/formats", headers=headers)
    assert formats.status_code == 200
    sources = {fmt["key"] for category in formats.json()["categories"] for fmt in category["formats"]}
    assert sources == set(ROUTES)

    name, data = sample("docx")
    converted = _convert(client, headers, name, data, "pdf")
    assert converted.status_code == 201, converted.text
    body = converted.json()
    assert body["filename"] == "report.pdf" and body["can_add_to_documents"] is True
    assert body["engine"] == "Built-in converter" and body["note"]

    download = client.get(f"/api/v1/convert/results/{body['id']}/download", headers=headers)
    assert download.status_code == 200
    assert download.headers["content-type"] == "application/pdf"
    assert "report.pdf" in download.headers["content-disposition"]
    assert MARK in _text_of("pdf", download.content)

    with patch("app.api.v1.endpoints.upload.enqueue_document") as enqueue:
        added = client.post(f"/api/v1/convert/results/{body['id']}/documents", headers=headers)
    assert added.status_code == 201, added.text
    assert added.json()["filename"] == "report.pdf"
    enqueue.assert_called_once_with(added.json()["id"])
    documents = client.get("/api/v1/documents/", headers=headers).json()
    assert any(doc["filename"] == "report.pdf" for doc in documents)

    # Adding the same file again is reported as a duplicate, like an upload.
    with patch("app.api.v1.endpoints.upload.enqueue_document"):
        again = client.post(f"/api/v1/convert/results/{body['id']}/documents", headers=headers)
    assert again.status_code == 409 and again.json()["code"] == "duplicate"

    # The conversion is in the activity log.
    from app.models.audit_log import AuditLog

    with UploadTestSession() as db:
        assert db.query(AuditLog).filter(AuditLog.action == "file_converted").count() >= 1


def test_converted_files_are_private_to_whoever_converted_them(client, conversion_dir):
    owner = _headers(client, "owner.convert@example.com")
    other = _headers(client, "other.convert@example.com")
    body = _convert(client, owner, "notes.txt", b"Private notes", "pdf").json()
    for method, path in (
        ("get", f"/api/v1/convert/results/{body['id']}"),
        ("get", f"/api/v1/convert/results/{body['id']}/download"),
        ("post", f"/api/v1/convert/results/{body['id']}/documents"),
        ("delete", f"/api/v1/convert/results/{body['id']}"),
    ):
        assert getattr(client, method)(path, headers=other).status_code == 404
    assert client.get("/api/v1/convert/results/../../etc/passwd/download", headers=owner).status_code == 404
    assert client.delete(f"/api/v1/convert/results/{body['id']}", headers=owner).status_code == 204
    assert client.get(f"/api/v1/convert/results/{body['id']}/download", headers=owner).status_code == 404
    assert client.get("/api/v1/convert/formats").status_code == 401  # signed-in users only


def test_conversion_requests_are_validated(client, conversion_dir, monkeypatch):
    headers = _headers(client, "validate.convert@example.com")
    assert _convert(client, headers, "virus.exe", b"MZ", "pdf").status_code == 415
    assert _convert(client, headers, "notes.txt", b"hello", "xlsx").status_code == 422
    assert _convert(client, headers, "fake.pdf", b"not a pdf", "txt").status_code == 415
    assert _convert(client, headers, "empty.txt", b"", "pdf").status_code == 422
    assert _convert(client, headers, "deck.ppt", SAMPLES["ppt"][1], "pdf").status_code == 422  # needs an office suite
    monkeypatch.setattr("app.api.v1.endpoints.convert.settings.max_conversion_size_mb", 0)
    assert _convert(client, headers, "notes.txt", b"hello", "pdf").status_code == 413


def test_zip_and_rtf_results_can_be_downloaded_but_not_added_to_documents(client, conversion_dir):
    headers = _headers(client, "zip.convert@example.com")
    name, data = sample("xlsx")
    body = _convert(client, headers, name, data, "csv").json()
    assert body["filename"] == "figures-csv.zip" and body["can_add_to_documents"] is False
    assert "one CSV file per sheet" in body["note"]
    refused = client.post(f"/api/v1/convert/results/{body['id']}/documents", headers=headers)
    assert refused.status_code == 415 and "Download the file instead" in refused.json()["detail"]
    rtf = _convert(client, headers, *sample("docx"), "rtf").json()
    assert rtf["filename"] == "report.rtf" and rtf["can_add_to_documents"] is False


def test_expired_results_are_removed(client, conversion_dir, monkeypatch):
    import time as time_module

    headers = _headers(client, "expire.convert@example.com")
    body = _convert(client, headers, "notes.txt", b"Short-lived", "html").json()
    later = time_module.time() + 3 * 3600
    monkeypatch.setattr("app.services.conversion.results.time.time", lambda: later)
    assert client.get(f"/api/v1/convert/results/{body['id']}/download", headers=headers).status_code == 404
    assert not any(conversion_dir.glob(f"{body['id']}.*"))
