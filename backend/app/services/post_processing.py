"""Work done after a document finishes processing.

Each hook takes the document id, opens its own database session, and must not
raise: a failing hook is logged and the others still run. Hooks live in their
feature modules and are looked up by name so a missing one never breaks
processing.
"""
from __future__ import annotations

import importlib
import logging

logger = logging.getLogger(__name__)

# (module, function): run in this order after every processed document.
HOOKS: tuple[tuple[str, str], ...] = (
    ("app.services.document_enrichment", "enrich_document"),  # tags, category, summary, entities, near-duplicates
    ("app.services.saved_search_alerts", "check_new_document"),  # "notify me when a new document mentions ..."
    ("app.services.webhook_service", "document_processed"),  # webhooks: document.processed / document.failed
    ("app.services.answer_freshness", "document_changed"),  # answers citing it may be out of date
)


def run_after_processing(document_id: int) -> None:
    for module_name, function_name in HOOKS:
        try:
            module = importlib.import_module(module_name)
        except ModuleNotFoundError:
            continue
        hook = getattr(module, function_name, None)
        if hook is None:
            continue
        try:
            hook(document_id)
        except Exception:
            logger.exception("Post-processing hook %s.%s failed for document %s", module_name, function_name, document_id)
