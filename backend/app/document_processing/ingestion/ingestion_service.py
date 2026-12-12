from pathlib import Path

from app.document_processing.ingestion.file_registry import get_extractor


class IngestionService:
    def extract(self, path: str | Path) -> str:
        file_path = Path(path)
        if not file_path.is_file():
            raise FileNotFoundError(f"Document file not found: {file_path}")
        return get_extractor(file_path).extract(file_path)