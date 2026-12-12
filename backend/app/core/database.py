from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


is_sqlite = settings.database_url.startswith("sqlite")
engine_kwargs = {"pool_pre_ping": True}
if is_sqlite:
    # The background processing worker writes while API requests write too;
    # wait for the lock instead of failing immediately with "database is locked".
    engine_kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
else:
    # Remote Postgres (e.g. Neon): opening a TLS connection costs several
    # round trips, so keep enough warm connections for a page's parallel
    # requests, and recycle them before the server-side idle timeout drops them.
    engine_kwargs.update(
        pool_size=10,
        max_overflow=20,
        pool_recycle=300,
        pool_use_lifo=True,
    )
    if settings.database_url.startswith(("postgresql://", "postgresql+psycopg2://", "postgres://")):
        # psycopg2 runs executemany() as one round trip per row; with this
        # mode UPDATE/DELETE batches go in pages of 100 rows (INSERTs are
        # already batched). Storing a document's chunk vectors is one such batch.
        engine_kwargs["executemany_mode"] = "values_plus_batch"

engine = create_engine(settings.database_url, **engine_kwargs)

if is_sqlite and ":memory:" not in settings.database_url and settings.database_url != "sqlite://":
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _record):
        # WAL lets readers proceed while the worker holds a write lock.
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
