from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import logging
import threading
import time
import uuid
from typing import Any

import redis

from quorum_api.config import settings

logger = logging.getLogger("quorum.resilience.locks")

_LUA_RELEASE_SCRIPT = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""


class CaseLockAcquisitionError(RuntimeError):
    """Raised when an active distributed or local case lock cannot be acquired within timeout."""


class RedisCaseLockManager:
    """
    Distributed per-case lock manager backed by Redis (`SET NX EX` + Lua compare-and-delete)
    with automatic fallback to per-process `threading.RLock` when Redis is unavailable.
    """

    def __init__(
        self,
        redis_url: str | None = None,
        *,
        default_ttl_seconds: int = 30,
        reconnect_cooldown_seconds: float = 10.0,
    ) -> None:
        self._redis_url = redis_url
        self._default_ttl = default_ttl_seconds
        self._reconnect_cooldown = max(0.0, reconnect_cooldown_seconds)
        self._registry_lock = threading.Lock()
        self._local_locks: dict[str, threading.RLock] = {}
        self._backoff_until: float = 0.0
        self._backoff_url: str | None = None
        self._cached_client: redis.Redis | None = None  # type: ignore[type-arg]
        self._cached_url: str | None = None
        self.last_backend: str = "uninitialized"
        self.redis_fallback_count: int = 0

    def _get_local_lock(self, lock_key: str) -> threading.RLock:
        with self._registry_lock:
            if lock_key not in self._local_locks:
                self._local_locks[lock_key] = threading.RLock()
            return self._local_locks[lock_key]

    def _build_redis_client(self) -> redis.Redis:  # type: ignore[type-arg]
        url = self._redis_url or settings.quorum_redis_url
        if self._cached_client is not None and self._cached_url == url:
            return self._cached_client
        client = redis.Redis.from_url(
            url,
            socket_connect_timeout=0.35,
            socket_timeout=0.35,
            decode_responses=True,
        )
        self._cached_client = client
        self._cached_url = url
        return client

    @contextmanager
    def acquire(
        self,
        tenant_id: str,
        case_key: str,
        *,
        ttl_seconds: int | None = None,
        wait_timeout_seconds: float = 5.0,
    ) -> Iterator[dict[str, Any]]:
        """
        Acquire an exclusive lock for `(tenant_id, case_key)` in Redis when reachable,
        or fall back gracefully to a local RLock when Redis is unavailable.
        """
        full_key = f"quorum:caselock:{tenant_id}:{case_key}"
        ttl = ttl_seconds or self._default_ttl
        token = uuid.uuid4().hex
        local_lock = self._get_local_lock(full_key)
        deadline = time.monotonic() + max(0.2, wait_timeout_seconds)

        if not local_lock.acquire(timeout=max(0.2, wait_timeout_seconds)):
            raise CaseLockAcquisitionError(f"Timed out acquiring local case lock for '{full_key}'")

        used_redis = False
        client: Any = None
        active_url = self._redis_url or settings.quorum_redis_url
        has_custom_builder = "_build_redis_client" in self.__dict__
        skip_redis = (
            not has_custom_builder
            and self._backoff_url == active_url
            and time.monotonic() < self._backoff_until
        )
        try:
            if skip_redis:
                self.last_backend = "local_fallback"
                self.redis_fallback_count += 1
            else:
                try:
                    client = self._build_redis_client()
                    acquired = bool(client.set(full_key, token, nx=True, ex=ttl))
                    while not acquired and time.monotonic() < deadline:
                        time.sleep(0.05)
                        acquired = bool(client.set(full_key, token, nx=True, ex=ttl))
                    if not acquired:
                        raise CaseLockAcquisitionError(f"Timed out acquiring Redis lock '{full_key}'")
                    used_redis = True
                    self._backoff_until = 0.0
                    self.last_backend = "redis"
                except CaseLockAcquisitionError:
                    raise
                except Exception as exc:
                    self._backoff_url = active_url
                    self._backoff_until = time.monotonic() + self._reconnect_cooldown
                    self.last_backend = "local_fallback"
                    self.redis_fallback_count += 1
                    logger.warning(
                        "redis_case_lock_unavailable_fallback",
                        extra={"extra_fields": {"lock_key": full_key, "detail": str(exc)[:180]}},
                    )

            yield {"lock_key": full_key, "backend": "redis" if used_redis else "local_fallback"}
        finally:
            if used_redis and client is not None:
                try:
                    client.eval(_LUA_RELEASE_SCRIPT, 1, full_key, token)
                except Exception as exc:
                    logger.warning("Failed to release Redis lock %s safely: %s", full_key, exc)
            local_lock.release()


_lock_manager_singleton = RedisCaseLockManager()


def get_case_lock_manager() -> RedisCaseLockManager:
    return _lock_manager_singleton


@contextmanager
def acquire_case_lock(
    tenant_id: str,
    case_key: str,
    *,
    ttl_seconds: int | None = None,
    wait_timeout_seconds: float = 10.0,
) -> Iterator[dict[str, Any]]:
    with _lock_manager_singleton.acquire(
        tenant_id,
        case_key,
        ttl_seconds=ttl_seconds,
        wait_timeout_seconds=wait_timeout_seconds,
    ) as meta:
        yield meta
