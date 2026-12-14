from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from quorum_contracts.security import QuorumRole

PolicyOutcome = Literal["ALLOW", "DENY", "CLARIFICATION_REQUIRED", "APPROVAL_REQUIRED"]
RiskTier = Literal["T0", "T1", "T2"]
ApprovalStatus = Literal[
    "PENDING",
    "PARTIALLY_APPROVED",
    "APPROVED",
    "REJECTED",
    "INFO_REQUESTED",
    "EXPIRED",
    "INVALIDATED",
    "EXECUTED",
]


class EvaluatedCondition(BaseModel):
    expression: str
    passed: bool
    detail: str


class PolicyEvidenceRef(BaseModel):
    source: str
    record_id: str
    provenance: str
    summary: str


class PolicyEvaluateRequest(BaseModel):
    case_id: str = Field(..., min_length=2, max_length=64)
    ticket_id: str | None = Field(default=None, max_length=64)
    intent_category: str = Field(..., min_length=1, max_length=64)
    proposed_action: str | None = Field(default=None, max_length=80)
    action_parameters: dict[str, Any] = Field(default_factory=dict)
    facts: dict[str, Any] = Field(default_factory=dict)
    evidence_refs: list[PolicyEvidenceRef] = Field(default_factory=list)
    # Deliberately untrusted LLM proposal fields: deterministic evaluator must ignore/reject unauthorized claims
    untrusted_llm_proposal: dict[str, Any] | None = None


class PolicyDecisionOut(BaseModel):
    decision_id: str
    tenant_id: str
    case_id: str
    ticket_id: str | None = None
    decision: PolicyOutcome
    policy_pack: str
    policy_version: str
    rule_id: str
    clause_ids: list[str] = Field(..., min_length=1)
    evaluated_conditions: list[EvaluatedCondition] = Field(default_factory=list)
    evidence_refs: list[PolicyEvidenceRef] = Field(default_factory=list)
    risk_tier: RiskTier
    proposed_action: str
    parameters_hash: str
    required_approval_roles: list[QuorumRole] = Field(default_factory=list)
    requires_dual_approval: bool = False
    is_synthetic_policy: bool = True
    untrusted_llm_proposal_ignored: bool = False
    reasons: list[str] = Field(default_factory=list)
    evaluated_at: datetime
    expires_at: datetime


class ApprovalCreateRequest(BaseModel):
    decision_id: str = Field(..., min_length=4, max_length=64)
    order_id: str | None = Field(default=None, max_length=64)
    amount_minor: int = Field(default=0, ge=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    action_parameters: dict[str, Any] = Field(default_factory=dict)
    before_preview: dict[str, Any] = Field(default_factory=dict)
    after_preview: dict[str, Any] = Field(default_factory=dict)


class ApprovalActionNoteRequest(BaseModel):
    note: str = Field(..., min_length=3, max_length=500)


class ApprovalRequestInfoRequest(BaseModel):
    question: str = Field(..., min_length=5, max_length=500)


class ApprovalExecuteRequest(BaseModel):
    credential_token: str = Field(..., min_length=12, max_length=256)
    proposed_action: str = Field(..., min_length=2, max_length=80)
    amount_minor: int = Field(default=0, ge=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    action_parameters: dict[str, Any] = Field(default_factory=dict)


class ApprovalRequestOut(BaseModel):
    approval_id: str
    tenant_id: str
    case_id: str
    ticket_id: str | None = None
    decision_id: str
    order_id: str | None = None
    proposed_action: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    parameters_hash: str
    amount_minor: int
    currency: str
    evidence_refs: list[PolicyEvidenceRef] = Field(default_factory=list)
    policy_version: str
    clause_ids: list[str] = Field(default_factory=list)
    before_preview: dict[str, Any] = Field(default_factory=dict)
    after_preview: dict[str, Any] = Field(default_factory=dict)
    required_roles: list[QuorumRole] = Field(default_factory=list)
    requires_dual_approval: bool
    requested_by_user_id: str
    status: ApprovalStatus
    approver_1_user_id: str | None = None
    approver_1_role: str | None = None
    approved_1_at: datetime | None = None
    approver_2_user_id: str | None = None
    approver_2_role: str | None = None
    approved_2_at: datetime | None = None
    decision_note: str | None = None
    info_request_prompt: str | None = None
    expires_at: datetime
    version: int
    created_at: datetime
    updated_at: datetime
    # Minted single-use credential returned ONCE when final approval completes
    issued_credential_token: str | None = None
    credential_id: str | None = None
    credential_expires_at: datetime | None = None


class ApprovalExecuteOut(BaseModel):
    approval_id: str
    credential_id: str
    status: ApprovalStatus
    executed_action: str
    re_evaluated_decision: PolicyOutcome
    re_evaluated_policy_version: str
    execution_result: dict[str, Any] = Field(default_factory=dict)
    executed_at: datetime
