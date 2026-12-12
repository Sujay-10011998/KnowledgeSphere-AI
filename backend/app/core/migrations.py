"""Schema migrations, applied at startup with Alembic.

Three cases:
- Empty database: `alembic upgrade head` creates everything.
- Database managed by Alembic: pending revisions are applied.
- Database created before Alembic (by `create_all` plus ad-hoc ALTERs):
  revision 0001 creates only its missing tables, the legacy step below adds
  the columns those ALTERs used to add, then it is upgraded like any other.
"""
from __future__ import annotations

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parents[2]
BASELINE_REVISION = "0001"


def _alembic_config(connection) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    config.attributes["connection"] = connection
    return config


def _add_legacy_columns(engine: Engine) -> None:
    """Pre-Alembic databases: add the columns added by ad-hoc ALTERs back then."""
    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())

    def columns(table: str) -> set[str]:
        return {column["name"] for column in inspector.get_columns(table)} if table in table_names else set()

    with engine.begin() as connection:
        user_columns = columns("users")
        if "avatar_filename" not in user_columns:
            connection.execute(text("ALTER TABLE users ADD COLUMN avatar_filename VARCHAR(255)"))
        if "password_auth_enabled" not in user_columns:
            connection.execute(text(
                "ALTER TABLE users ADD COLUMN password_auth_enabled BOOLEAN NOT NULL DEFAULT TRUE"
            ))
            # Accounts created through OAuth (and never registered with a
            # password) must not be able to sign in with a password.
            connection.execute(text(
                "UPDATE users SET password_auth_enabled = FALSE "
                "WHERE id IN (SELECT user_id FROM oauth_accounts) "
                "AND id NOT IN (SELECT user_id FROM audit_logs "
                "WHERE action = 'register' AND user_id IS NOT NULL)"
            ))
        chunk_columns = columns("document_chunks")
        if chunk_columns and "embedding_json" not in chunk_columns:
            connection.execute(text("ALTER TABLE document_chunks ADD COLUMN embedding_json TEXT"))
        if chunk_columns and "embedding_model" not in chunk_columns:
            connection.execute(text("ALTER TABLE document_chunks ADD COLUMN embedding_model VARCHAR(255)"))
        document_columns = columns("documents")
        if document_columns and "category" not in document_columns:
            connection.execute(text(
                "ALTER TABLE documents ADD COLUMN category VARCHAR(100) NOT NULL DEFAULT 'uncategorized'"
            ))
        for table in ("chat_sessions", "chat_messages"):
            table_columns = columns(table)
            if table_columns and "is_favorite" not in table_columns:
                connection.execute(text(
                    f"ALTER TABLE {table} ADD COLUMN is_favorite BOOLEAN NOT NULL DEFAULT FALSE"
                ))


def run_migrations(engine: Engine) -> None:
    tables = set(inspect(engine).get_table_names())
    if "alembic_version" not in tables and "users" in tables:
        logger.info("Pre-Alembic database detected; bringing it to the baseline revision")
        # Revision 0001 creates only the tables that are missing...
        with engine.begin() as connection:
            command.upgrade(_alembic_config(connection), BASELINE_REVISION)
        # ...and the tables that existed get the columns added since.
        _add_legacy_columns(engine)
    with engine.begin() as connection:
        command.upgrade(_alembic_config(connection), "head")
