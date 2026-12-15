from __future__ import annotations

import threading
from typing import Any

from fastapi import HTTPException, status
from quorum_contracts import ChaosFaultName, ChaosSwitchboardOut

from quorum_api.config import settings


class ChaosSwitchboard:
    """
    Isolated development & staging fault-injection switchboard.
    Strictly disabled in production (HTTP 403 on control APIs, always False on runtime checks).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # key: (tenant_id, fault_name) -> {"remaining_hits": int | None, "note": str | None}
        self._faults: dict[tuple[str, str], dict[str, Any]] = {}

    def is_chaos_allowed(self) -> bool:
        env = settings.quorum_env.lower().strip()
        if env == "production":
            return False
        return bool(settings.quorum_chaos_switchboard_enabled)

    def assert_control_allowed(self) -> None:
        if not self.is_chaos_allowed():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Chaos fault injection is strictly disabled in production and whenever "
                    "QUORUM_CHAOS_SWITCHBOARD_ENABLED=false."
                ),
            )

    def enable_fault(
        self,
        *,
        tenant_id: str,
        fault_name: ChaosFaultName,
        remaining_hits: int | None = None,
        note: str | None = None,
    ) -> None:
        self.assert_control_allowed()
        with self._lock:
            self._faults[(tenant_id, fault_name)] = {
                "remaining_hits": remaining_hits,
                "note": note,
            }

    def disable_fault(self, *, tenant_id: str, fault_name: ChaosFaultName) -> None:
        self.assert_control_allowed()
        with self._lock:
            self._faults.pop((tenant_id, fault_name), None)

    def is_active(
        self,
        fault_name: ChaosFaultName,
        *,
        tenant_id: str | None = None,
        consume_hit: bool = False,
    ) -> bool:
        if not self.is_chaos_allowed():
            return False
        tid = tenant_id or settings.quorum_sandbox_default_tenant
        with self._lock:
            key = (tid, fault_name)
            entry = self._faults.get(key)
            if entry is None:
                return False
            hits = entry.get("remaining_hits")
            if hits is not None:
                if hits <= 0:
                    self._faults.pop(key, None)
                    return False
                if consume_hit:
                    entry["remaining_hits"] = hits - 1
                    if entry["remaining_hits"] <= 0:
                        self._faults.pop(key, None)
            return True

    def status(self, *, tenant_id: str) -> ChaosSwitchboardOut:
        with self._lock:
            active = (
                {fname: dict(meta) for (tid, fname), meta in self._faults.items() if tid == tenant_id}
                if self.is_chaos_allowed()
                else {}
            )
        return ChaosSwitchboardOut(
            environment=settings.quorum_env,
            chaos_enabled=self.is_chaos_allowed(),
            active_faults=active,
        )

    def reset(self) -> None:
        with self._lock:
            self._faults.clear()


_chaos_singleton = ChaosSwitchboard()


def get_chaos_switchboard() -> ChaosSwitchboard:
    return _chaos_singleton
