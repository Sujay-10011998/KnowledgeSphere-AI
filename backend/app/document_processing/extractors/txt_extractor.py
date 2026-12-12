from pathlib import Path

from app.document_processing.extractors.base import BaseExtractor


class TxtExtractor(BaseExtractor):
    def extract(self, path: Path) -> str:
        data = path.read_bytes()
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            return data.decode("utf-16", errors="replace")
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return data.decode("cp1252", errors="replace")
