from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from quorum_contracts.intake import IntakeChannel
from quorum_contracts.proof import CustomerProofReceiptOut
from quorum_contracts.workflow import WorkflowOutcomeType, WorkflowStatus

PortalApprovalState = Literal[
    "NOT_REQUIRED",
    "AWAITING_APPROVAL",
    "PARTIALLY_APPROVED",
    "APPROVED",
    "REJECTED",
    "EXPIRED",
]

PortalCaseCategory = Literal[
    "damaged_item",
    "order_tracking",
    "refund",
    "account_access",
    "troubleshooting",
]


class PortalAccountOut(BaseModel):
    user_id: str
    customer_id: str
    tenant_id: str
    full_name: str
    email_masked: str
    phone_masked: str
    email_verified: bool
    phone_verified: bool
    account_status: str
    tier: str
    otp_verified: bool = False
    otp_verified_at: datetime | None = None


class PortalOrderLineItem(BaseModel):
    sku: str
    product_name: str
    quantity: int
    unit_price_minor: int
    currency: str


class PortalTrackingEventSummary(BaseModel):
    status: str
    location: str
    description: str
    occurred_at: datetime


class PortalShipmentSummary(BaseModel):
    tracking_id: str
    carrier_name: str
    shipment_status: str
    last_scan_location: str
    delivered_at: datetime | None = None
    exception_code: str | None = None
    recent_events: list[PortalTrackingEventSummary] = Field(default_factory=list)


class PortalReplacementSummary(BaseModel):
    replacement_id: str
    order_id: str
    sku: str
    quantity: int
    reason: str
    status: str
    tracking_id: str | None = None
    created_at: datetime


class PortalRefundDraftSummary(BaseModel):
    refund_id: str
    order_id: str
    amount_minor: int
    currency: str
    status: str
    funds_released: bool = False
    note: str


class PortalOrderOut(BaseModel):
    order_id: str
    order_status: str
    total_minor: int
    currency: str
    shipping_city_region: str
    delivered_at: datetime | None = None
    items: list[PortalOrderLineItem] = Field(default_factory=list)
    shipment: PortalShipmentSummary | None = None
    replacements: list[PortalReplacementSummary] = Field(default_factory=list)
    refund_drafts: list[PortalRefundDraftSummary] = Field(default_factory=list)


class PortalConversationMessage(BaseModel):
    message_id: str
    sender_type: Literal["customer", "support", "system"]
    channel: IntakeChannel
    text: str
    timestamp: datetime


class PortalTimelineStep(BaseModel):
    step_id: str
    timestamp: datetime
    stage: str
    status: str
    title: str
    detail: str


class PortalAttachmentOut(BaseModel):
    attachment_id: str
    filename: str
    content_type: str
    byte_size: int
    scan_status: Literal["PENDING", "CLEAN", "QUARANTINED"]
    created_at: datetime


class PortalApprovalSummary(BaseModel):
    status: PortalApprovalState = "NOT_REQUIRED"
    requires_dual_approval: bool = False
    approvals_completed: int = 0
    approvals_required: int = 0
    summary: str = "No supervisor or finance approval required for this action."


class PortalVerifiedActionSummary(BaseModel):
    action_type: str
    status: str
    outcome_label: str
    reference_id: str | None = None
    verified_at: datetime
    state_diff: dict[str, Any] = Field(default_factory=dict)
    pending_external_note: str | None = None


class PortalEscalationSummary(BaseModel):
    escalated: bool
    reason: str
    guidance: str
    escalated_at: datetime | None = None


class PortalCaseFeedbackOut(BaseModel):
    feedback_id: str
    rating: int
    resolved_confirmed: bool
    comment: str
    submitted_at: datetime


class PortalCaseSummary(BaseModel):
    workflow_id: str
    case_id: str
    ticket_id: str | None = None
    status: WorkflowStatus
    outcome_type: WorkflowOutcomeType | None = None
    intent: str | None = None
    subject: str
    order_id: str | None = None
    clarification_needed: bool = False
    clarification_question: str | None = None
    approval_pending: bool = False
    has_proof_receipt: bool = False
    escalated: bool = False
    reopened_count: int = 0
    updated_at: datetime
    created_at: datetime


class PortalCaseDetail(PortalCaseSummary):
    messages: list[PortalConversationMessage] = Field(default_factory=list)
    timeline: list[PortalTimelineStep] = Field(default_factory=list)
    attachments: list[PortalAttachmentOut] = Field(default_factory=list)
    approval_summary: PortalApprovalSummary = Field(default_factory=PortalApprovalSummary)
    verified_actions: list[PortalVerifiedActionSummary] = Field(default_factory=list)
    proof_receipt: CustomerProofReceiptOut | None = None
    escalation_summary: PortalEscalationSummary | None = None
    feedback: PortalCaseFeedbackOut | None = None
    can_submit_clarification: bool = False
    can_reopen: bool = False
    customer_reply: str | None = None
    order: PortalOrderOut | None = None


class PortalCaseCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str | None = Field(default=None, max_length=64)
    category: PortalCaseCategory = "damaged_item"
    subject: str = Field(..., min_length=3, max_length=256)
    message: str = Field(..., min_length=5, max_length=8000)
    channel: Literal["web_form", "chat"] = "web_form"
    require_damage_evidence: bool = False


class PortalClarificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(..., min_length=2, max_length=4000)
    order_id: str | None = Field(default=None, max_length=64)
    otp_challenge_id: str | None = Field(default=None, max_length=64)
    otp_code: str | None = Field(default=None, min_length=4, max_length=12)
    damage_evidence_provided: bool | None = None
    troubleshooting_resolved: bool | None = None
    hardware_fault_confirmed: bool | None = None


class PortalFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rating: int = Field(..., ge=1, le=5)
    resolved_confirmed: bool = True
    comment: str = Field(default="", max_length=2000)


class PortalReopenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(..., min_length=5, max_length=2000)


class PortalWebSocketEvent(BaseModel):
    type: Literal["connected", "pong", "case_updated", "error"]
    tenant_id: str | None = None
    customer_id: str | None = None
    workflow_id: str | None = None
    case_id: str | None = None
    ticket_id: str | None = None
    status: str | None = None
    outcome_type: str | None = None
    detail: str | None = None
    timestamp: datetime
