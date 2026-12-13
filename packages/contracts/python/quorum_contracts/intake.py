from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

IntakeChannel = Literal["web_form", "chat", "email", "ticket_api"]

TicketLifecycleStatus = Literal[
    "RECEIVED",
    "IDENTITY_REQUIRED",
    "AWAITING_CUSTOMER",
    "INVESTIGATING",
    "AWAITING_APPROVAL",
    "EXECUTING",
    "VERIFYING",
    "ESCALATED",
    "RESOLVED",
    "REOPENED",
]

IntentCategory = Literal[
    "damaged_item",
    "order_tracking",
    "refund",
    "account_access",
    "troubleshooting",
    "unknown",
]

UrgencyLevel = Literal["low", "medium", "high", "critical"]
PriorityLevel = Literal["P1", "P2", "P3", "P4"]
DuplicateAction = Literal["NONE", "AUTO_MERGE", "UNCERTAIN_REVIEW"]
DuplicateReviewStatus = Literal["NONE", "PENDING_HUMAN_REVIEW", "MERGED", "REJECTED"]
DuplicateReviewDecision = Literal["CONFIRM_MERGE", "REJECT_MERGE"]


class AttachmentReference(BaseModel):
    attachment_id: str | None = Field(default=None, max_length=64)
    filename: str = Field(..., min_length=1, max_length=255)
    content_type: str | None = Field(default=None, max_length=128)
    byte_size: int | None = Field(default=None, ge=0)
    checksum_sha256: str | None = Field(default=None, max_length=128)


class CanonicalInboundMessage(BaseModel):
    """Canonical omnichannel inbound message envelope (strictly untrusted customer/channel data)."""

    tenant_id: str = Field(..., min_length=2, max_length=64)
    channel: IntakeChannel
    external_message_id: str = Field(..., min_length=1, max_length=128)
    sender_ref: str = Field(..., min_length=1, max_length=200)
    timestamp: datetime
    conversation_ref: str = Field(..., min_length=1, max_length=128)
    subject: str = Field(default="Support Request", min_length=1, max_length=256)
    text: str = Field(..., min_length=1, max_length=16000)
    attachment_refs: list[AttachmentReference] = Field(default_factory=list)
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


class ChannelWebFormPayload(BaseModel):
    submission_id: str = Field(..., min_length=1, max_length=128)
    session_id: str | None = Field(default=None, max_length=128)
    email: str = Field(..., min_length=3, max_length=160)
    phone: str | None = Field(default=None, max_length=32)
    subject: str = Field(..., min_length=1, max_length=256)
    message: str = Field(..., min_length=1, max_length=16000)
    order_id: str | None = Field(default=None, max_length=64)
    attachments: list[AttachmentReference] = Field(default_factory=list)
    submitted_at: datetime | None = None


class ChannelChatPayload(BaseModel):
    message_id: str = Field(..., min_length=1, max_length=128)
    conversation_id: str = Field(..., min_length=1, max_length=128)
    user_handle: str = Field(..., min_length=1, max_length=200)
    sender_email: str | None = Field(default=None, max_length=160)
    sender_phone: str | None = Field(default=None, max_length=32)
    text: str = Field(..., min_length=1, max_length=16000)
    order_ref: str | None = Field(default=None, max_length=64)
    attachments: list[AttachmentReference] = Field(default_factory=list)
    sent_at: datetime | None = None


class ChannelEmailPayload(BaseModel):
    rfc_message_id: str = Field(..., min_length=1, max_length=128)
    thread_id: str | None = Field(default=None, max_length=128)
    from_address: str = Field(..., min_length=3, max_length=160)
    subject: str = Field(..., min_length=1, max_length=256)
    body_text: str = Field(..., min_length=1, max_length=16000)
    attachments: list[AttachmentReference] = Field(default_factory=list)
    received_at: datetime | None = None


class ChannelTicketAPIPayload(BaseModel):
    external_ticket_id: str = Field(..., min_length=1, max_length=128)
    requester_ref: str = Field(..., min_length=1, max_length=200)
    subject: str = Field(..., min_length=1, max_length=256)
    description: str = Field(..., min_length=1, max_length=16000)
    order_id: str | None = Field(default=None, max_length=64)
    attachment_refs: list[AttachmentReference] = Field(default_factory=list)
    created_at: datetime | None = None


class IntakeExtractedEntities(BaseModel):
    customer_id_hint: str | None = None
    verified_customer_id: str | None = None
    order_id: str | None = None
    email: str | None = None
    phone: str | None = None
    sku: str | None = None
    tracking_id: str | None = None


