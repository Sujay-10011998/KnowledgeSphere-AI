"""Answer quality checks: evaluation set, runs, feedback trends, worst answers.

Administrators manage a set of test questions (with the documents that should
answer them), run the evaluation in the background (app/evaluation.py) as
themselves and follow the metrics over time next to the users' ratings.
Everything is scoped to the administrator's organization (or, without one, to
their own data), like the usage report in admin.py.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import threading

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.api.v1.endpoints.admin import _require_admin, feedback_conditions, negative_feedback
from app.core.database import get_db
from app.models.chat import ChatMessage
from app.models.collaboration import AnswerFlag
from app.models.document import Document
from app.models.platform import EvalCaseRecord, EvalRun
from app.models.user import User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/quality", tags=["Answer quality"])

MAX_CASES = 200
STALE_RUN = timedelta(hours=2)  # a "running" run older than this died with its process
METRIC_KEYS = ("hit_rate", "mrr", "precision", "decline_accuracy", "answer_term_accuracy", "citation_rate", "avg_latency_ms", "cases", "errors")


class EvalCaseIn(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    expected_documents: list[str] = Field(default_factory=list, max_length=20)
    must_include: list[str] = Field(default_factory=list, max_length=20)
    should_decline: bool = False


class RunIn(BaseModel):
    with_answers: bool = False


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _case_scope(user):
    if user.organization_id is not None:
        return EvalCaseRecord.organization_id == user.organization_id
    return (EvalCaseRecord.organization_id.is_(None)) & (EvalCaseRecord.created_by == user.id)


def _run_scope(user):
    if user.organization_id is not None:
        return EvalRun.organization_id == user.organization_id
    return (EvalRun.organization_id.is_(None)) & (EvalRun.created_by == user.id)


def _clean_list(values: list[str]) -> list[str]:
    cleaned: list[str] = []
    for value in values:
        item = value.strip()
        if item and item.lower() not in {existing.lower() for existing in cleaned}:
            cleaned.append(item[:500])
    return cleaned


def _case_out(record: EvalCaseRecord) -> dict:
    return {
        "id": record.id,
        "question": record.question,
        "expected_documents": record.expected_documents or [],
        "must_include": record.must_include or [],
        "should_decline": record.should_decline,
        "created_at": record.created_at,
    }


def _run_out(run: EvalRun, *, with_cases: bool = False) -> dict:
    status = run.status
    started = _as_utc(run.started_at)
    if status == "running" and started is not None and _now() - started > STALE_RUN:
        status = "failed"
    metrics = dict(run.metrics or {})
    result = {
        "id": run.id,
        "status": status,
        "with_answers": run.with_answers,
        "metrics": {key: metrics.get(key) for key in METRIC_KEYS},
        "progress": metrics.get("progress"),
        "error": run.error if status == run.status else (run.error or "The run was interrupted"),
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "created_by": run.created_by,
    }
    if with_cases:
        result["cases"] = run.cases or []
    return result


# ------------------------------------------------------------------ cases
@router.get("/cases")
def list_cases(db: Session = Depends(get_db), user=Depends(current_user)):
    _require_admin(user)
    records = db.scalars(select(EvalCaseRecord).where(_case_scope(user)).order_by(EvalCaseRecord.id)).all()
    return [_case_out(record) for record in records]


@router.post("/cases", status_code=201)
def create_case(payload: EvalCaseIn, db: Session = Depends(get_db), user=Depends(current_user)):
    _require_admin(user)
    count = db.scalar(select(func.count(EvalCaseRecord.id)).where(_case_scope(user))) or 0
    if count >= MAX_CASES:
        raise HTTPException(409, f"The evaluation set is limited to {MAX_CASES} questions")
    record = EvalCaseRecord(
        organization_id=user.organization_id,
        created_by=user.id,
        question=payload.question.strip(),
        expected_documents=_clean_list(payload.expected_documents),
        must_include=_clean_list(payload.must_include),
        should_decline=payload.should_decline,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return _case_out(record)


def _get_case(db: Session, user, case_id: int) -> EvalCaseRecord:
    record = db.scalar(select(EvalCaseRecord).where(EvalCaseRecord.id == case_id, _case_scope(user)))
    if record is None:
        raise HTTPException(404, "Test question not found")
    return record


@router.put("/cases/{case_id}")
def update_case(case_id: int, payload: EvalCaseIn, db: Session = Depends(get_db), user=Depends(current_user)):
    _require_admin(user)
    record = _get_case(db, user, case_id)
    record.question = payload.question.strip()
    record.expected_documents = _clean_list(payload.expected_documents)
    record.must_include = _clean_list(payload.must_include)
    record.should_decline = payload.should_decline
    db.commit()
    db.refresh(record)
    return _case_out(record)


@router.delete("/cases/{case_id}", status_code=204)
def delete_case(case_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    _require_admin(user)
    db.delete(_get_case(db, user, case_id))
    db.commit()
    return Response(status_code=204)


@router.get("/document-names")
def document_names(db: Session = Depends(get_db), user=Depends(current_user)):
    """File names the expected-document field can suggest."""
    _require_admin(user)
    scope = (Document.organization_id == user.organization_id) if user.organization_id is not None else (Document.owner_id == user.id)
    names = db.scalars(
        select(Document.filename).where(scope, Document.is_deleted.is_(False)).distinct().order_by(Document.filename).limit(1000)
    ).all()
    return names


# ------------------------------------------------------------------- runs
def _factories(with_answers: bool):
    """(embedding service factory, LLM provider factory or None); tests replace this."""
    from app.ai.embeddings.embedding_service import EmbeddingService
    from app.ai.llm_provider import get_llm_provider

    return EmbeddingService, (get_llm_provider if with_answers else None)


def run_evaluation(run_id: int, user_id: int) -> None:
    """Evaluate the set as the admin who started the run and store the result. Never raises."""
    from app.core import database
    from app.evaluation import EvalCase, evaluate
    from app.services import usage_service

    def save_progress(done: int, total: int) -> None:
        try:
            with database.SessionLocal() as progress_db:
                progress_db.execute(update(EvalRun).where(EvalRun.id == run_id).values(
                    metrics={"progress": {"done": done, "total": total}},
                ))
                progress_db.commit()
        except Exception:
            logger.debug("Could not save evaluation progress", exc_info=True)

    with database.SessionLocal() as db:
        run = db.get(EvalRun, run_id)
        if run is None:
            return
        try:
            user = db.get(User, user_id)
            if user is None:
                raise RuntimeError("The administrator who started this run no longer exists")
            records = db.scalars(select(EvalCaseRecord).where(_case_scope(user)).order_by(EvalCaseRecord.id)).all()
            cases = [
                EvalCase(
                    id=str(record.id),
                    question=record.question,
                    expected_documents=list(record.expected_documents or []),
                    must_include=list(record.must_include or []),
                    should_decline=bool(record.should_decline),
                )
                for record in records
            ]
            with_answers = bool(run.with_answers)
            embedding_factory, llm_factory = _factories(with_answers)
            report = evaluate(
                db, user, cases, with_answers=with_answers,
                llm_provider_factory=llm_factory, embedding_service_factory=embedding_factory,
                progress=save_progress,
            )
            db.rollback()  # drop anything retrieval left pending; reload the run
            run = db.get(EvalRun, run_id)
            if report.get("usage"):
                usage_service.record_all(db, user, [("evaluation", usage) for _operation, usage in report["usage"]])
            run.metrics = report["summary"]
            run.cases = report["cases"]
            run.status = "completed"
            run.error = None
            run.finished_at = _now()
            db.commit()
        except Exception as exc:
            logger.exception("Evaluation run %s failed", run_id)
            db.rollback()
            run = db.get(EvalRun, run_id)
            if run is not None:
                run.status = "failed"
                run.error = f"{exc.__class__.__name__}: {exc}"[:1000]
                run.finished_at = _now()
                db.commit()


def _launch(run_id: int, user_id: int) -> None:
    threading.Thread(target=run_evaluation, args=(run_id, user_id), name=f"eval-run-{run_id}", daemon=True).start()


@router.post("/runs", status_code=202)
def start_run(payload: RunIn, db: Session = Depends(get_db), user=Depends(current_user)):
    """Run the evaluation set in the background. `with_answers` also generates answers (uses LLM tokens)."""
    _require_admin(user)
    count = db.scalar(select(func.count(EvalCaseRecord.id)).where(_case_scope(user))) or 0
    if not count:
        raise HTTPException(409, "Add at least one test question first")
    running = db.scalars(select(EvalRun).where(_run_scope(user), EvalRun.status == "running")).all()
    if any(_now() - (_as_utc(item.started_at) or _now()) <= STALE_RUN for item in running):
        raise HTTPException(409, "An evaluation is already running")
    for item in running:  # interrupted runs
        item.status = "failed"
        item.error = item.error or "The run was interrupted"
        item.finished_at = item.finished_at or _now()
    run = EvalRun(
        organization_id=user.organization_id,
        created_by=user.id,
        status="running",
        with_answers=payload.with_answers,
        metrics={"progress": {"done": 0, "total": count}},
        cases=[],
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    _launch(run.id, user.id)
    return _run_out(run)


@router.get("/runs")
def list_runs(
    limit: int = Query(default=30, ge=1, le=200),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """Recent runs, oldest first (ready for a trend chart); per-case results are left out."""
    _require_admin(user)
    runs = db.scalars(select(EvalRun).where(_run_scope(user)).order_by(EvalRun.id.desc()).limit(limit)).all()
    return [_run_out(run) for run in reversed(runs)]


@router.get("/runs/{run_id}")
def get_run(run_id: int, db: Session = Depends(get_db), user=Depends(current_user)):
    _require_admin(user)
    run = db.scalar(select(EvalRun).where(EvalRun.id == run_id, _run_scope(user)))
    if run is None:
        raise HTTPException(404, "Evaluation run not found")
    return _run_out(run, with_cases=True)


# --------------------------------------------------------------- overview
@router.get("/overview")
def overview(
    days: int = Query(default=30, ge=1, le=365),
    limit: int = Query(default=10, ge=1, le=50),
    db: Session = Depends(get_db),
    user=Depends(current_user),
):
    """Ratings per day, satisfaction, open flags, the latest run and the worst-rated answers."""
    _require_admin(user)
    since = _now() - timedelta(days=days)
    base = feedback_conditions(user, since)
    day = func.date(ChatMessage.feedback_at)
    per_day: dict[str, dict] = {}
    for value, feedback, count in db.execute(
        select(day, ChatMessage.feedback, func.count(ChatMessage.id)).where(*base).group_by(day, ChatMessage.feedback)
    ).all():
        entry = per_day.setdefault(str(value), {"day": str(value), "up": 0, "down": 0})
        if feedback in ("up", "down"):
            entry[feedback] += int(count)
    by_day = []
    for key in sorted(per_day):
        entry = per_day[key]
        rated = entry["up"] + entry["down"]
        by_day.append({**entry, "satisfaction": round(entry["up"] / rated, 3) if rated else None})
    up = sum(item["up"] for item in by_day)
    down = sum(item["down"] for item in by_day)

    flag_scope = (AnswerFlag.organization_id == user.organization_id) if user.organization_id is not None else (AnswerFlag.user_id == user.id)
    open_flags = db.scalar(select(func.count(AnswerFlag.id)).where(flag_scope, AnswerFlag.status == "open")) or 0
    latest = db.scalar(select(EvalRun).where(_run_scope(user), EvalRun.status == "completed").order_by(EvalRun.id.desc()).limit(1))
    current = db.scalar(select(EvalRun).where(_run_scope(user)).order_by(EvalRun.id.desc()).limit(1))
    return {
        "days": days,
        "feedback": {
            "up": up,
            "down": down,
            "satisfaction": round(up / (up + down), 3) if up + down else None,
            "by_day": by_day,
        },
        "open_flags": open_flags,
        "cases": db.scalar(select(func.count(EvalCaseRecord.id)).where(_case_scope(user))) or 0,
        "latest_run": _run_out(latest) if latest else None,
        "current_run": _run_out(current) if current else None,
        "worst_answers": negative_feedback(db, user, since, limit, include_sources=True),
    }
