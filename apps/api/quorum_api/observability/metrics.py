from __future__ import annotations

import re
import threading
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import WorkerJobRecord, engine
from quorum_api.intake_db import IntakeTicketRecord
from quorum_api.observability.cache import get_read_only_cache
from quorum_api.orchestrator_db import WorkflowRunRecord
from quorum_api.policy_db import ApprovalRequestRecord
from quorum_api.resilience.primitives import list_circuit_breakers

FORBIDDEN_HIGH_CARDINALITY_LABELS = frozenset(
    {
        "customer_id",
        "user_id",
        "email",
        "phone",
        "otp",
        "case_id",
        "ticket_id",
        "workflow_id",
        "token",
        "secret",
        "correlation_id",
        "request_id",
        "trace_id",
    }
)


def assert_low_cardinality_labels(label_names: Iterable[str]) -> None:
    bad = [lbl for lbl in label_names if lbl.strip().lower() in FORBIDDEN_HIGH_CARDINALITY_LABELS]
    if bad:
        raise ValueError(
            f"High-cardinality or PII metric label(s) rejected by Quorum telemetry policy: {bad}"
        )


QUORUM_REGISTRY = CollectorRegistry(auto_describe=True)

_SEGMENT_ID_RE = re.compile(
    r"^(?:[0-9a-fA-F-]{8,}|[A-Z]{2,5}-[A-Z0-9-]{4,}|#\d+|\d+|CUST-\d+|ORD-\d+|TKT-[A-Z0-9-]+)$"
)


def normalize_route(path: str) -> str:
    """Collapse resource IDs in HTTP paths so Prometheus `route` labels stay bounded."""
    if not path:
        return "/"
    parts = []
    for seg in path.split("/"):
        if not seg:
            continue
        if _SEGMENT_ID_RE.match(seg):
            parts.append("{id}")
        else:
            parts.append(seg)
    return "/" + "/".join(parts)


