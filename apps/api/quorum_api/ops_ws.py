from __future__ import annotations

import asyncio
import threading
from collections import defaultdict
from typing import Any

from fastapi import WebSocket

from quorum_api.db import utcnow


class OpsConnectionManager:
    """Tracks authenticated staff/auditor command-centre WebSockets keyed by tenant_id."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._connections: dict[str, set[WebSocket]] = defaultdict(set)
        self._loop: asyncio.AbstractEventLoop | None = None

    async def connect(self, websocket: WebSocket, *, tenant_id: str) -> None:
        await websocket.accept()
        loop = asyncio.get_running_loop()
        with self._lock:
            self._loop = loop
            self._connections[tenant_id].add(websocket)

    def disconnect(self, websocket: WebSocket, *, tenant_id: str) -> None:
        with self._lock:
            sockets = self._connections.get(tenant_id)
            if sockets:
                sockets.discard(websocket)
                if not sockets:
                    self._connections.pop(tenant_id, None)

    async def broadcast_ops_event(
        self,
        *,
        tenant_id: str,
        event_name: str,
        workflow_id: str | None = None,
        case_id: str | None = None,
        ticket_id: str | None = None,
        approval_id: str | None = None,
        status: str | None = None,
        detail: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "type": "ops_event",
            "tenant_id": tenant_id,
            "event_name": event_name,
            "workflow_id": workflow_id,
            "case_id": case_id,
            "ticket_id": ticket_id,
            "approval_id": approval_id,
            "status": status,
            "detail": detail,
            "timestamp": utcnow().isoformat(),
        }
        with self._lock:
            targets = list(self._connections.get(tenant_id, ()))
        stale: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect(ws, tenant_id=tenant_id)

    def publish_ops_event_sync(
        self,
        *,
        tenant_id: str,
        event_name: str,
        workflow_id: str | None = None,
        case_id: str | None = None,
        ticket_id: str | None = None,
        approval_id: str | None = None,
        status: str | None = None,
        detail: str | None = None,
    ) -> None:
        with self._lock:
            loop = self._loop
            has_targets = bool(self._connections.get(tenant_id))
        if not has_targets or loop is None or loop.is_closed():
            return
        coro = self.broadcast_ops_event(
            tenant_id=tenant_id,
            event_name=event_name,
            workflow_id=workflow_id,
            case_id=case_id,
            ticket_id=ticket_id,
            approval_id=approval_id,
            status=status,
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


_OPS_WS_MANAGER = OpsConnectionManager()


def get_ops_ws_manager() -> OpsConnectionManager:
    return _OPS_WS_MANAGER
