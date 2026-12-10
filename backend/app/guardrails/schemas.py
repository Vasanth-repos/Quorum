from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, Field


ChannelType = Literal["email", "chat", "web_form", "ticket_api"]
IntentCategory = Literal[
    "damaged_or_wrong_item",
    "order_tracking",
    "refund_request",
    "profile_or_address_update",
    "account_access",
    "technical_troubleshooting",
    "general_inquiry",
]
PriorityLevel = Literal["P1", "P2", "P3", "P4"]
PermissionTier = Literal["T0", "T1", "T2"]


class InboundMessageRequest(BaseModel):
    channel: ChannelType = "web_form"
    sender_email: str | None = None
    sender_phone: str | None = None
    customer_name: str | None = None
    subject: str = "Customer Support Request"
    message: str = Field(..., min_length=1, max_length=8000)
    order_id: str | None = None
    attachments: list[str] = Field(default_factory=list)
    new_shipping_address: str | None = None


class NormalizedInboundCase(BaseModel):
    channel: ChannelType
    sender_email: str | None = None
    sender_phone: str | None = None
    order_id: str | None = None
    sku: str | None = None
    subject: str
    raw_text: str
    attachments: list[str] = Field(default_factory=list)
    extracted_entities: dict[str, Any] = Field(default_factory=dict)
    duplicate_of_ticket_id: str | None = None
    duplicate_match_type: str | None = None  # exact_order_id | semantic_intent | related | none
    duplicate_similarity: float = 0.0
    missing_fields: list[str] = Field(default_factory=list)


class ClassificationOutput(BaseModel):
    intent_category: IntentCategory
    urgency: Literal["low", "normal", "high", "critical"]
    sentiment: Literal["positive", "neutral", "frustrated", "angry"]
    priority: PriorityLevel
    safety_or_legal_flag: bool = False
    hardware_fault: bool = False
    rationale: str


class PolicyEvaluationResult(BaseModel):
    outcome: Literal["eligible", "not_eligible", "needs_human"]
    tier: PermissionTier
    rule_id: str
    clause_id: str
    policy_version: str
    proposed_action: str
    requires_second_approver: bool = False
    risk_flags: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    handoff_department: str | None = None
    sla_hours: int | None = None


class CustomerFollowUpRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    channel: ChannelType = "chat"
    order_id: str | None = None
    attachments: list[str] = Field(default_factory=list)


class OTPVerifyRequest(BaseModel):
    otp_code: str = Field(..., min_length=4, max_length=12)


class ApprovalDecisionRequest(BaseModel):
    approver_id: str = Field(..., min_length=2, max_length=120)
    decision: Literal["approve", "reject", "edit"]
    note: str = ""
    edited_payload: dict[str, Any] | None = None


class ChaosSwitchUpdate(BaseModel):
    oms_503: bool | None = None
    payment_timeout: bool | None = None
    identity_mismatch: bool | None = None
    high_value_item: bool | None = None
    missing_order_id: bool | None = None
    prompt_injection: bool | None = None


class ToolCallAuditItem(BaseModel):
    tool_name: str
    agent: str
    tier: PermissionTier
    arguments: dict[str, Any]
    idempotency_key: str | None = None
    result_status: str
    latency_ms: float
    timestamp: datetime
