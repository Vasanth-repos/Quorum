from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TenantDeploymentMode = Literal["shadow", "read_only", "low_risk", "consequential_human"]


class TenantOnboardingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: str = Field(..., min_length=3, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]{2,63}$")
    tenant_name: str = Field(..., min_length=3, max_length=160)
    admin_email: str = Field(..., min_length=5, max_length=160)
    admin_full_name: str = Field(..., min_length=2, max_length=160)
    data_retention_days: int = Field(default=30, ge=7, le=3650)
    daily_token_limit: int = Field(default=500_000, ge=1000, le=100_000_000)
    daily_cost_limit_usd: float = Field(default=25.0, ge=1.0, le=100_000.0)


class TenantOnboardingOut(BaseModel):
    tenant_id: str
    tenant_name: str
    deployment_mode: TenantDeploymentMode
    admin_user_id: str
    data_retention_days: int
    onboarding_steps_completed: list[str]
    next_recommended_step: str
    created_at: datetime


class TenantDeploymentModeUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    deployment_mode: TenantDeploymentMode
    pilot_outcomes_reviewed: bool = False
    review_note: str = Field(..., min_length=8, max_length=500)


class TenantDeploymentModeOut(BaseModel):
    tenant_id: str
    deployment_mode: TenantDeploymentMode
    pilot_reviewed_at: datetime | None = None
    auto_disbursement_enabled: Literal[False] = False
    human_approval_required_for_t2: Literal[True] = True
    updated_at: datetime


class DataRetentionDeletionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: str = Field(..., min_length=3, max_length=64)
    reason: str = Field(..., min_length=5, max_length=300)


class DataRetentionDeletionOut(BaseModel):
    tenant_id: str
    customer_id: str
    redacted_customer_rows: int
    redacted_ticket_rows: int
    redacted_message_rows: int
    redacted_telemetry_rows: int
    audit_chain_preserved: bool = True
    completed_at: datetime


class ReleaseVersionOut(BaseModel):
    release_version: str
    environment: str
    oidc_mode: str
    chaos_switchboard_enabled: bool
    sandbox_enabled: bool
    auto_refund_disbursement_possible: Literal[False] = False
    readiness_classification: Literal["STAGING_READY", "PILOT_CANDIDATE", "DEVELOPMENT"]
