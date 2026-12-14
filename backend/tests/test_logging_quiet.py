import logging
import os

from app.core.logging import _DropMessages, quiet_model_libraries
from app.core.request_context import _request_log_level


def test_routine_reads_are_debug_and_changes_errors_and_slow_requests_show():
    assert _request_log_level("GET", 200, 40) == logging.DEBUG
    assert _request_log_level("OPTIONS", 200, 2) == logging.DEBUG
    assert _request_log_level("POST", 201, 40) == logging.INFO
    assert _request_log_level("GET", 200, 2500) == logging.INFO
    assert _request_log_level("GET", 401, 5) == logging.INFO
    assert _request_log_level("GET", 403, 5) == logging.WARNING
    assert _request_log_level("POST", 422, 5) == logging.WARNING
    assert _request_log_level("GET", 500, 5) == logging.ERROR


def test_alembic_dialect_notes_are_dropped_but_upgrades_kept():
    drop = _DropMessages("Context impl", "Will assume")
    make = lambda msg: logging.LogRecord("alembic.runtime.migration", logging.INFO, "", 0, msg, (), None)
    assert not drop.filter(make("Context impl SQLiteImpl."))
    assert not drop.filter(make("Will assume non-transactional DDL."))
    assert drop.filter(make("Running upgrade 0004 -> 0005, feature platform"))


def test_model_libraries_keep_only_errors():
    quiet_model_libraries()
    assert os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] == "1"
    assert logging.getLogger("huggingface_hub").getEffectiveLevel() >= logging.ERROR
    assert logging.getLogger("transformers").getEffectiveLevel() >= logging.ERROR
