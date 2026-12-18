from __future__ import annotations

import socket
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import redis
from celery import Celery
from quorum_contracts import DependencyHealth
from quorum_integrations import S3StorageClient, S3StorageConfig

from quorum_api.config import settings
from quorum_api.db import verify_database_connection


def check_database_health() -> DependencyHealth:
    started = time.perf_counter()
    try:
        verify_database_connection()
        latency = round((time.perf_counter() - started) * 1000, 2)
        return DependencyHealth(name="database", status="up", latency_ms=latency)
    except Exception as exc:
        latency = round((time.perf_counter() - started) * 1000, 2)
        return DependencyHealth(name="database", status="down", latency_ms=latency, detail=str(exc))


def check_redis_health() -> DependencyHealth:
    started = time.perf_counter()
    try:
        parsed = urlparse(settings.quorum_redis_url)
        if parsed.hostname:
            host = "127.0.0.1" if parsed.hostname == "localhost" else parsed.hostname
            port = parsed.port or 6379
            with socket.create_connection((host, port), timeout=0.25):
                pass
        client = redis.Redis.from_url(
            settings.quorum_redis_url,
            socket_connect_timeout=0.5,
            socket_timeout=0.5,
            decode_responses=True,
        )
        client.ping()
        latency = round((time.perf_counter() - started) * 1000, 2)
        return DependencyHealth(name="redis", status="up", latency_ms=latency)
    except Exception as exc:
        latency = round((time.perf_counter() - started) * 1000, 2)
        return DependencyHealth(name="redis", status="down", latency_ms=latency, detail=str(exc))


def check_s3_health() -> DependencyHealth:
    client = S3StorageClient(
        S3StorageConfig(
            endpoint_url=settings.quorum_s3_endpoint_url,
            bucket=settings.quorum_s3_bucket,
            access_key_id=settings.quorum_s3_access_key_id,
            secret_access_key=settings.quorum_s3_secret_access_key,
            region=settings.quorum_s3_region,
        )
    )
    status = client.health_check()
    return DependencyHealth(
        name="object_storage",
        status="up" if status.healthy else "down",
        latency_ms=status.latency_ms,
        detail=status.detail,
    )


def check_worker_health(celery_app: Celery) -> DependencyHealth:
    started = time.perf_counter()
    if settings.quorum_celery_always_eager:
        return DependencyHealth(name="worker", status="up", latency_ms=0.0, detail="eager_mode")
    try:
        broker_url = str(getattr(celery_app.conf, "broker_url", "") or settings.effective_celery_broker_url)
        if broker_url.startswith("redis://") or broker_url.startswith("rediss://"):
            parsed = urlparse(broker_url)
            if parsed.hostname:
                probe = redis.Redis.from_url(
                    broker_url,
                    socket_connect_timeout=0.5,
                    socket_timeout=0.5,
                )
                probe.ping()
        replies = celery_app.control.inspect(timeout=1.0).ping()
        latency = round((time.perf_counter() - started) * 1000, 2)
        if replies:
            return DependencyHealth(
                name="worker",
                status="up",
                latency_ms=latency,
                detail=f"nodes={len(replies)}",
            )
        return DependencyHealth(
            name="worker",
            status="down",
            latency_ms=latency,
            detail="No Celery workers responded to ping",
        )
    except Exception as exc:
        latency = round((time.perf_counter() - started) * 1000, 2)
        return DependencyHealth(name="worker", status="down", latency_ms=latency, detail=str(exc))


def run_dependency_probes(probes: Sequence[Callable[[], DependencyHealth]]) -> list[DependencyHealth]:
    """Execute dependency health probes concurrently while preserving order and monkeypatch callables."""
    with ThreadPoolExecutor(max_workers=max(1, len(probes))) as pool:
        futures = [pool.submit(fn) for fn in probes]
        return [fut.result() for fut in futures]
