"""Evaluate retrieval (and optionally answers) for one user's documents.

    python -m evaluation.run_eval --user you@example.com --cases evaluation/eval_set.json
    python -m evaluation.run_eval --user you@example.com --cases evaluation/eval_set.json --answers

Retrieval-only runs make no LLM calls. --answers calls the configured LLM
once per case (and records the cost as "evaluation" usage). Reports are
written to evaluation/reports/.
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.ai.embeddings.embedding_service import EmbeddingService  # noqa: E402
from app.ai.llm_provider import get_llm_provider  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.evaluation import evaluate, find_user, load_cases  # noqa: E402
from app.services import usage_service  # noqa: E402

METRICS = [
    ("hit_rate", "Expected document retrieved"),
    ("mrr", "Mean reciprocal rank"),
    ("precision", "Retrieved documents that were expected"),
    ("decline_accuracy", "Correctly declined unanswerable questions"),
    ("answer_term_accuracy", "Answers containing the required terms"),
    ("citation_rate", "Answers with citations"),
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--user", required=True, help="Email of the user whose documents are searched")
    parser.add_argument("--cases", default=str(Path(__file__).with_name("eval_set.json")))
    parser.add_argument("--answers", action="store_true", help="Also generate and grade answers (calls the LLM)")
    parser.add_argument("--limit", type=int, default=5, help="Passages retrieved per question")
    args = parser.parse_args()

    cases = load_cases(args.cases)
    with SessionLocal() as db:
        user = find_user(db, args.user)
        report = evaluate(
            db, user, cases,
            with_answers=args.answers,
            llm_provider_factory=get_llm_provider,
            embedding_service_factory=EmbeddingService,
            limit=args.limit,
        )
        if report["usage"]:
            usage_service.record_all(db, user, [("evaluation", usage) for _operation, usage in report["usage"]])
            db.commit()

    summary = report["summary"]
    print(f"\n{summary['cases']} cases, {summary['errors']} errors, avg {summary['avg_latency_ms']} ms\n")
    for key, label in METRICS:
        value = summary[key]
        print(f"  {label:<45} {'-' if value is None else f'{value:.0%}' if key != 'mrr' else f'{value:.3f}'}")
    print()
    for case in report["cases"]:
        mark = "ERR " if case["error"] else "ok  " if case["hit"] in (True, None) and case["declined_correctly"] in (True, None) else "MISS"
        print(f"  {mark} {case['id']}: {', '.join(case['retrieved']) or '(nothing retrieved)'}")

    output = Path(__file__).with_name("reports")
    output.mkdir(exist_ok=True)
    target = output / f"eval-{datetime.now():%Y%m%d-%H%M%S}.json"
    target.write_text(json.dumps({k: v for k, v in report.items() if k != "usage"}, indent=2, default=str), encoding="utf-8")
    print(f"\nReport: {target}")
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
