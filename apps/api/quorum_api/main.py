from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from quorum_api.config import settings
from quorum_api.errors import register_exception_handlers
from quorum_api.logging import configure_logging
from quorum_api.middleware import CorrelationIdMiddleware
from quorum_api.routes_health import router as health_router
from quorum_api.routes_intake import router as intake_router
from quorum_api.routes_knowledge import router as knowledge_router
from quorum_api.routes_mcp import router as mcp_router
from quorum_api.routes_policy import router as policy_router
from quorum_api.routes_proofs import router as proofs_router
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

    app = FastAPI(
        title="Quorum Engineering Foundation API",
        version=settings.quorum_version,
        description="Phase 01 foundational API surface for Quorum.",
        openapi_url="/api/v1/openapi.json",
        docs_url="/docs",
        redoc_url="/redoc",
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
    app.include_router(security_router)
    app.include_router(intake_router)
    app.include_router(knowledge_router)
    app.include_router(policy_router)
    app.include_router(mcp_router)
    app.include_router(workflows_router)
    app.include_router(proofs_router)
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
