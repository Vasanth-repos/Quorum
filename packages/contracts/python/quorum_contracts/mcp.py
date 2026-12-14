from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from quorum_contracts.policy import RiskTier

AgentIdentity = Literal[
    "intake",
    "classifier",
    "retrieval",
    "policy_verifier",
    "executor",
    "verifier",
    "communicator",
]

MCPOperationStatus = Literal[
    "SUCCEEDED",
    "DENIED",
    "FAILED",
    "OUTCOME_UNCERTAIN",
    "RECONCILED",
]


# --- Strict Typed Tool Argument Schemas (extra="forbid" blocks injected fields) ---


class CRMCustomerLookupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: str | None = Field(default=None, min_length=2, max_length=64)
    email: str | None = Field(default=None, min_length=3, max_length=160)
    phone: str | None = Field(default=None, min_length=5, max_length=40)


class OMSOrderLookupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str = Field(..., min_length=2, max_length=64)


class BillingInvoiceLookupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str = Field(..., min_length=2, max_length=64)


class CarrierTrackingLookupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str | None = Field(default=None, min_length=2, max_length=64)
    tracking_id: str | None = Field(default=None, min_length=3, max_length=64)


class KBHybridSearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(..., min_length=1, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=20)
    clause_id: str | None = Field(default=None, max_length=64)


class TicketingHistoryLookupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket_id: str | None = Field(default=None, min_length=2, max_length=64)
    customer_id: str | None = Field(default=None, min_length=2, max_length=64)
    order_id: str | None = Field(default=None, min_length=2, max_length=64)


class TicketingUpdateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket_id: str = Field(..., min_length=2, max_length=64)
    to_status: str = Field(..., min_length=2, max_length=32)
    reason: str = Field(..., min_length=3, max_length=400)
    expected_version: int = Field(..., ge=1)


class OMSCreateReplacementArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str = Field(..., min_length=2, max_length=64)
    ticket_id: str = Field(..., min_length=2, max_length=64)
    customer_id: str = Field(..., min_length=2, max_length=64)
    sku: str = Field(..., min_length=2, max_length=64)
    quantity: int = Field(default=1, ge=1, le=5)
    reason: str = Field(..., min_length=3, max_length=500)


class OMSCancelReplacementArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    replacement_id: str = Field(..., min_length=2, max_length=64)
    reason: str = Field(..., min_length=3, max_length=400)


class OMSUpdateAddressArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str = Field(..., min_length=2, max_length=64)
    new_shipping_address: str = Field(..., min_length=8, max_length=400)
    expected_version: int = Field(..., ge=1)


class PaymentsStageRefundDraftArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str = Field(..., min_length=2, max_length=64)
    ticket_id: str = Field(..., min_length=2, max_length=64)
    amount_minor: int = Field(..., gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    reason: str = Field(..., min_length=3, max_length=500)


class PaymentsRefundStatusLookupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refund_id: str | None = Field(default=None, min_length=2, max_length=64)
    order_id: str | None = Field(default=None, min_length=2, max_length=64)


class CarrierOpenInvestigationArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str = Field(..., min_length=2, max_length=64)
    tracking_id: str | None = Field(default=None, min_length=3, max_length=64)
    ticket_id: str = Field(..., min_length=2, max_length=64)
    reason: str = Field(..., min_length=3, max_length=400)


class CRMAccountUpdateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: str = Field(..., min_length=2, max_length=64)
    ticket_id: str = Field(..., min_length=2, max_length=64)
    operation: Literal["unlock_account", "verify_recovery_contact", "stage_ownership_review"]
    reason: str = Field(..., min_length=3, max_length=400)

    @model_validator(mode="after")
    def _reject_secret_exposure(self) -> CRMAccountUpdateArgs:
        lower = self.reason.lower()
        for tok in ("password=", "otp=", "secret=", "mfa_seed", "private_key", "pin="):
            if tok in lower:
                raise ValueError("Account update arguments must never embed credentials, OTPs, or secrets")
        return self


# --- MCP Registry & Gateway Contracts ---


class MCPToolDefinitionOut(BaseModel):
    tool_name: str
    domain: Literal["crm", "oms", "billing", "carrier", "knowledge", "ticketing", "payments"]
    description: str
    permitted_agents: list[AgentIdentity]
    required_permissions: list[str]
    risk_tier: RiskTier
    timeout_seconds: float
    is_write: bool
    idempotency_required: bool
    policy_required: bool
    verification_strategy: str
    supports_remote_reconciliation: bool
    input_schema: dict[str, Any]


class MCPToolInvokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_id: AgentIdentity
    case_id: str = Field(..., min_length=2, max_length=64)
    workflow_id: str = Field(..., min_length=2, max_length=64)
    tool_name: str = Field(..., min_length=2, max_length=80)
    arguments: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)
    policy_decision_id: str | None = Field(default=None, max_length=64)
    approval_id: str | None = Field(default=None, max_length=64)
    credential_token: str | None = Field(default=None, max_length=256)
    simulate_uncertain_remote_outcome: bool = False


class MCPToolInvokeResponse(BaseModel):
    operation_id: str
    tenant_id: str
    case_id: str
    workflow_id: str
    agent_id: AgentIdentity
    tool_name: str
    risk_tier: RiskTier
    status: MCPOperationStatus
    idempotent_replay: bool = False
    verification_strategy: str
    latency_ms: int
    data: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class MCPOperationRecordOut(BaseModel):
    operation_id: str
    tenant_id: str
    case_id: str
    workflow_id: str
    agent_id: str
    actor_user_id: str
    actor_role: str
    tool_name: str
    risk_tier: RiskTier
    policy_decision_id: str | None = None
    approval_id: str | None = None
    idempotency_key: str | None = None
    redacted_input: dict[str, Any] = Field(default_factory=dict)
    redacted_output: dict[str, Any] | None = None
    status: MCPOperationStatus
    verification_strategy: str
    latency_ms: int
    error_detail: str | None = None
    created_at: datetime
    updated_at: datetime
