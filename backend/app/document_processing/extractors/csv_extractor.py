import csv
from pathlib import Path

from app.document_processing.extractors.base import BaseExtractor


class CsvExtractor(BaseExtractor):
    def extract(self, path: Path) -> str:
        rows = []
        with path.open("r", encoding="utf-8-sig", newline="") as source:
            for row in csv.reader(source):
                values = [value.strip() for value in row]
                if any(values):
                    rows.append(" | ".join(values))
        return "\n".join(rows)