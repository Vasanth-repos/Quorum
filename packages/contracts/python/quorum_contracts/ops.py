from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from quorum_contracts.intake import OmnichannelTicketOut
from quorum_contracts.mcp import MCPOperationRecordOut
from quorum_contracts.policy import ApprovalRequestOut, RiskTier
from quorum_contracts.proof import ResolutionProofReceiptOut
from quorum_contracts.security import AttachmentUploadOut, QuorumRole
from quorum_contracts.workflow import WorkflowRunOut


class OpsMetricDefinition(BaseModel):
    key: str
    label: str
    value: int | float
    formula: str
    source_table: str


class OpsOverviewMetricsOut(BaseModel):
    tenant_id: str
    computed_at: datetime
    total_tickets: int
    open_tickets: int
    pending_approvals: int
    escalated_tickets: int
    sla_breached_tickets: int
    verified_resolutions: int
    active_workflows: int
    mcp_tool_calls_total: int
    mcp_tool_failures: int
    open_incidents: int
    dead_letter_jobs: int
    active_alerts: int
    metric_definitions: list[OpsMetricDefinition] = Field(default_factory=list)


class OpsTicketInboxItem(BaseModel):
    ticket_id: str
    case_id: str | None = None
    workflow_id: str | None = None
    workflow_status: str | None = None
    subject: str
    customer_id: str | None = None
    identity_verified: bool
    order_id: str | None = None
    primary_channel: str
    status: str
    priority: str
    urgency: str
    primary_intent: str
    prompt_injection_detected: bool
    clarification_needed: bool
    assigned_to_user_id: str | None = None
    assigned_at: datetime | None = None
    sla_resolution_due_at: datetime
    sla_breached: bool
    sla_remaining_minutes: int
    created_at: datetime
    updated_at: datetime


class OpsApprovalDetailOut(ApprovalRequestOut):
    workflow_id: str | None = None
    risk_tier: RiskTier = "T2"
    policy_pack: str = "quorum-synthetic"
    rule_id: str | None = None
    evidence_freshness_label: str = "Verified live snapshot"
    requires_explicit_review: bool = True


class OpsApprovalReviewDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject", "request_info"]
    confirm_exact_action_reviewed: bool
    expected_proposed_action: str = Field(..., min_length=2, max_length=120)
    expected_amount_minor: int = Field(..., ge=0)
    note: str = Field(..., min_length=2, max_length=1000)
    auto_resume_workflow: bool = True


class OpsApprovalReviewDecisionOut(BaseModel):
    approval: ApprovalRequestOut
    workflow: WorkflowRunOut | None = None


class OpsEscalationItem(BaseModel):
    ticket_id: str
    case_id: str | None = None
    workflow_id: str | None = None
    subject: str
    customer_id: str | None = None
    order_id: str | None = None
    priority: str
    status: str
    assigned_to_user_id: str | None = None
    assigned_at: datetime | None = None
    escalated_at: datetime | None = None
    sla_resolution_due_at: datetime
    sla_breached: bool
    sla_remaining_minutes: int
    incident_id: str | None = None
    incident_summary: str | None = None


class OpsAssignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assignee_user_id: str = Field(..., min_length=3, max_length=64)
    note: str = Field(default="", max_length=500)


class OpsCaseWorkspaceOut(BaseModel):
    ticket: OmnichannelTicketOut | None = None
    workflow: WorkflowRunOut | None = None
    operations: list[MCPOperationRecordOut] = Field(default_factory=list)
    approvals: list[OpsApprovalDetailOut] = Field(default_factory=list)
    proof_receipt: ResolutionProofReceiptOut | None = None
    attachments: list[AttachmentUploadOut] = Field(default_factory=list)


class OpsPolicyRuleOut(BaseModel):
    id: str
    title: str
    clause: str
    applies_to: str
    eligible_when: list[str] = Field(default_factory=list)
    tier: dict[str, Any] = Field(default_factory=dict)
    action: str | None = None
    reversible: bool = False
    required_approval_roles: list[str] = Field(default_factory=list)
    description: str = ""


class OpsPolicyPackOut(BaseModel):
    policy_pack: str
    version: str
    effective_from: datetime | None = None
    expires_at: datetime | None = None
    is_synthetic: bool = True
    expired: bool = False
    thresholds: dict[str, Any] = Field(default_factory=dict)
    rules: list[OpsPolicyRuleOut] = Field(default_factory=list)


class OpsUserRoleItem(BaseModel):
    user_id: str
    email: str
    full_name: str
    role: QuorumRole
    linked_customer_id: str | None = None
    is_active: bool
    permissions: list[str] = Field(default_factory=list)


class OpsTenantSettingsOut(BaseModel):
    tenant_id: str
    tenant_name: str
    status: str
    environment: str
    oidc_mode: str
    chaos_switchboard_enabled: bool
    planner_model: str
    worker_model: str
    users: list[OpsUserRoleItem] = Field(default_factory=list)


class OpsUserRoleUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: QuorumRole


class OpsWebSocketEvent(BaseModel):
    type: Literal["connected", "pong", "ops_event"]
    tenant_id: str | None = None
    event_name: str | None = None
    workflow_id: str | None = None
    case_id: str | None = None
    ticket_id: str | None = None
    approval_id: str | None = None
    status: str | None = None
    detail: str | None = None
    timestamp: datetime
