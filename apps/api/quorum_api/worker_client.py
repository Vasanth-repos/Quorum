from __future__ import annotations

from celery import Celery

from quorum_api.config import settings

_non_eager_client: Celery | None = None


def get_celery_client() -> Celery:
    global _non_eager_client
    if settings.quorum_celery_always_eager:
        from quorum_worker.celery_app import celery_app as worker_celery_app

        worker_celery_app.conf.update(
            task_always_eager=True,
            task_eager_propagates=True,
        )
        return worker_celery_app

    if _non_eager_client is None:
        client = Celery(
            "quorum_api_client",
            broker=settings.effective_celery_broker_url,
            backend=settings.effective_celery_result_backend,
        )
        client.conf.update(
            task_serializer="json",
            result_serializer="json",
            accept_content=["json"],
            task_always_eager=False,
            broker_connection_retry_on_startup=False,
        )
        _non_eager_client = client
    return _non_eager_client
