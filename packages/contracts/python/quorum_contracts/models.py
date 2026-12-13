from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: dict[str, Any] | list[Any] | None = None
    request_id: str
    correlation_id: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


class DependencyHealth(BaseModel):
    name: str
    status: Literal["up", "down", "degraded"]
    latency_ms: float | None = None
    detail: str | None = None


class LivenessResponse(BaseModel):
    status: Literal["alive"] = "alive"
    service: str
    version: str
    timestamp: datetime = Field(default_factory=utc_now)


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    service: str
    version: str
    dependencies: list[DependencyHealth]
    timestamp: datetime = Field(default_factory=utc_now)


class SystemInfoResponse(BaseModel):
    service: str
    version: str
    environment: str
    api_prefix: str = "/api/v1"
    contracts_version: str = "0.1.0"
    python_version: str
    platform: str


class WorkerJobCreateRequest(BaseModel):
    job_type: Literal["echo", "health_ping"] = "echo"
    payload: dict[str, Any] = Field(default_factory=dict)


class WorkerJobStatusResponse(BaseModel):
    job_id: str
    task_id: str
    job_type: str
    status: Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED"]
    correlation_id: str
    result: dict[str, Any] | None = None
    error: str | None = None
    created_at: datetime
    updated_at: datetime


class QuorumEventEnvelope(BaseModel):
    event_id: str
    event_type: str
    source: str
    correlation_id: str
    timestamp: datetime = Field(default_factory=utc_now)
    payload: dict[str, Any] = Field(default_factory=dict)
