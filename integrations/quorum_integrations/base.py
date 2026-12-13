from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class AdapterHealthStatus:
    name: str
    healthy: bool
    latency_ms: float | None = None
    detail: str | None = None


@runtime_checkable
class EnterpriseAdapter(Protocol):
    """Base protocol for external enterprise system adapters (CRM, OMS, Billing, Carrier, Payments, Ticketing)."""

    adapter_name: str

    def health_check(self) -> AdapterHealthStatus: ...
