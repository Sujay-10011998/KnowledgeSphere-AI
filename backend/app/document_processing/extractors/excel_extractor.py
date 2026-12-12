from pathlib import Path

from app.document_processing.extractors.base import BaseExtractor


class ExcelExtractor(BaseExtractor):
    def extract(self, path: Path) -> str:
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise RuntimeError("openpyxl is required for XLSX extraction") from exc

        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            sheets = []
            for worksheet in workbook.worksheets:
                rows = []
                for row in worksheet.iter_rows(values_only=True):
                    values = [str(value).strip() for value in row if value is not None]
                    if values:
                        rows.append(" | ".join(values))
                if rows:
                    sheets.append(f"[Sheet: {worksheet.title}]\n" + "\n".join(rows))
            return "\n\n".join(sheets)
        finally:
            workbook.close()