HTTP_REQUESTS_TOTAL = Counter(
    "quorum_http_requests_total",
    "Total HTTP requests processed by Quorum API",
    ["method", "route", "status_class"],
    registry=QUORUM_REGISTRY,
)
HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "quorum_http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
    registry=QUORUM_REGISTRY,
)
ACTIVE_IN_FLIGHT_REQUESTS = Gauge(
    "quorum_active_in_flight_requests",
    "Current active HTTP requests inside Quorum API",
    registry=QUORUM_REGISTRY,
)
BACKPRESSURE_REJECTIONS_TOTAL = Counter(
    "quorum_backpressure_rejections_total",
    "Total requests rejected due to concurrency/backpressure saturation",
    ["resource"],
    registry=QUORUM_REGISTRY,
)
MCP_TOOL_CALLS_TOTAL = Counter(
    "quorum_mcp_tool_calls_total",
    "Total MCP tool calls evaluated/executed",
    ["tool_name", "tier", "status"],
    registry=QUORUM_REGISTRY,
)
MCP_TOOL_DURATION_SECONDS = Histogram(
    "quorum_mcp_tool_duration_seconds",
    "MCP tool gateway execution duration in seconds",
    ["tool_name"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 3.0, 10.0),
    registry=QUORUM_REGISTRY,
)
MODEL_REQUESTS_TOTAL = Counter(
    "quorum_model_requests_total",
    "Total LLM invocations by agent, model, and status",
    ["agent", "model", "status"],
    registry=QUORUM_REGISTRY,
)
MODEL_LATENCY_SECONDS = Histogram(
    "quorum_model_latency_seconds",
    "LLM invocation latency in seconds",
    ["agent", "model"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 30.0),
    registry=QUORUM_REGISTRY,
)
MODEL_TOKENS_TOTAL = Counter(
    "quorum_model_tokens_total",
    "Total model tokens consumed per tenant and model",
    ["tenant_id", "model", "mode"],
    registry=QUORUM_REGISTRY,
)
MODEL_COST_USD_TOTAL = Counter(
    "quorum_model_cost_usd_total",
    "Estimated model cost in USD per tenant and model",
    ["tenant_id", "model"],
    registry=QUORUM_REGISTRY,
)
CASE_COST_USD_HISTOGRAM = Histogram(
    "quorum_case_cost_usd",
    "Estimated per-case model cost in USD",
    ["tenant_id", "intent"],
    buckets=(0.0001, 0.0005, 0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1.0),
    registry=QUORUM_REGISTRY,
)
WORKFLOW_COMPLETIONS_TOTAL = Counter(
    "quorum_workflow_completions_total",
    "Total workflows partitioned by outcome and intent",
    ["outcome_type", "intent"],
    registry=QUORUM_REGISTRY,
)
VERIFICATION_FAILURES_TOTAL = Counter(
    "quorum_verification_failures_total",
    "Total independent verification mismatches or failures",
    ["outcome"],
    registry=QUORUM_REGISTRY,
)
SLA_VIOLATIONS_TOTAL = Counter(
    "quorum_sla_violations_total",
    "Total SLA breaches detected across tenants",
    ["tenant_id", "priority"],
    registry=QUORUM_REGISTRY,
)
CACHE_OPERATIONS_TOTAL = Counter(
    "quorum_cache_operations_total",
    "Read-only metadata cache outcomes",
    ["namespace", "outcome"],
    registry=QUORUM_REGISTRY,
)
WORKER_QUEUE_DEPTH = Gauge(
    "quorum_worker_queue_depth",
    "Pending queued/running jobs in worker_jobs table",
    ["queue"],
    registry=QUORUM_REGISTRY,
)
WORKER_OLDEST_JOB_AGE_SECONDS = Gauge(
    "quorum_worker_oldest_job_age_seconds",
    "Age in seconds of the oldest uncompleted worker job",
    ["queue"],
    registry=QUORUM_REGISTRY,
)
WORKER_HEALTH_UP = Gauge(
    "quorum_worker_health_up",
    "1 if background worker is healthy or eager, 0 otherwise",
    ["service"],
    registry=QUORUM_REGISTRY,
)
VERIFIED_RESOLUTION_RATE = Gauge(
    "quorum_verified_resolution_rate",
    "Share of completed workflows ending in verified resolution or external pending handoff",
    ["tenant_id"],
    registry=QUORUM_REGISTRY,
)
ESCALATION_RATE = Gauge(
    "quorum_escalation_rate",
    "Share of workflows escalated for human intervention",
    ["tenant_id"],
    registry=QUORUM_REGISTRY,
)
APPROVAL_RATE = Gauge(
    "quorum_approval_rate",
    "Share of workflows gated by human approval requests",
    ["tenant_id"],
    registry=QUORUM_REGISTRY,
)
CIRCUIT_BREAKER_STATE = Gauge(
    "quorum_circuit_breaker_state",
    "Circuit breaker numeric state (0=CLOSED, 1=HALF_OPEN, 2=OPEN)",
    ["service"],
    registry=QUORUM_REGISTRY,
)
DB_POOL_SIZE = Gauge(
    "quorum_db_pool_size",
    "Configured SQLAlchemy database pool size (0 for SQLite NullPool)",
    registry=QUORUM_REGISTRY,
)
DB_POOL_CHECKED_OUT = Gauge(
    "quorum_db_pool_checked_out",
    "Currently checked-out SQLAlchemy connections",
    registry=QUORUM_REGISTRY,
)
DB_QUERY_DURATION_SECONDS = Histogram(
    "quorum_db_query_duration_seconds",
    "Database SQL execution duration in seconds",
    ["operation"],
    buckets=(0.0005, 0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0),
    registry=QUORUM_REGISTRY,
)

for _collector in QUORUM_REGISTRY._names_to_collectors.values():
    lbls = getattr(_collector, "_labelnames", ())
    assert_low_cardinality_labels(lbls)

