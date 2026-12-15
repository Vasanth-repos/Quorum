from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ChaosFaultName = Literal[
    "oms_http_503",
    "payment_draft_timeout",
    "carrier_timeout",
    "identity_mismatch",
    "missing_order_id",
    "conflicting_records",
    "prompt_injection",
    "model_rate_limit",
    "worker_restart",
    "duplicate_requests",
    "verification_mismatch",
]

CircuitState = Literal["CLOSED", "OPEN", "HALF_OPEN"]
RecoveryJobStatus = Literal["QUEUED", "RUNNING", "RECONCILED", "RETRY_SCHEDULED", "DEAD_LETTERED"]


class ChaosToggleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fault_name: ChaosFaultName
    enabled: bool = True
    remaining_hits: int | None = Field(default=None, ge=1, le=50)
    note: str | None = Field(default=None, max_length=200)


class ChaosSwitchboardOut(BaseModel):
    environment: str
    chaos_enabled: bool
    active_faults: dict[str, dict[str, Any]] = Field(default_factory=dict)


class CircuitBreakerStateOut(BaseModel):
    service: str
    state: CircuitState
    failure_count: int
    failure_threshold: int
    opened_at: datetime | None = None
    last_error: str | None = None


class RecoveryJobOut(BaseModel):
    job_id: str
    tenant_id: str
    case_id: str
    workflow_id: str | None = None
    operation_id: str | None = None
    job_type: str
    status: RecoveryJobStatus
    attempts: int
    max_attempts: int
    last_error: str | None = None
    created_at: datetime
    updated_at: datetime


class DeadLetterOut(BaseModel):
    dlq_id: str
    job_id: str
    tenant_id: str
    case_id: str
    job_type: str
    attempts: int
    error_summary: str
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class IncidentRecordOut(BaseModel):
    incident_id: str
    tenant_id: str
    case_id: str
    workflow_id: str | None = None
    incident_type: str
    severity: Literal["P1", "P2", "P3"]
    status: Literal["OPEN", "ESCALATED", "RESOLVED"]
    summary: str
    evidence_pack: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class OperationalAlertOut(BaseModel):
    alert_id: str
    tenant_id: str
    severity: Literal["INFO", "WARN", "HIGH", "CRITICAL"]
    component: str
    alert_type: str
    message: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    acknowledged: bool
    created_at: datetime


class ResilienceStatusOut(BaseModel):
    environment: str
    chaos_switchboard_enabled: bool
    circuit_breakers: list[CircuitBreakerStateOut] = Field(default_factory=list)
    queued_recovery_jobs: int
    dead_letter_jobs: int
    open_incidents: int
    active_alerts: int
