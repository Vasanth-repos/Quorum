from __future__ import annotations

import asyncio
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.api.routes_approvals import router as approvals_router
from app.api.routes_audit import router as audit_router
from app.api.routes_auth import router as auth_router
from app.api.routes_cases import router as cases_router
from app.api.routes_chaos import router as chaos_router
from app.api.routes_eval import router as eval_router
from app.api.websocket import broadcaster
from app.config import settings
from app.db.seed import seed_enterprise_data
from app.db.session import init_db, session_scope

_boot_lock = threading.Lock()
_bootstrapped = False


def ensure_bootstrapped() -> None:
    global _bootstrapped
    if _bootstrapped:
        return
    with _boot_lock:
        if _bootstrapped:
            return
        init_db()
        with session_scope() as db:
            seed_enterprise_data(db)
        _bootstrapped = True


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_bootstrapped()
    broadcaster.set_loop(asyncio.get_running_loop())
    yield


app = FastAPI(
    title="Quorum Autonomous Support Resolution Agent",
    version="1.0.0",
    description="PS04 Multi-Agent Support Workforce with Policy-as-Code Gate, MCP Tool Gateway, and Resolution Proof Receipts.",
    lifespan=lifespan,
)


@app.middleware("http")
async def _ensure_db_middleware(request: Request, call_next):
    ensure_bootstrapped()
    return await call_next(request)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(cases_router)
app.include_router(approvals_router)
app.include_router(chaos_router)
app.include_router(audit_router)
app.include_router(eval_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "quorum-backend"}


@app.get("/metrics")
def metrics() -> PlainTextResponse:
    return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.websocket("/ws/events")
async def websocket_events(websocket: WebSocket) -> None:
    await broadcaster.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        broadcaster.disconnect(websocket)