_state_lock = threading.Lock()
_backpressure_rejections_count = 0
_sla_violations_observed = 0
_verification_failures_observed = 0


def increment_backpressure_rejection(resource: str = "http") -> None:
    global _backpressure_rejections_count
    with _state_lock:
        _backpressure_rejections_count += 1
    BACKPRESSURE_REJECTIONS_TOTAL.labels(resource=resource).inc()


def record_http_metric(method: str, path: str, status_code: int, latency_seconds: float) -> None:
    if not settings.quorum_metrics_enabled:
        return
    route = normalize_route(path)
    status_class = f"{status_code // 100}xx"
    HTTP_REQUESTS_TOTAL.labels(method=method.upper(), route=route, status_class=status_class).inc()
    HTTP_REQUEST_DURATION_SECONDS.labels(method=method.upper(), route=route).observe(
        max(0.0, latency_seconds)
    )


def record_mcp_tool_metric(tool_name: str, tier: str, status: str, latency_ms: float) -> None:
    if not settings.quorum_metrics_enabled:
        return
    MCP_TOOL_CALLS_TOTAL.labels(tool_name=tool_name, tier=tier, status=status).inc()
    MCP_TOOL_DURATION_SECONDS.labels(tool_name=tool_name).observe(max(0.0, latency_ms / 1000.0))


def record_model_metric(
    *,
    agent: str,
    model: str,
    status: str,
    tenant_id: str,
    latency_seconds: float,
    tokens_used: int,
    cost_usd: float,
    llm_mode: str,
) -> None:
    if not settings.quorum_metrics_enabled:
        return
    MODEL_REQUESTS_TOTAL.labels(agent=agent, model=model, status=status).inc()
    MODEL_LATENCY_SECONDS.labels(agent=agent, model=model).observe(max(0.0, latency_seconds))
    if tokens_used > 0:
        MODEL_TOKENS_TOTAL.labels(tenant_id=tenant_id, model=model, mode=llm_mode).inc(tokens_used)
    if cost_usd > 0:
        MODEL_COST_USD_TOTAL.labels(tenant_id=tenant_id, model=model).inc(cost_usd)


def record_workflow_outcome_metric(
    *,
    tenant_id: str,
    intent: str,
    outcome_type: str,
    case_cost_usd: float,
) -> None:
    global _verification_failures_observed
    if not settings.quorum_metrics_enabled:
        return
    WORKFLOW_COMPLETIONS_TOTAL.labels(outcome_type=outcome_type, intent=intent or "unknown").inc()
    CASE_COST_USD_HISTOGRAM.labels(tenant_id=tenant_id, intent=intent or "unknown").observe(
        max(0.0, case_cost_usd)
    )
    if outcome_type in ("VERIFICATION_FAILED", "STATE_MISMATCH", "UNKNOWN_EXTERNAL_OUTCOME"):
        with _state_lock:
            _verification_failures_observed += 1
        VERIFICATION_FAILURES_TOTAL.labels(outcome=outcome_type).inc()


def get_db_pool_snapshot() -> dict[str, Any]:
    pool = engine.pool
    size = getattr(pool, "size", None)
    checked_out = getattr(pool, "checkedout", None)
    overflow = getattr(pool, "overflow", None)
    pool_size_val = int(size()) if callable(size) else 0
    checked_out_val = int(checked_out()) if callable(checked_out) else 0
    overflow_val = int(overflow()) if callable(overflow) else 0
    DB_POOL_SIZE.set(pool_size_val)
    DB_POOL_CHECKED_OUT.set(checked_out_val)
    return {
        "dialect": engine.dialect.name,
        "pool_class": type(pool).__name__,
        "pool_size": pool_size_val,
        "checked_out": checked_out_val,
        "overflow": overflow_val,
    }


