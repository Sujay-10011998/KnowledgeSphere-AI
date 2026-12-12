"""Celery worker for document processing (TASK_QUEUE=celery).

Run a worker next to the API, from the backend folder:

    celery -A app.workers.celery_app worker --concurrency 1 --loglevel info

Concurrency 1 per worker keeps one embedding model in memory per process;
start more workers (machines or processes) to process documents in parallel.
"""
from celery import Celery
from celery.signals import worker_process_init

from app.core.config import settings
from app.core.logging import configure_logging

celery_app = Celery("knowledge_sphere", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(
    task_acks_late=True,  # a task whose worker dies is delivered again
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_track_started=True,
    broker_connection_retry_on_startup=True,
    result_expires=3600,
)


@worker_process_init.connect
def _prepare_worker(**_kwargs) -> None:
    configure_logging(settings.log_level, settings.log_format)
    from app.workers import document_queue

    # Load the embedding model before the first document arrives.
    document_queue._load_embedding_model()


@celery_app.task(name="documents.process", acks_late=True)
def process_document_task(document_id: int) -> None:
    from app.workers.document_queue import process_now

    process_now(document_id)
