from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver

from quorum_api.config import settings

_CHECKPOINTER_CACHE: dict[str, tuple[Any, Any]] = {}


def _resolve_sqlite_path(raw_path: str) -> Path:
    repo_root = Path(__file__).resolve().parents[4]
    cleaned = (raw_path or "").strip()
    path = Path(cleaned) if cleaned else (repo_root / "quorum_checkpoints.sqlite")
    if not path.is_absolute():
        # Anchor relative paths to repository root when running from repo or apps/api
        path = (repo_root / path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def get_checkpointer(checkpoint_path: str | None = None) -> Any:
    """
    Return a durable LangGraph checkpointer (PostgresSaver in PostgreSQL deployments,
    file-backed SqliteSaver for local development). Never degrades silently to MemorySaver.
    """
    db_url = settings.quorum_database_url
    if db_url.startswith("postgresql"):
        cache_key = f"postgres::{db_url}"
        if cache_key not in _CHECKPOINTER_CACHE:
            import psycopg
            from langgraph.checkpoint.postgres import PostgresSaver
            from psycopg.rows import dict_row

            conn_str = db_url.replace("postgresql+psycopg://", "postgresql://", 1)
            pg_conn = psycopg.Connection.connect(conn_str, autocommit=True, row_factory=dict_row)
            pg_saver = PostgresSaver(pg_conn)
            pg_saver.setup()
            _CHECKPOINTER_CACHE[cache_key] = (pg_saver, pg_conn)
        return _CHECKPOINTER_CACHE[cache_key][0]

    target = str(_resolve_sqlite_path(checkpoint_path or settings.quorum_langgraph_checkpoint_path))
    cache_key = f"sqlite::{target}"
    if cache_key not in _CHECKPOINTER_CACHE:
        sq_conn = sqlite3.connect(target, check_same_thread=False, timeout=30.0)
        try:
            sq_conn.execute("PRAGMA journal_mode=WAL")
            sq_conn.execute("PRAGMA synchronous=NORMAL")
        except Exception:
            pass
        sq_saver = SqliteSaver(sq_conn)
        sq_saver.setup()
        _CHECKPOINTER_CACHE[cache_key] = (sq_saver, sq_conn)
    return _CHECKPOINTER_CACHE[cache_key][0]


def reset_checkpointer() -> None:
    """Close and evict cached checkpointer connections (e.g., to simulate worker restart)."""
    for _, conn in _CHECKPOINTER_CACHE.values():
        try:
            conn.close()
        except Exception:
            pass
    _CHECKPOINTER_CACHE.clear()