def refresh_live_gauges(
    db: Session,
    *,
    tenant_id: str | None = None,
    worker_healthy: bool = True,
) -> dict[str, Any]:
    """Compute live infrastructure + business KPI gauges from DB rows without high-cardinality labels."""
    tid = tenant_id or settings.quorum_sandbox_default_tenant
    now = datetime.now(timezone.utc)

    pending_jobs = db.query(WorkerJobRecord).filter(WorkerJobRecord.status.in_(["QUEUED", "RUNNING"])).all()
    queue_depth = len(pending_jobs)
    oldest_age = 0.0
    if pending_jobs:
        ages = []
        for job in pending_jobs:
            cat = job.created_at
            if cat.tzinfo is None:
                cat = cat.replace(tzinfo=timezone.utc)
            ages.append(max(0.0, (now - cat).total_seconds()))
        oldest_age = round(max(ages), 3)

    WORKER_QUEUE_DEPTH.labels(queue="default").set(queue_depth)
    WORKER_OLDEST_JOB_AGE_SECONDS.labels(queue="default").set(oldest_age)
    WORKER_HEALTH_UP.labels(service=settings.quorum_service_name).set(1.0 if worker_healthy else 0.0)

    wf_rows = db.query(WorkflowRunRecord).filter(WorkflowRunRecord.tenant_id == tid).all()
    total_wf = len(wf_rows)
    verified_count = sum(
        1
        for w in wf_rows
        if w.status in ("COMPLETED", "VERIFIED_PARTIAL_COMPLETION", "PENDING_EXTERNAL_ACTION")
    )
    escalated_count = sum(1 for w in wf_rows if w.status == "ESCALATED")
    app_count = db.query(ApprovalRequestRecord).filter(ApprovalRequestRecord.tenant_id == tid).count()

    verified_rate = round(verified_count / total_wf, 4) if total_wf > 0 else 0.0
    escalation_rate = round(escalated_count / total_wf, 4) if total_wf > 0 else 0.0
    approval_rate = round(min(1.0, app_count / total_wf), 4) if total_wf > 0 else 0.0

    VERIFIED_RESOLUTION_RATE.labels(tenant_id=tid).set(verified_rate)
    ESCALATION_RATE.labels(tenant_id=tid).set(escalation_rate)
    APPROVAL_RATE.labels(tenant_id=tid).set(approval_rate)

    sla_violations = (
        db.query(IntakeTicketRecord)
        .filter(
            IntakeTicketRecord.tenant_id == tid,
            IntakeTicketRecord.status.notin_(["RESOLVED", "CLOSED"]),
            IntakeTicketRecord.sla_resolution_due_at < now,
        )
        .count()
    )
    verification_failures = len(
        [
            w
            for w in wf_rows
            if (w.state_snapshot_json or {}).get("verification_outcome")
            in ("VERIFICATION_FAILED", "STATE_MISMATCH", "UNKNOWN_EXTERNAL_OUTCOME")
        ]
    )

    state_map = {"CLOSED": 0.0, "HALF_OPEN": 1.0, "OPEN": 2.0}
    for cb in list_circuit_breakers():
        CIRCUIT_BREAKER_STATE.labels(service=cb.service).set(state_map.get(cb.state, 0.0))

    pool_info = get_db_pool_snapshot()
    cache_stats = get_read_only_cache().stats()
    with _state_lock:
        bp_rejections = _backpressure_rejections_count

    return {
        "queue_depth": queue_depth,
        "oldest_job_age_seconds": oldest_age,
        "worker_healthy": worker_healthy,
        "verified_resolution_rate": verified_rate,
        "escalation_rate": escalation_rate,
        "approval_rate": approval_rate,
        "sla_violations_count": sla_violations,
        "verification_failures_count": verification_failures,
        "cache_hits": cache_stats["hits"],
        "cache_misses": cache_stats["misses"],
        "backpressure_rejections": bp_rejections,
        "db_pool_info": pool_info,
    }


def render_prometheus_metrics() -> bytes:
    return generate_latest(QUORUM_REGISTRY)
