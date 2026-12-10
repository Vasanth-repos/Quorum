from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from threading import Lock


@dataclass
class ChaosState:
    oms_503: bool = False
    payment_timeout: bool = False
    identity_mismatch: bool = False
    high_value_item: bool = False
    missing_order_id: bool = False
    prompt_injection: bool = False
    # Runtime circuit breaker counters
    oms_failures: int = 0
    oms_circuit_open: bool = False
    payment_timeout_injected_once: dict[str, bool] = field(default_factory=dict)
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class ChaosSwitchboard:
    """Thread-safe Chaos Switchboard controlling fault flags & circuit breakers in simulated systems."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._state = ChaosState()

    def get_flags(self) -> dict[str, object]:
        with self._lock:
            return asdict(self._state)

    def update(self, **kwargs: bool | None) -> dict[str, object]:
        with self._lock:
            for k, v in kwargs.items():
                if v is not None and hasattr(self._state, k):
                    setattr(self._state, k, bool(v))
            if kwargs.get("oms_503") is False:
                self._state.oms_failures = 0
                self._state.oms_circuit_open = False
            self._state.updated_at = datetime.now(timezone.utc).isoformat()
            return asdict(self._state)

    def reset(self) -> dict[str, object]:
        with self._lock:
            self._state = ChaosState()
            return asdict(self._state)

    def record_oms_failure(self) -> bool:
        with self._lock:
            self._state.oms_failures += 1
            if self._state.oms_failures >= 2:
                self._state.oms_circuit_open = True
            return self._state.oms_circuit_open

    def is_oms_circuit_open(self) -> bool:
        with self._lock:
            return self._state.oms_circuit_open

    def consume_payment_timeout_once(self, idempotency_key: str) -> bool:
        """Simulate transient payment API timeout on the first call for a key, then succeed on retry."""
        with self._lock:
            if not self._state.payment_timeout:
                return False
            if not self._state.payment_timeout_injected_once.get(idempotency_key, False):
                self._state.payment_timeout_injected_once[idempotency_key] = True
                return True
            return False


chaos_board = ChaosSwitchboard()
