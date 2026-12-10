from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Iterator

import redis

from app.config import settings


class CaseLockManager:
    """Redis-backed per-case lock with clean in-process fallback when Redis is absent."""

    def __init__(self) -> None:
        self._local_locks: dict[str, threading.RLock] = {}
        self._meta_lock = threading.Lock()
        self._redis: redis.Redis | None = None
        if settings.quorum_redis_url:
            try:
                client = redis.Redis.from_url(settings.quorum_redis_url, decode_responses=True)
                client.ping()
                self._redis = client
            except Exception:
                self._redis = None

    def _get_local_lock(self, key: str) -> threading.RLock:
        with self._meta_lock:
            if key not in self._local_locks:
                self._local_locks[key] = threading.RLock()
            return self._local_locks[key]

    @contextmanager
    def acquire(self, case_id: str, timeout_s: float = 15.0) -> Iterator[None]:
        lock_key = f"quorum:lock:case:{case_id}"
        if self._redis is not None:
            r_lock = self._redis.lock(lock_key, timeout=int(timeout_s) + 5, blocking_timeout=timeout_s)
            acquired = r_lock.acquire(blocking=True)
            if not acquired:
                raise TimeoutError(f"Could not acquire Redis case lock for {case_id}")
            try:
                yield
            finally:
                try:
                    r_lock.release()
                except Exception:
                    pass
            return

        local_lock = self._get_local_lock(lock_key)
        deadline = time.monotonic() + timeout_s
        while not local_lock.acquire(blocking=False):
            if time.monotonic() > deadline:
                raise TimeoutError(f"Could not acquire local case lock for {case_id}")
            time.sleep(0.02)
        try:
            yield
        finally:
            local_lock.release()


case_locks = CaseLockManager()
