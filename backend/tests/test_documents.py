from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf

from app.document_processing.extractors.pdf_extractor import PdfExtractor
from app.document_processing.extractors.txt_extractor import TxtExtractor
from app.document_processing.ingestion.file_registry import get_extractor

from openpyxl import Workbook


def test_txt_extraction_reads_document_evidence():
    with TemporaryDirectory() as directory:
        source = Path(directory) / "sample.txt"
        source.write_text("This is extracted document evidence.", encoding="utf-8")
        assert TxtExtractor().extract(source) == "This is extracted document evidence."


def test_csv_extractor_is_registered_and_reads_table_rows():
    with TemporaryDirectory() as directory:
        source = Path(directory) / "table.csv"
        source.write_text("Name,Value\nTerm,Seven years\n", encoding="utf-8")

        text = get_extractor(source).extract(source)

        assert "Name | Value" in text
        assert "Term | Seven years" in text


def test_xlsx_extractor_is_registered_and_reads_worksheet_values():
    with TemporaryDirectory() as directory:
        source = Path(directory) / "table.xlsx"
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = "Policy"
        worksheet.append(["Topic", "Value"])
        worksheet.append(["Retention", "Seven years"])
        workbook.save(source)

        text = get_extractor(source).extract(source)

        assert "[Sheet: Policy]" in text
        assert "Retention | Seven years" in text


def test_pdf_extractor_reads_page_text():
    with TemporaryDirectory() as directory:
        source = Path(directory) / "document.pdf"
        document = pymupdf.open()
        page = document.new_page()
        page.insert_text((72, 72), "A searchable PDF policy.")
        document.save(source)
        document.close()

        assert "A searchable PDF policy." in PdfExtractor().extract(source)