from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, TypeVar

from quorum_contracts import CircuitBreakerStateOut

from quorum_api.config import settings
from quorum_api.db import utcnow

T = TypeVar("T")


class TransientAdapterError(RuntimeError):
    """Retryable transient enterprise adapter or model-provider failure (503, 429, timeout)."""


class CircuitOpenError(RuntimeError):
    """Raised immediately when an adapter/model circuit breaker is OPEN."""


class ConcurrencyLimitError(RuntimeError):
    """Raised when an adapter/model exceeds its concurrent in-flight limit."""


class DeadlineExceededError(RuntimeError):
    """Raised when an operation or retry sequence exceeds its wall-clock deadline."""


@dataclass
class RetryReport:
    attempts: int
    succeeded: bool
    elapsed_ms: int
    last_error: str | None = None


class CircuitBreaker:
    """Thread-safe CLOSED -> OPEN -> HALF_OPEN circuit breaker for external adapters & LLMs."""

    def __init__(
        self,
        service: str,
        *,
        failure_threshold: int | None = None,
        recovery_timeout_seconds: float | None = None,
    ) -> None:
        self.service = service
        self._lock = threading.Lock()
        self.state: Literal["CLOSED", "OPEN", "HALF_OPEN"] = "CLOSED"
        self.failure_count = 0
        self.opened_at: datetime | None = None
        self._opened_mono: float | None = None
        self.last_error: str | None = None
        self._failure_threshold = failure_threshold
        self._recovery_timeout_seconds = recovery_timeout_seconds

    @property
    def failure_threshold(self) -> int:
        return self._failure_threshold or int(settings.quorum_cb_failure_threshold)

    @property
    def recovery_timeout_seconds(self) -> float:
        return (
            self._recovery_timeout_seconds
            if self._recovery_timeout_seconds is not None
            else float(settings.quorum_cb_recovery_timeout_seconds)
        )

    def before_call(self) -> None:
        with self._lock:
            if self.state == "OPEN":
                elapsed = time.monotonic() - (self._opened_mono or 0.0)
                if elapsed >= self.recovery_timeout_seconds:
                    self.state = "HALF_OPEN"
                else:
                    raise CircuitOpenError(
                        f"Circuit breaker OPEN for '{self.service}' (failures={self.failure_count})"
                    )

    def record_success(self) -> None:
        with self._lock:
            self.state = "CLOSED"
            self.failure_count = 0
            self.opened_at = None
            self._opened_mono = None
            self.last_error = None

    def record_failure(self, err: str) -> None:
        with self._lock:
            self.last_error = err[:300]
            if self.state == "HALF_OPEN":
                self.state = "OPEN"
                self.opened_at = utcnow()
                self._opened_mono = time.monotonic()
                self.failure_count += 1
                return
            self.failure_count += 1
            if self.failure_count >= self.failure_threshold:
                self.state = "OPEN"
                self.opened_at = utcnow()
                self._opened_mono = time.monotonic()

    def snapshot(self) -> CircuitBreakerStateOut:
        with self._lock:
            # Refresh HALF_OPEN view deterministically without mutating lock order
            state_now = self.state
            if state_now == "OPEN" and self._opened_mono is not None:
                if (time.monotonic() - self._opened_mono) >= self.recovery_timeout_seconds:
                    state_now = "HALF_OPEN"
            return CircuitBreakerStateOut(
                service=self.service,
                state=state_now,
                failure_count=self.failure_count,
                failure_threshold=self.failure_threshold,
                opened_at=self.opened_at,
                last_error=self.last_error,
            )


