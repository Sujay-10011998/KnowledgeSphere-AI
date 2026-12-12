from app.ai.embeddings.embedding_service import EmbeddingService
from app.ai.embeddings.embedding_provider import EmbeddingProvider
from app.ai.retrieval.vector_search import cosine_similarity
from app.ai.rag.rag_service import RAGService


class TestEmbeddingProvider(EmbeddingProvider):
    @property
    def dimensions(self) -> int:
        return 3

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0, 0.0] for _ in texts]


def test_embedding_service_validates_and_returns_provider_vectors():
    result = EmbeddingService(TestEmbeddingProvider()).embed(["test document"])
    assert len(result) == 1
    assert len(result[0]) == 3


def test_cosine_similarity_supports_semantic_ranking():
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == 1.0
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == 0.0


def test_rag_returns_insufficient_evidence_without_chunks():
    def no_llm():
        raise AssertionError("the LLM must not be called without evidence")

    result = RAGService(db=None, llm_provider_factory=no_llm).answer("What is the policy?", [], {})
    assert result.answer == "Insufficient evidence found in the authorized knowledge base."
    assert result.sources == []
    assert result.confidence == "none"