from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from sqlalchemy import JSON, DateTime, String, Text, create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import NullPool

from quorum_api.config import settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class WorkerJobRecord(Base):
    __tablename__ = "worker_jobs"

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(128), index=True)
    job_type: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="QUEUED")
    correlation_id: Mapped[str] = mapped_column(String(64), index=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SystemEventRecord(Base):
    __tablename__ = "system_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(64))
    correlation_id: Mapped[str] = mapped_column(String(64), index=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


def create_db_engine(database_url: str | None = None) -> Engine:
    url = database_url or settings.quorum_database_url
    if url.startswith("sqlite"):
        is_memory = ":memory:" in url
        pool_kwargs: dict[str, Any] = {} if is_memory else {"poolclass": NullPool}
        eng = create_engine(
            url,
            connect_args={"check_same_thread": False, "timeout": 60},
            future=True,
            **pool_kwargs,
        )

        @event.listens_for(eng, "connect")
        def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=60000")
            cursor.close()

        if not is_memory:
            try:
                raw_conn = eng.raw_connection()
                try:
                    raw_conn.cursor().execute("PRAGMA journal_mode=WAL")
                    raw_conn.cursor().execute("PRAGMA synchronous=NORMAL")
                finally:
                    raw_conn.close()
            except Exception:
                pass

        return eng
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=int(settings.quorum_db_pool_size),
        max_overflow=int(settings.quorum_db_max_overflow),
        pool_timeout=int(settings.quorum_db_pool_timeout_seconds),
        pool_recycle=int(settings.quorum_db_pool_recycle_seconds),
        future=True,
    )


engine = create_db_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def dispose_db_engine() -> None:
    """Release pooled connections cleanly during graceful application shutdown."""
    engine.dispose()


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def verify_database_connection(db_engine: Engine | None = None) -> None:
    target = db_engine or engine
    with target.connect() as conn:
        conn.execute(text("SELECT 1"))
