from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Customer(Base):
    __tablename__ = "customers"

    customer_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    phone: Mapped[str] = mapped_column(String(40), index=True)
    tier: Mapped[str] = mapped_column(String(32), default="standard")
    address: Mapped[str] = mapped_column(Text)
    payment_last4: Mapped[str] = mapped_column(String(8), default="4242")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Order(Base):
    __tablename__ = "orders"

    order_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.customer_id"), index=True)
    sku: Mapped[str] = mapped_column(String(64))
    product_name: Mapped[str] = mapped_column(String(200))
    item_value: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    status: Mapped[str] = mapped_column(String(32), default="placed")
    shipping_address: Mapped[str] = mapped_column(Text)
    order_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BillingInvoice(Base):
    __tablename__ = "billing_invoices"

    invoice_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    order_id: Mapped[str] = mapped_column(String(64), index=True)
    customer_id: Mapped[str] = mapped_column(String(64), index=True)
    sku: Mapped[str] = mapped_column(String(64))
    product_name: Mapped[str] = mapped_column(String(200))
    amount: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    payment_method_last4: Mapped[str] = mapped_column(String(8), default="4242")
    payment_status: Mapped[str] = mapped_column(String(32), default="paid")
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CarrierShipment(Base):
    __tablename__ = "carrier_shipments"

    tracking_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    order_id: Mapped[str] = mapped_column(String(64), index=True)
    carrier_name: Mapped[str] = mapped_column(String(80), default="BlueDart Express")
    status: Mapped[str] = mapped_column(String(32), default="in_transit")
    last_scan_location: Mapped[str] = mapped_column(String(160))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    estimated_delivery: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scan_history: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)


class Ticket(Base):
    __tablename__ = "tickets"

    ticket_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    master_ticket_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    customer_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    sender_email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    sender_phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    order_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    channel: Mapped[str] = mapped_column(String(32))
    subject: Mapped[str] = mapped_column(String(256), default="Customer Support Inquiry")
    intent_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    priority: Mapped[str] = mapped_column(String(8), default="P3")
    urgency: Mapped[str] = mapped_column(String(32), default="normal")
    sentiment: Mapped[str] = mapped_column(String(32), default="neutral")
    status: Mapped[str] = mapped_column(String(40), default="RECEIVED")
    assigned_team: Mapped[str] = mapped_column(String(64), default="quorum-ai")
    linked_channels: Mapped[list[str]] = mapped_column(JSON, default=list)
    related_ticket_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    messages: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ReplacementRequest(Base):
    __tablename__ = "replacement_requests"

    replacement_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    ticket_id: Mapped[str] = mapped_column(String(64), index=True)
    order_id: Mapped[str] = mapped_column(String(64), index=True)
    customer_id: Mapped[str] = mapped_column(String(64))
    sku: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="CREATED")
    tracking_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RefundDraft(Base):
    __tablename__ = "refund_drafts"

    refund_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    ticket_id: Mapped[str] = mapped_column(String(64), index=True)
    order_id: Mapped[str] = mapped_column(String(64), index=True)
    customer_id: Mapped[str] = mapped_column(String(64))
    amount: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="DRAFT")
    requires_second_approver: Mapped[bool] = mapped_column(Boolean, default=False)
    approver_1: Mapped[str | None] = mapped_column(String(120), nullable=True)
    approver_2: Mapped[str | None] = mapped_column(String(120), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DepartmentHandoff(Base):
    __tablename__ = "department_handoffs"

    handoff_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    ticket_id: Mapped[str] = mapped_column(String(64), index=True)
    department: Mapped[str] = mapped_column(String(80))
    sla_hours: Mapped[int] = mapped_column(Integer, default=24)
    status: Mapped[str] = mapped_column(String(32), default="OPEN")
    summary: Mapped[str] = mapped_column(Text)
    evidence_pack: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CaseStateRecord(Base):
    __tablename__ = "case_states"

    case_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    thread_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(40), default="RECEIVED")
    workflow_stage: Mapped[str] = mapped_column(String(40), default="intake")
    active_node: Mapped[str] = mapped_column(String(40), default="intake")
    identity_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    fraud_flagged: Mapped[bool] = mapped_column(Boolean, default=False)
    otp_code_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    otp_attempts: Mapped[int] = mapped_column(Integer, default=0)
    otp_target_masked: Mapped[str | None] = mapped_column(String(160), nullable=True)
    pending_question: Mapped[str | None] = mapped_column(Text, nullable=True)
    plan: Mapped[list[str]] = mapped_column(JSON, default=list)
    state_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ApprovalRequest(Base):
    __tablename__ = "approval_requests"

    approval_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(String(64), index=True)
    ticket_id: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(80))
    tier: Mapped[str] = mapped_column(String(8), default="T2")
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    clause_id: Mapped[str] = mapped_column(String(120))
    policy_version: Mapped[str] = mapped_column(String(64))
    risk_flags: Mapped[list[str]] = mapped_column(JSON, default=list)
    before_state: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    expected_after_state: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    proposed_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    requires_second_approver: Mapped[bool] = mapped_column(Boolean, default=False)
    approver_1: Mapped[str | None] = mapped_column(String(120), nullable=True)
    approver_2: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="PENDING")
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ApprovalToken(Base):
    __tablename__ = "approval_tokens"

    token_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    approval_id: Mapped[str] = mapped_column(String(64), index=True)
    case_id: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(80))
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    approver: Mapped[str] = mapped_column(String(120))
    used: Mapped[bool] = mapped_column(Boolean, default=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AuditChainEntry(Base):
    __tablename__ = "audit_chain"

    seq_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(String(64), index=True)
    entry_type: Mapped[str] = mapped_column(String(40), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64))
    entry_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ResolutionProofReceipt(Base):
    __tablename__ = "resolution_proof_receipts"

    receipt_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    ticket_id: Mapped[str] = mapped_column(String(64), index=True)
    audit_entry_hash: Mapped[str] = mapped_column(String(64))
    request_summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    verified_facts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    policy_decision: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    agent_handoffs: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    approval: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    tool_calls: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    state_diff: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"

    idempotency_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    tool_name: Mapped[str] = mapped_column(String(80))
    case_id: Mapped[str] = mapped_column(String(64))
    response_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PendingWriteJob(Base):
    __tablename__ = "pending_write_jobs"

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(String(64), index=True)
    tool_name: Mapped[str] = mapped_column(String(80))
    arguments_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    approval_token: Mapped[str | None] = mapped_column(String(256), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="QUEUED")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
