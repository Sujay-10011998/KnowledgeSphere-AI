from app.core.config import settings
from app.document_processing.chunking.text_chunker import TextChunk, split_text


class ChunkingService:
    def chunk(self, text: str) -> list[TextChunk]:
        return split_text(text, settings.chunk_size, settings.chunk_overlap)