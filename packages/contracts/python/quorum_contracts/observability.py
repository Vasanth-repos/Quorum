from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class TenantBudgetStatusOut(BaseModel):
    tenant_id: str
    window_date: str
    tokens_used: int = 0
    token_limit: int
    cost_usd: float = 0.0
    cost_limit_usd: float
    utilization_ratio: float = 0.0
    status: Literal["OK", "WARNING", "EXCEEDED"] = "OK"
    updated_at: datetime


class TenantBudgetUpdateRequest(BaseModel):
    token_limit: int = Field(ge=100, le=100_000_000)
    cost_limit_usd: float = Field(ge=0.01, le=100_000.0)


class LangfuseTraceSummaryOut(BaseModel):
    trace_id: str
    correlation_id: str
    tenant_id: str
    case_id: str | None = None
    workflow_id: str | None = None
    agent_name: str
    model_id: str
    status: str
    latency_ms: float
    tokens_used: int
    cost_usd: float
    sampled_for_export: bool
    exported: bool
    redacted_input_preview: str = ""
    redacted_output_preview: str = ""
    created_at: datetime


class ObservabilitySummaryOut(BaseModel):
    environment: str
    prometheus_enabled: bool
    langfuse_enabled: bool
    langfuse_configured: bool
    langfuse_sample_rate: float
    telemetry_retention_days: int
    queue_depth: int = 0
    oldest_job_age_seconds: float = 0.0
    worker_healthy: bool = True
    verified_resolution_rate: float = 0.0
    escalation_rate: float = 0.0
    approval_rate: float = 0.0
    sla_violations_count: int = 0
    verification_failures_count: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    backpressure_rejections: int = 0
    active_in_flight_requests: int = 0
    db_pool_info: dict[str, Any] = Field(default_factory=dict)
    tenant_budget: TenantBudgetStatusOut


class TelemetryPurgeOut(BaseModel):
    retention_days: int
    cutoff_iso: str
    purged_traces: int
    purged_usage_rows: int
    purged_system_events: int
