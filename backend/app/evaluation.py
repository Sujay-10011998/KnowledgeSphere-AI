"""Offline evaluation of retrieval and answer quality against a labeled question set.

A case says which document(s) should answer a question and, optionally, words
the answer must contain, or that the system should decline (no evidence).
Retrieval metrics need no LLM; answer metrics call the configured provider.

Run from the backend folder:

    python -m evaluation.run_eval --user you@example.com --cases evaluation/eval_set.json
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.rag.prompt_templates import INSUFFICIENT_EVIDENCE
from app.ai.rag.rag_service import RAGService
from app.ai.retrieval.relevance import retrieve
from app.models.user import User
from app.services.knowledge_scope import load_knowledge_scope


@dataclass
class EvalCase:
    id: str
    question: str
    expected_documents: list[str] = field(default_factory=list)  # filenames (case-insensitive)
    must_include: list[str] = field(default_factory=list)  # words/phrases the answer must contain
    should_decline: bool = False  # no document answers this

    @classmethod
    def from_dict(cls, data: dict) -> "EvalCase":
        return cls(
            id=str(data.get("id") or data["question"][:40]),
            question=data["question"],
            expected_documents=[str(item) for item in data.get("expected_documents", [])],
            must_include=[str(item) for item in data.get("must_include", [])],
            should_decline=bool(data.get("should_decline", False)),
        )


@dataclass
class CaseResult:
    id: str
    question: str
    retrieved: list[str]
    hit: bool | None  # an expected document was retrieved (None: no expectation)
    reciprocal_rank: float | None
    precision: float | None  # share of retrieved documents that were expected
    declined_correctly: bool | None
    answer: str | None = None
    answer_has_terms: bool | None = None
    answer_cited: bool | None = None
    confidence: str | None = None
    latency_ms: int = 0
    error: str | None = None


def load_cases(path: str | Path) -> list[EvalCase]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data["cases"] if isinstance(data, dict) else data
    return [EvalCase.from_dict(item) for item in items]


def evaluate(
    db: Session,
    user: User,
    cases: list[EvalCase],
    *,
    with_answers: bool = False,
    llm_provider_factory=None,
    embedding_service_factory=None,
    limit: int = 5,
    progress: Callable[[int, int], None] | None = None,
) -> dict:
    """Score every case; `progress(done, total)` is called after each one (the admin page shows it)."""
    scope = load_knowledge_scope(db, user)
    results: list[CaseResult] = []
    usage: list[tuple[str, dict]] = []
    for case in cases:
        started = time.perf_counter()
        expected = {name.lower() for name in case.expected_documents}
        try:
            retrieval = retrieve(
                db, case.question, scope.chunks, filenames=scope.filenames, limit=limit,
                embedding_service_factory=embedding_service_factory,
            )
            retrieved = [scope.filenames[document_id] for document_id in retrieval.document_ids]
            rank = next((index for index, name in enumerate(retrieved, start=1) if name.lower() in expected), None)
            result = CaseResult(
                id=case.id,
                question=case.question,
                retrieved=retrieved,
                hit=(rank is not None) if expected else None,
                reciprocal_rank=(1 / rank if rank else 0.0) if expected else None,
                precision=(sum(name.lower() in expected for name in retrieved) / len(retrieved) if retrieved else 0.0) if expected else None,
                declined_correctly=(not retrieved) if case.should_decline else None,
            )
            if with_answers and llm_provider_factory is not None:
                rag = RAGService(db, llm_provider_factory=llm_provider_factory, embedding_service_factory=embedding_service_factory)
                answer = rag.answer(case.question, scope.chunks, scope.filenames)
                usage.extend(rag.usage_calls)
                text = answer.answer
                declined = text.strip() == INSUFFICIENT_EVIDENCE
                result.answer = text
                result.confidence = answer.confidence
                result.answer_cited = any(source.cited for source in answer.sources) if not declined else None
                if case.must_include:
                    lowered = text.lower()
                    result.answer_has_terms = all(term.lower() in lowered for term in case.must_include)
                if case.should_decline:
                    result.declined_correctly = declined
        except Exception as exc:  # one bad case must not stop the run
            result = CaseResult(case.id, case.question, [], None, None, None, None, error=f"{exc.__class__.__name__}: {exc}")
        result.latency_ms = int((time.perf_counter() - started) * 1000)
        results.append(result)
        if progress is not None:
            progress(len(results), len(cases))
    return {"summary": summarize(results), "cases": [asdict(item) for item in results], "usage": usage}


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 3) if values else None


def summarize(results: list[CaseResult]) -> dict:
    def pick(attribute: str) -> list:
        return [getattr(item, attribute) for item in results if getattr(item, attribute) is not None]

    return {
        "cases": len(results),
        "errors": sum(1 for item in results if item.error),
        "hit_rate": _mean([float(value) for value in pick("hit")]),
        "mrr": _mean(pick("reciprocal_rank")),
        "precision": _mean(pick("precision")),
        "decline_accuracy": _mean([float(value) for value in pick("declined_correctly")]),
        "answer_term_accuracy": _mean([float(value) for value in pick("answer_has_terms")]),
        "citation_rate": _mean([float(value) for value in pick("answer_cited")]),
        "avg_latency_ms": int(sum(item.latency_ms for item in results) / len(results)) if results else 0,
    }


def find_user(db: Session, email: str) -> User:
    user = db.scalar(select(User).where(User.email == email.lower(), User.is_deleted.is_(False)))
    if user is None:
        raise SystemExit(f"No active user with email {email}")
    return user
