from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import time

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from quorum_api import db as api_db
from quorum_api.config import settings
from quorum_api.db import dispose_db_engine
from quorum_api.demo_showcase import seed_demo_showcase_cases
from quorum_api.errors import register_exception_handlers
from quorum_api.knowledge import seed_synthetic_kb_pack
from quorum_api.logging import configure_logging
from quorum_api.middleware import CorrelationIdMiddleware, get_active_in_flight_requests
from quorum_api.orchestrator.checkpointer import reset_checkpointer
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security.seed import seed_dev_demo_accounts, seed_security_directory
from quorum_api.security_db import TenantRecord
from quorum_api.routes_health import router as health_router
from quorum_api.routes_intake import router as intake_router
from quorum_api.routes_integrations import router as integrations_router
from quorum_api.routes_knowledge import router as knowledge_router
from quorum_api.routes_mcp import router as mcp_router
from quorum_api.routes_observability import router as observability_router
from quorum_api.routes_ops import router as ops_router
from quorum_api.routes_policy import router as policy_router
from quorum_api.routes_portal import router as portal_router
from quorum_api.routes_proofs import router as proofs_router
from quorum_api.routes_release import router as release_router
from quorum_api.routes_resilience import chaos_router, resilience_router
from quorum_api.routes_security import router as security_router
from quorum_api.routes_v1 import router as v1_router
from quorum_api.routes_workflows import router as workflows_router
from quorum_api.sandbox.routes_admin import router as sandbox_admin_router
from quorum_api.sandbox.routes_billing import router as sandbox_billing_router
from quorum_api.sandbox.routes_carrier import router as sandbox_carrier_router
from quorum_api.sandbox.routes_crm import router as sandbox_crm_router
from quorum_api.sandbox.routes_oms import router as sandbox_oms_router
from quorum_api.sandbox.routes_payments import router as sandbox_payments_router
from quorum_api.sandbox.routes_ticketing import router as sandbox_ticketing_router


def create_app() -> FastAPI:
    settings.validate_production_posture()
    configure_logging(service_name=settings.quorum_service_name, level=settings.quorum_log_level)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.shutting_down = False
        if settings.quorum_env.lower().strip() == "development" and settings.quorum_sandbox_enabled:
            try:
                with api_db.SessionLocal() as db:
                    if db.query(TenantRecord).count() == 0:
                        seed_security_directory(db)
                        seed_sandbox_data(db, tenant_id=settings.quorum_sandbox_default_tenant)
                        seed_synthetic_kb_pack(db, tenant_id=settings.quorum_sandbox_default_tenant)
                        seed_demo_showcase_cases(db, tenant_id=settings.quorum_sandbox_default_tenant)
                    seed_dev_demo_accounts(db, tenant_id=settings.quorum_sandbox_default_tenant)
            except Exception:
                # Non-fatal before initial migrations run (e.g., Alembic CLI/inspection)
                pass
        try:
            yield
        finally:
            application.state.shutting_down = True
            deadline = time.monotonic() + float(settings.quorum_shutdown_drain_seconds)
            while get_active_in_flight_requests() > 0 and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            reset_checkpointer()
            dispose_db_engine()

    app = FastAPI(
        title="Quorum Autonomous Support Resolution API",
        version=settings.quorum_version,
        description="Enterprise API surface for Quorum Autonomous Support Resolution Platform.",
        openapi_url="/api/v1/openapi.json",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )

    app.add_middleware(CorrelationIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(observability_router)
    app.include_router(security_router)
    app.include_router(intake_router)
    app.include_router(integrations_router)
    app.include_router(knowledge_router)
    app.include_router(policy_router)
    app.include_router(mcp_router)
    app.include_router(workflows_router)
    app.include_router(proofs_router)
    app.include_router(portal_router)
    app.include_router(ops_router)
    app.include_router(release_router)
    app.include_router(resilience_router)
    app.include_router(chaos_router)
    app.include_router(v1_router)
    app.include_router(sandbox_crm_router)
    app.include_router(sandbox_oms_router)
    app.include_router(sandbox_billing_router)
    app.include_router(sandbox_carrier_router)
    app.include_router(sandbox_ticketing_router)
    app.include_router(sandbox_payments_router)
    app.include_router(sandbox_admin_router)
    return app


app = create_app()
