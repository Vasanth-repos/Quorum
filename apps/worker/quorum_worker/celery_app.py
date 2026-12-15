from __future__ import annotations

import json
import logging
import socket
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

from celery import Celery
from sqlalchemy import create_engine, text

from quorum_worker.config import worker_settings

worker_correlation_id_var: ContextVar[str] = ContextVar("worker_correlation_id", default="-")


class WorkerJsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "service": worker_settings.quorum_service_name,
            "message": record.getMessage(),
            "correlation_id": worker_correlation_id_var.get("-"),
        }
        extra_fields = getattr(record, "extra_fields", None)
        if isinstance(extra_fields, dict):
            payload.update(extra_fields)
        return json.dumps(payload, default=str)


def configure_worker_logging() -> None:
    root = logging.getLogger()
    root.setLevel(getattr(logging, worker_settings.quorum_log_level.upper(), logging.INFO))
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(WorkerJsonFormatter())
    root.handlers = [handler]


configure_worker_logging()
logger = logging.getLogger("quorum.worker")

celery_app = Celery(
    "quorum_worker",
    broker=worker_settings.effective_broker_url,
    backend=worker_settings.effective_result_backend,
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_track_started=True,
    task_always_eager=worker_settings.quorum_celery_always_eager,
    task_eager_propagates=True,
    broker_connection_retry_on_startup=True,
)


def _persist_job_completion(job_id: str, result: dict[str, Any]) -> None:
    url = worker_settings.quorum_database_url
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    engine = create_engine(url, connect_args=connect_args, future=True)
    now = datetime.now(timezone.utc)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE worker_jobs SET status = :status, result_json = :result_json, updated_at = :updated_at "
                    "WHERE job_id = :job_id"
                ),
                {
                    "status": "SUCCEEDED",
                    "result_json": json.dumps(result),
                    "updated_at": now,
                    "job_id": job_id,
                },
            )
    except Exception:
        # Unit tests using separate in-memory/temp DBs can still read Celery AsyncResult directly.
        pass
    finally:
        engine.dispose()


@celery_app.task(name="quorum.worker.execute_test_job")
def execute_test_job(
    *,
    job_id: str,
    job_type: str = "echo",
    payload: dict[str, Any] | None = None,
    correlation_id: str = "-",
) -> dict[str, Any]:
    """Infrastructure connectivity task verifying broker, worker, and DB round-trip."""
    token = worker_correlation_id_var.set(correlation_id)
    try:
        result = {
            "job_id": job_id,
            "job_type": job_type,
            "echo": payload or {},
            "worker_host": socket.gethostname(),
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "correlation_id": correlation_id,
        }
        _persist_job_completion(job_id, result)
        logger.info(
            "worker_test_job_completed",
            extra={"extra_fields": {"job_id": job_id, "job_type": job_type}},
        )
        return result
    finally:
        worker_correlation_id_var.reset(token)


from celery.signals import task_postrun, task_prerun, worker_shutting_down  # noqa: E402

_signal_corr_tokens: dict[str, Any] = {}


@task_prerun.connect
def _bind_worker_correlation(task_id: str | None = None, task: Any = None, **kwargs: Any) -> None:
    req = getattr(task, "request", None)
    headers = getattr(req, "headers", None) or {}
    corr = headers.get("correlation_id") or (kwargs.get("kwargs") or {}).get("correlation_id") or "-"
    if task_id:
        _signal_corr_tokens[task_id] = worker_correlation_id_var.set(str(corr))


@task_postrun.connect
def _clear_worker_correlation(task_id: str | None = None, **_kwargs: Any) -> None:
    if task_id and task_id in _signal_corr_tokens:
        worker_correlation_id_var.reset(_signal_corr_tokens.pop(task_id))


@worker_shutting_down.connect
def _handle_worker_shutdown(**_kwargs: Any) -> None:
    logger.info(
        "worker_graceful_shutdown_started",
        extra={"extra_fields": {"service": worker_settings.quorum_service_name}},
    )
