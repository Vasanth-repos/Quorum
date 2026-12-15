from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from quorum_contracts import (
    LangfuseTraceSummaryOut,
    ObservabilitySummaryOut,
    TelemetryPurgeOut,
    TenantBudgetStatusOut,
    TenantBudgetUpdateRequest,
)
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import get_db
from quorum_api.dependencies import check_worker_health
from quorum_api.middleware import get_active_in_flight_requests
from quorum_api.observability import (
    get_tenant_budget_status,
    purge_expired_telemetry,
    refresh_live_gauges,
    render_prometheus_metrics,
    set_tenant_budget_limits,
)
from quorum_api.observability_db import TelemetryTraceRecord
from quorum_api.security.rbac import Principal, require_any_permission, require_permission
from quorum_api.worker_client import get_celery_client

router = APIRouter(tags=["observability"])


@router.get("/metrics", include_in_schema=False)
def prometheus_metrics(db: Session = Depends(get_db)) -> Response:
    if not settings.quorum_metrics_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Metrics endpoint disabled")
    worker_ok = check_worker_health(get_celery_client()).status == "up"
    refresh_live_gauges(db, tenant_id=settings.quorum_sandbox_default_tenant, worker_healthy=worker_ok)
    payload = render_prometheus_metrics()
    return Response(content=payload, media_type="text/plain; version=0.0.4; charset=utf-8")


@router.get("/api/v1/observability/summary", response_model=ObservabilitySummaryOut)
def observability_summary(
    principal: Principal = Depends(require_any_permission("audit:read", "ops:read")),
    db: Session = Depends(get_db),
) -> ObservabilitySummaryOut:
    worker_ok = check_worker_health(get_celery_client()).status == "up"
    snap = refresh_live_gauges(db, tenant_id=principal.tenant_id, worker_healthy=worker_ok)
    budget = get_tenant_budget_status(db, tenant_id=principal.tenant_id)
    return ObservabilitySummaryOut(
        environment=settings.quorum_env,
        prometheus_enabled=settings.quorum_metrics_enabled,
        langfuse_enabled=settings.quorum_langfuse_enabled,
        langfuse_configured=bool(
            settings.quorum_langfuse_public_key.strip() and settings.quorum_langfuse_secret_key.strip()
        ),
        langfuse_sample_rate=float(settings.quorum_langfuse_sample_rate),
        telemetry_retention_days=int(settings.quorum_telemetry_retention_days),
        queue_depth=int(snap["queue_depth"]),
        oldest_job_age_seconds=float(snap["oldest_job_age_seconds"]),
        worker_healthy=bool(snap["worker_healthy"]),
        verified_resolution_rate=float(snap["verified_resolution_rate"]),
        escalation_rate=float(snap["escalation_rate"]),
        approval_rate=float(snap["approval_rate"]),
        sla_violations_count=int(snap["sla_violations_count"]),
        verification_failures_count=int(snap["verification_failures_count"]),
        cache_hits=int(snap["cache_hits"]),
        cache_misses=int(snap["cache_misses"]),
        backpressure_rejections=int(snap["backpressure_rejections"]),
        active_in_flight_requests=get_active_in_flight_requests(),
        db_pool_info=dict(snap["db_pool_info"]),
        tenant_budget=budget,
    )


@router.get("/api/v1/observability/traces", response_model=list[LangfuseTraceSummaryOut])
def list_redacted_traces(
    limit: int = Query(default=50, ge=1, le=200),
    principal: Principal = Depends(require_any_permission("audit:read", "ops:read")),
    db: Session = Depends(get_db),
) -> list[LangfuseTraceSummaryOut]:
    rows = (
        db.query(TelemetryTraceRecord)
        .filter(TelemetryTraceRecord.tenant_id == principal.tenant_id)
        .order_by(TelemetryTraceRecord.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        LangfuseTraceSummaryOut(
            trace_id=r.trace_id,
            correlation_id=r.correlation_id,
            tenant_id=r.tenant_id,
            case_id=r.case_id,
            workflow_id=r.workflow_id,
            agent_name=r.agent_name,
            model_id=r.model_id,
            status=r.status,
            latency_ms=r.latency_ms,
            tokens_used=r.tokens_used,
            cost_usd=r.cost_usd,
            sampled_for_export=r.sampled_for_export,
            exported=r.exported,
            redacted_input_preview=r.redacted_input_preview,
            redacted_output_preview=r.redacted_output_preview,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.get("/api/v1/observability/budgets/current", response_model=TenantBudgetStatusOut)
def get_current_tenant_budget(
    principal: Principal = Depends(require_any_permission("audit:read", "ops:read", "tenants:manage")),
    db: Session = Depends(get_db),
) -> TenantBudgetStatusOut:
    return get_tenant_budget_status(db, tenant_id=principal.tenant_id)


@router.put("/api/v1/observability/budgets/current", response_model=TenantBudgetStatusOut)
def update_current_tenant_budget(
    body: TenantBudgetUpdateRequest,
    principal: Principal = Depends(require_permission("tenants:manage")),
    db: Session = Depends(get_db),
) -> TenantBudgetStatusOut:
    return set_tenant_budget_limits(
        db,
        tenant_id=principal.tenant_id,
        token_limit=body.token_limit,
        cost_limit_usd=body.cost_limit_usd,
        updated_by=principal.user_id,
    )


@router.post("/api/v1/observability/retention/purge", response_model=TelemetryPurgeOut)
def run_telemetry_retention_purge(
    retention_days: int | None = Query(default=None, ge=1, le=3650),
    _principal: Principal = Depends(require_permission("tenants:manage")),
    db: Session = Depends(get_db),
) -> TelemetryPurgeOut:
    return purge_expired_telemetry(db, retention_days=retention_days)
