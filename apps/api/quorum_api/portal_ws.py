from __future__ import annotations

import asyncio
import threading
from collections import defaultdict
from typing import Any

from fastapi import WebSocket

from quorum_api.db import utcnow


class PortalConnectionManager:
    """Tracks authenticated customer portal WebSockets keyed by (tenant_id, customer_id)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._connections: dict[tuple[str, str], set[WebSocket]] = defaultdict(set)
        self._loop: asyncio.AbstractEventLoop | None = None

    async def connect(self, websocket: WebSocket, *, tenant_id: str, customer_id: str) -> None:
        await websocket.accept()
        loop = asyncio.get_running_loop()
        with self._lock:
            self._loop = loop
            self._connections[(tenant_id, customer_id)].add(websocket)

    def disconnect(self, websocket: WebSocket, *, tenant_id: str, customer_id: str) -> None:
        with self._lock:
            key = (tenant_id, customer_id)
            sockets = self._connections.get(key)
            if sockets:
                sockets.discard(websocket)
                if not sockets:
                    self._connections.pop(key, None)

    async def broadcast_case_update(
        self,
        *,
        tenant_id: str,
        customer_id: str,
        workflow_id: str,
        case_id: str,
        ticket_id: str | None,
        status: str,
        outcome_type: str | None = None,
        detail: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "type": "case_updated",
            "tenant_id": tenant_id,
            "customer_id": customer_id,
            "workflow_id": workflow_id,
            "case_id": case_id,
            "ticket_id": ticket_id,
            "status": status,
            "outcome_type": outcome_type,
            "detail": detail,
            "timestamp": utcnow().isoformat(),
        }
        with self._lock:
            targets = list(self._connections.get((tenant_id, customer_id), ()))
        stale: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect(ws, tenant_id=tenant_id, customer_id=customer_id)

    def publish_case_update_sync(
        self,
        *,
        tenant_id: str,
        customer_id: str | None,
        workflow_id: str,
        case_id: str,
        ticket_id: str | None,
        status: str,
        outcome_type: str | None = None,
        detail: str | None = None,
    ) -> None:
        if not customer_id:
            return
        with self._lock:
            loop = self._loop
            has_targets = bool(self._connections.get((tenant_id, customer_id)))
        if not has_targets or loop is None or loop.is_closed():
            return
        coro = self.broadcast_case_update(
            tenant_id=tenant_id,
            customer_id=customer_id,
            workflow_id=workflow_id,
            case_id=case_id,
            ticket_id=ticket_id,
            status=status,
            outcome_type=outcome_type,
            detail=detail,
        )
        try:
            running = asyncio.get_running_loop()
            if running is loop:
                loop.create_task(coro)
                return
        except RuntimeError:
            pass
        try:
            asyncio.run_coroutine_threadsafe(coro, loop)
        except Exception:
            pass


_PORTAL_WS_MANAGER = PortalConnectionManager()


def get_portal_ws_manager() -> PortalConnectionManager:
    return _PORTAL_WS_MANAGER