class ConcurrencyLimiter:
    """Bounded in-flight concurrency guard per enterprise adapter or model endpoint."""

    def __init__(self, service: str, max_inflight: int | None = None) -> None:
        self.service = service
        self._lock = threading.Lock()
        self._inflight = 0
        self._max_inflight = max_inflight

    @property
    def max_inflight(self) -> int:
        return self._max_inflight or int(settings.quorum_adapter_concurrency_limit)

    def __enter__(self) -> ConcurrencyLimiter:
        with self._lock:
            if self._inflight >= self.max_inflight:
                raise ConcurrencyLimitError(
                    f"Concurrency limit reached for '{self.service}' ({self._inflight}/{self.max_inflight})"
                )
            self._inflight += 1
        return self

    def __exit__(self, *_exc: Any) -> None:
        with self._lock:
            self._inflight = max(0, self._inflight - 1)


_BREAKERS: dict[str, CircuitBreaker] = {}
_LIMITERS: dict[str, ConcurrencyLimiter] = {}
_REGISTRY_LOCK = threading.Lock()


def get_circuit_breaker(service: str) -> CircuitBreaker:
    with _REGISTRY_LOCK:
        if service not in _BREAKERS:
            _BREAKERS[service] = CircuitBreaker(service)
        return _BREAKERS[service]


def get_concurrency_limiter(service: str) -> ConcurrencyLimiter:
    with _REGISTRY_LOCK:
        if service not in _LIMITERS:
            _LIMITERS[service] = ConcurrencyLimiter(service)
        return _LIMITERS[service]


def list_circuit_breakers() -> list[CircuitBreakerStateOut]:
    with _REGISTRY_LOCK:
        services = sorted(set(_BREAKERS.keys()) | {"oms", "payments", "carrier", "crm", "llm_planner"})
        return [(_BREAKERS[s] if s in _BREAKERS else CircuitBreaker(s)).snapshot() for s in services]


def reset_resilience_state() -> None:
    with _REGISTRY_LOCK:
        _BREAKERS.clear()
        _LIMITERS.clear()


def retry_with_exponential_backoff(
    fn: Callable[[], T],
    *,
    service: str,
    idempotent: bool = True,
    max_retries: int | None = None,
    deadline_seconds: float | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[T, RetryReport]:
    """
    Execute `fn` guarded by ConcurrencyLimiter, CircuitBreaker, deadline, and bounded jittered backoff.
    STRICTLY caps retries at 3 for idempotent transient failures, and NEVER retries when `idempotent=False`.
    """
    breaker = get_circuit_breaker(service)
    limiter = get_concurrency_limiter(service)

    configured_max = int(settings.quorum_retry_max_attempts if max_retries is None else max_retries)
    bounded_retries = min(3, max(0, configured_max)) if idempotent else 0
    total_attempts = 1 + bounded_retries
    base_s = max(0.0, int(settings.quorum_retry_base_delay_ms) / 1000.0)
    max_s = max(base_s, int(settings.quorum_retry_max_delay_ms) / 1000.0)

    started = time.monotonic()
    last_exc: Exception | None = None

    for attempt in range(1, total_attempts + 1):
        if deadline_seconds is not None and (time.monotonic() - started) > deadline_seconds:
            raise DeadlineExceededError(f"Request deadline ({deadline_seconds}s) exceeded for '{service}'")
        breaker.before_call()
        try:
            with limiter:
                result = fn()
            breaker.record_success()
            elapsed_ms = max(1, int((time.monotonic() - started) * 1000))
            return result, RetryReport(attempts=attempt, succeeded=True, elapsed_ms=elapsed_ms)
        except TransientAdapterError as exc:
            last_exc = exc
            breaker.record_failure(str(exc))
            if attempt >= total_attempts:
                break
            cap = min(max_s, base_s * (2 ** (attempt - 1)))
            jitter_delay = random.uniform(cap * 0.25, cap) if cap > 0 else 0.0
            if deadline_seconds is not None and (
                (time.monotonic() - started) + jitter_delay > deadline_seconds
            ):
                raise DeadlineExceededError(
                    f"Request deadline ({deadline_seconds}s) exceeded during retry backoff for '{service}'"
                ) from exc
            if jitter_delay > 0:
                sleep_fn(jitter_delay)

    assert last_exc is not None
    raise last_exc