class IntakeAgentOutput(BaseModel):
    normalized_subject: str
    normalized_text: str
    redacted_text: str
    entities: IntakeExtractedEntities
    missing_fields: list[str] = Field(default_factory=list)
    pii_redacted: bool
    identity_verification_required: bool
    identity_verification_reason: str | None = None
    clarification_needed: bool
    clarification_question: str | None = None
    untrusted_data_warning: bool = True


class EvidenceReference(BaseModel):
    signal_type: str = Field(..., min_length=1, max_length=64)
    rule_or_term: str = Field(..., min_length=1, max_length=128)
    excerpt: str = Field(..., min_length=1, max_length=240)


class ClassifierAgentOutput(BaseModel):
    primary_intent: IntentCategory
    secondary_intents: list[IntentCategory] = Field(default_factory=list)
    is_multi_intent: bool = False
    urgency: UrgencyLevel
    priority: PriorityLevel
    risk_indicators: list[str] = Field(default_factory=list)
    prompt_injection_detected: bool = False
    confidence: float = Field(..., ge=0.0, le=1.0)
    evidence_refs: list[EvidenceReference] = Field(default_factory=list)


class DuplicateCandidateOut(BaseModel):
    candidate_id: str
    tenant_id: str
    source_ticket_id: str
    target_master_ticket_id: str
    same_verified_customer: bool
    matched_order_id: str | None = None
    similarity_score: float = Field(..., ge=0.0, le=1.0)
    deterministic_match: bool
    action: DuplicateAction
    review_status: DuplicateReviewStatus
    reason: str
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime


class DuplicateEvaluationResult(BaseModel):
    action: DuplicateAction
    master_ticket_id: str | None = None
    candidate_id: str | None = None
    similarity_score: float = Field(default=0.0, ge=0.0, le=1.0)
    same_verified_customer: bool = False
    matched_order_id: str | None = None
    reason: str


class DuplicateReviewDecisionRequest(BaseModel):
    decision: DuplicateReviewDecision
    note: str = Field(..., min_length=3, max_length=500)


class TicketChannelMessageOut(BaseModel):
    message_id: str
    channel: IntakeChannel
    external_message_id: str
    conversation_ref: str
    sender_ref_redacted: str
    sender_type: Literal["customer", "system", "agent"]
    redacted_text: str
    attachment_refs: list[AttachmentReference] = Field(default_factory=list)
    received_at: datetime


class LifecycleEventOut(BaseModel):
    event_id: str
    from_status: TicketLifecycleStatus | None = None
    to_status: TicketLifecycleStatus
    actor_user_id: str
    actor_role: str
    reason: str
    occurred_at: datetime


class TicketLifecycleTransitionRequest(BaseModel):
    to_status: TicketLifecycleStatus
    reason: str = Field(..., min_length=3, max_length=500)
    expected_version: int = Field(..., ge=1)


class CustomerFollowUpMessageRequest(BaseModel):
    channel: IntakeChannel = "web_form"
    external_message_id: str = Field(..., min_length=1, max_length=128)
    conversation_ref: str | None = Field(default=None, max_length=128)
    text: str = Field(..., min_length=1, max_length=16000)
    attachment_refs: list[AttachmentReference] = Field(default_factory=list)


class OmnichannelTicketOut(BaseModel):
    ticket_id: str
    tenant_id: str
    master_ticket_id: str | None = None
    customer_id: str | None = None
    identity_verified: bool
    order_id: str | None = None
    primary_channel: IntakeChannel
    linked_channels: list[IntakeChannel] = Field(default_factory=list)
    linked_ticket_ids: list[str] = Field(default_factory=list)
    subject: str
    status: TicketLifecycleStatus
    priority: PriorityLevel
    urgency: UrgencyLevel
    primary_intent: IntentCategory
    secondary_intents: list[IntentCategory] = Field(default_factory=list)
    is_multi_intent: bool
    confidence: float
    risk_indicators: list[str] = Field(default_factory=list)
    prompt_injection_detected: bool
    clarification_needed: bool
    clarification_question: str | None = None
    duplicate_review_status: DuplicateReviewStatus
    sla_first_response_due_at: datetime
    sla_first_responded_at: datetime | None = None
    sla_resolution_due_at: datetime
    resolved_at: datetime | None = None
    escalated_at: datetime | None = None
    reopened_at: datetime | None = None
    version: int
    created_at: datetime
    updated_at: datetime
    messages: list[TicketChannelMessageOut] = Field(default_factory=list)
    lifecycle_history: list[LifecycleEventOut] = Field(default_factory=list)


class OmnichannelIngestResponse(BaseModel):
    canonical_message: CanonicalInboundMessage
    intake: IntakeAgentOutput
    classification: ClassifierAgentOutput
    duplicate: DuplicateEvaluationResult
    ticket: OmnichannelTicketOut
    deduplicated_external_message: bool = False
