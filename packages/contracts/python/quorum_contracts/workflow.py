from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from quorum_contracts.intake import AttachmentReference, IntakeChannel
from quorum_contracts.mcp import AgentIdentity
from quorum_contracts.proof import VerificationOutcomeStatus

WorkflowStatus = Literal[
    "RUNNING",
    "AWAITING_CUSTOMER",
    "AWAITING_APPROVAL",
    "PENDING_EXTERNAL_ACTION",
    "VERIFIED_PARTIAL_COMPLETION",
    "COMPLETED",
    "ESCALATED",
    "CANCELLED",
    "FAILED",
    "DEGRADED_MODEL_UNAVAILABLE",
]

WorkflowOutcomeType = Literal[
    "VERIFIED_RESOLUTION",
    "VERIFIED_PARTIAL_COMPLETION",
    "AWAITING_CUSTOMER",
    "AWAITING_APPROVAL",
    "PENDING_EXTERNAL_ACTION",
    "ESCALATED",
    "CANCELLED",
    "DEGRADED_MODEL_UNAVAILABLE",
]

ModelAvailabilityStatus = Literal[
    "MODEL_AVAILABLE",
    "MODEL_CREDENTIALS_MISSING",
    "MODEL_DEGRADED",
    "TEST_DOUBLE_ACTIVE",
]

_FORBIDDEN_PLAN_TOOLS = frozenset(
    {
        "release_refund",
        "payments_release_refund",
        "disburse_funds",
        "execute_sql",
        "run_shell",
        "http_request",
    }
)


class PlanStep(BaseModel):
    model_config = ConfigDict(extra="forbid")
    step_id: str = Field(..., min_length=1, max_length=32)
    agent: AgentIdentity
    tool_name: str | None = Field(default=None, max_length=80)
    action: str = Field(..., min_length=2, max_length=80)
    requires_policy_gate: bool = True

    @model_validator(mode="after")
    def _validate_safe_tool(self) -> PlanStep:
        if self.tool_name and self.tool_name.strip().lower() in _FORBIDDEN_PLAN_TOOLS:
            raise ValueError(f"Plan step references forbidden tool '{self.tool_name}'")
        if self.action.strip().lower() in _FORBIDDEN_PLAN_TOOLS:
            raise ValueError(f"Plan step references forbidden action '{self.action}'")
        return self


class WorkflowPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_id: str = Field(..., min_length=2, max_length=64)
    planner_model: str = Field(..., min_length=2, max_length=120)
    intent_category: str = Field(..., min_length=2, max_length=64)
    rationale_summary: str = Field(..., min_length=3, max_length=400)
    steps: list[PlanStep] = Field(..., min_length=1, max_length=8)


class OperationalEvent(BaseModel):
    event_id: str
    agent: str
    event_type: str
    status: str
    timestamp: datetime
    details: dict[str, Any] = Field(default_factory=dict)


class VerificationResult(BaseModel):
    verified: bool
    matched: bool
    verification_outcome: VerificationOutcomeStatus = "VERIFIED_SUCCESS"
    verification_strategy: str
    expected_postconditions: dict[str, Any] = Field(default_factory=dict)
    before_snapshot: dict[str, Any] = Field(default_factory=dict)
    after_snapshot: dict[str, Any] = Field(default_factory=dict)
    state_diff: dict[str, Any] = Field(default_factory=dict)
    compensation: dict[str, Any] = Field(default_factory=dict)
    poll_attempts: int = 1
    mismatch_reason: str | None = None
    verified_at: datetime


class SubIssueStatus(BaseModel):
    intent: str
    status: Literal[
        "RESOLVED",
        "AWAITING_CUSTOMER",
        "AWAITING_APPROVAL",
        "PENDING_EXTERNAL_ACTION",
        "ESCALATED",
        "DEFERRED_UNRESOLVED",
    ]
    outcome_summary: str
    policy_clause: str | None = None
    requires_human_action: bool = True


class WorkflowCaseStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str | None = Field(default=None, max_length=64)
    ticket_id: str | None = Field(default=None, max_length=64)
    channel: IntakeChannel = "web_form"
    sender_ref: str = Field(..., min_length=3, max_length=160)
    subject: str = Field(..., min_length=2, max_length=256)
    message: str = Field(..., min_length=2, max_length=16000)
    order_id: str | None = Field(default=None, max_length=64)
    new_shipping_address: str | None = Field(default=None, max_length=400)
    attachment_refs: list[AttachmentReference] = Field(default_factory=list)
    account_operation: (
        Literal["unlock_account", "verify_recovery_contact", "stage_ownership_review"] | None
    ) = None
    customer_outcome_preference: Literal["draft_only", "full_settlement"] = "full_settlement"
    require_damage_evidence: bool = False
    identity_verified_override: bool = False
    # Optional untrusted model/plan override for testing invalid-plan rejection
    proposed_plan_override: dict[str, Any] | None = None
    # Deterministic simulation flags strictly honored only when tests request controlled failure verification
    force_verification_mismatch: bool = False
    simulate_eventual_consistency_polls: int = Field(default=0, ge=0, le=10)
    simulate_http_200_missing_record: bool = False
    simulate_unknown_external_outcome: bool = False
    adapter_supports_reversal: bool = True


class WorkflowResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resume_type: Literal["human_approval", "customer_clarification"]
    approved: bool | None = None
    approval_id: str | None = Field(default=None, max_length=64)
    credential_token: str | None = Field(default=None, max_length=256)
    order_id: str | None = Field(default=None, max_length=64)
    otp_verified: bool | None = None
    damage_evidence_provided: bool | None = None
    troubleshooting_resolved: bool | None = None
    hardware_fault_confirmed: bool | None = None
    customer_note: str | None = Field(default=None, max_length=1000)


class WorkflowFollowUpRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: IntakeChannel = "chat"
    message: str = Field(..., min_length=2, max_length=4000)
    troubleshooting_resolved: bool | None = None
    hardware_fault_confirmed: bool | None = None
    order_id: str | None = Field(default=None, max_length=64)


class ModelAvailabilityInfo(BaseModel):
    planner_model: str
    planner_model_registered: bool
    worker_model: str
    worker_model_registered: bool
    llm_mode: str
    credentials_configured: bool
    status: ModelAvailabilityStatus
    detail: str


class WorkflowRunOut(BaseModel):
    workflow_id: str
    case_id: str
    tenant_id: str
    thread_id: str
    status: WorkflowStatus
    outcome_type: WorkflowOutcomeType | None = None
    active_agent: str
    intent: str | None = None
    secondary_intents: list[str] = Field(default_factory=list)
    sub_issues: list[SubIssueStatus] = Field(default_factory=list)
    priority: str | None = None
    order_id: str | None = None
    model_status: ModelAvailabilityStatus
    planner_model: str
    worker_model: str
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list)
    proposed_plan: WorkflowPlan | None = None
    policy_decision: dict[str, Any] | None = None
    approvals: dict[str, Any] = Field(default_factory=dict)
    operation_results: list[dict[str, Any]] = Field(default_factory=list)
    verification_results: VerificationResult | None = None
    verification_outcome: VerificationOutcomeStatus | None = None
    receipt_id: str | None = None
    facts_degraded: bool = False
    degraded_sources: list[str] = Field(default_factory=list)
    unknown_fields: list[str] = Field(default_factory=list)
    evidence_status: str | None = None
    prompt_injection_detected: bool = False
    customer_reply: str | None = None
    pending_interrupt: dict[str, Any] | None = None
    replan_count: int
    retry_count: int
    tokens_used: int
    token_budget: int
    tool_calls_used: int
    tool_call_budget: int
    cancelled: bool
    deadline_at: datetime
    state_history: list[dict[str, Any]] = Field(default_factory=list)
    operational_events: list[OperationalEvent] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
