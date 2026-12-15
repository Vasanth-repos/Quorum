from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any, TypeVar

from quorum_api.config import settings

T = TypeVar("T")

_FORBIDDEN_AUTHORITATIVE_NAMESPACES = frozenset(
    {
        "policy",
        "policy_decision",
        "approval",
        "approval_credential",
        "mcp_write",
        "auth",
        "rbac",
    }
)


class BoundedTTLCache:
    """
    Bounded LRU+TTL cache strictly restricted to read-only, non-authoritative metadata
    (e.g. version-keyed KB chunk searches and read-only policy pack metadata).

    NEVER cache deterministic PolicyEngine evaluations, approval credentials, RBAC checks,
    or transactional write outcomes.
    """

    def __init__(self, *, maxsize: int | None = None, default_ttl_seconds: int | None = None) -> None:
        self._lock = threading.Lock()
        self._maxsize = maxsize if maxsize is not None else max(16, int(settings.quorum_kb_cache_maxsize))
        self._default_ttl = (
            default_ttl_seconds
            if default_ttl_seconds is not None
            else max(1, int(settings.quorum_kb_cache_ttl_seconds))
        )
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def _guard_namespace(self, namespace: str) -> None:
        ns = namespace.strip().lower()
        if any(bad in ns for bad in _FORBIDDEN_AUTHORITATIVE_NAMESPACES) and ns not in (
            "kb_search",
            "policy_pack_catalog",
        ):
            raise RuntimeError(
                f"Security invariant violation: authoritative namespace '{namespace}' cannot be cached."
            )

    def get(self, namespace: str, key: str) -> Any | None:
        self._guard_namespace(namespace)
        full_key = f"{namespace}:{key}"
        now = time.monotonic()
        with self._lock:
            item = self._store.get(full_key)
            if item is None:
                self.misses += 1
                return None
            exp, value = item
            if exp < now:
                self._store.pop(full_key, None)
                self.misses += 1
                return None
            self._store.move_to_end(full_key)
            self.hits += 1
            return value

    def set(self, namespace: str, key: str, value: Any, *, ttl_seconds: int | None = None) -> None:
        self._guard_namespace(namespace)
        full_key = f"{namespace}:{key}"
        ttl = ttl_seconds if ttl_seconds is not None else self._default_ttl
        exp = time.monotonic() + max(1, ttl)
        with self._lock:
            self._store[full_key] = (exp, value)
            self._store.move_to_end(full_key)
            while len(self._store) > self._maxsize:
                self._store.popitem(last=False)

    def get_or_compute(
        self,
        namespace: str,
        key: str,
        fn: Callable[[], T],
        *,
        ttl_seconds: int | None = None,
    ) -> T:
        cached = self.get(namespace, key)
        if cached is not None:
            return cached  # type: ignore[no-any-return]
        val = fn()
        self.set(namespace, key, val, ttl_seconds=ttl_seconds)
        return val

    def invalidate_prefix(self, prefix: str) -> int:
        with self._lock:
            keys = [k for k in self._store if k.startswith(prefix)]
            for k in keys:
                self._store.pop(k, None)
            return len(keys)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self.hits = 0
            self.misses = 0

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {"hits": self.hits, "misses": self.misses, "entries": len(self._store)}


_kb_cache_singleton = BoundedTTLCache()


def get_read_only_cache() -> BoundedTTLCache:
    return _kb_cache_singleton
