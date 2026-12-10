from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket


class EventBroadcaster:
    """Thread-safe / asyncio-safe WebSocket broadcaster for live Glass-Box graph & timeline updates."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._recent_events: list[dict[str, Any]] = []

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._connections.discard(ws)

    async def _send_all(self, payload: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for ws in list(self._connections):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._connections.discard(ws)

    def emit_sync(self, event_type: str, data: dict[str, Any]) -> None:
        payload = {
            "event": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **data,
        }
        self._recent_events.append(payload)
        if len(self._recent_events) > 200:
            self._recent_events = self._recent_events[-200:]

        if self._loop and self._loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(self._send_all(payload), self._loop)
            except Exception:
                pass

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        return self._recent_events[-limit:]


broadcaster = EventBroadcaster()
