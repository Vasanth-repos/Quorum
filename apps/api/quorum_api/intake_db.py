from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from quorum_api.db import Base, utcnow


class IntakeTicketRecord(Base):
    __tablename__ = "intake_tickets"

    ticket_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    master_ticket_id: Mapped[str | None] = mapped_column(
        ForeignKey("intake_tickets.ticket_id", ondelete="SET NULL"), nullable=True
    )
    customer_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    identity_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    order_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    primary_channel: Mapped[str] = mapped_column(String(24), nullable=False)
    linked_channels_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    linked_ticket_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    subject: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="RECEIVED", nullable=False)
    priority: Mapped[str] = mapped_column(String(8), default="P3", nullable=False)
    urgency: Mapped[str] = mapped_column(String(16), default="medium", nullable=False)
    primary_intent: Mapped[str] = mapped_column(String(32), default="unknown", nullable=False)
    secondary_intents_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    is_multi_intent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    risk_indicators_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    prompt_injection_detected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    clarification_needed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    clarification_question: Mapped[str | None] = mapped_column(Text, nullable=True)
    assigned_to_user_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duplicate_review_status: Mapped[str] = mapped_column(String(32), default="NONE", nullable=False)
    intake_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    classification_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    sla_first_response_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sla_first_responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sla_resolution_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reopened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_customer_activity_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "primary_channel in ('web_form', 'chat', 'email', 'ticket_api')",
            name="ck_intake_tkt_channel",
        ),
        CheckConstraint(
            "status in ('RECEIVED', 'IDENTITY_REQUIRED', 'AWAITING_CUSTOMER', 'INVESTIGATING', "
            "'AWAITING_APPROVAL', 'EXECUTING', 'VERIFYING', 'ESCALATED', 'RESOLVED', 'REOPENED')",
            name="ck_intake_tkt_status",
        ),
        CheckConstraint("priority in ('P1', 'P2', 'P3', 'P4')", name="ck_intake_tkt_priority"),
        CheckConstraint(
            "urgency in ('low', 'medium', 'high', 'critical')",
            name="ck_intake_tkt_urgency",
        ),
        CheckConstraint(
            "duplicate_review_status in ('NONE', 'PENDING_HUMAN_REVIEW', 'MERGED', 'REJECTED')",
            name="ck_intake_tkt_dup_status",
        ),
        Index("ix_intake_tkt_tenant_status", "tenant_id", "status"),
        Index("ix_intake_tkt_tenant_customer_created", "tenant_id", "customer_id", "created_at"),
        Index("ix_intake_tkt_tenant_order", "tenant_id", "order_id"),
    )


class InboundMessageRecord(Base):
    __tablename__ = "intake_inbound_messages"

    message_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    ticket_id: Mapped[str] = mapped_column(
        ForeignKey("intake_tickets.ticket_id", ondelete="CASCADE"), nullable=False
    )
    channel: Mapped[str] = mapped_column(String(24), nullable=False)
    external_message_id: Mapped[str] = mapped_column(String(128), nullable=False)
    conversation_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    sender_ref_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    sender_ref_redacted: Mapped[str] = mapped_column(String(200), nullable=False)
    sender_type: Mapped[str] = mapped_column(String(16), default="customer", nullable=False)
    redacted_text: Mapped[str] = mapped_column(Text, nullable=False)
    text_sha256: Mapped[str] = mapped_column(String(128), nullable=False)
    attachment_refs_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "channel",
            "external_message_id",
            name="uq_intake_msg_tenant_channel_ext",
        ),
        CheckConstraint(
            "sender_type in ('customer', 'system', 'agent')",
            name="ck_intake_msg_sender_type",
        ),
        Index("ix_intake_msg_ticket_received", "tenant_id", "ticket_id", "received_at"),
    )


class TicketLifecycleEventRecord(Base):
    __tablename__ = "intake_ticket_lifecycle_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    ticket_id: Mapped[str] = mapped_column(
        ForeignKey("intake_tickets.ticket_id", ondelete="CASCADE"), nullable=False
    )
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (Index("ix_intake_lifecycle_ticket", "tenant_id", "ticket_id", "occurred_at"),)


class DuplicateCandidateRecord(Base):
    __tablename__ = "intake_duplicate_candidates"

    candidate_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source_ticket_id: Mapped[str] = mapped_column(
        ForeignKey("intake_tickets.ticket_id", ondelete="CASCADE"), nullable=False
    )
    target_master_ticket_id: Mapped[str] = mapped_column(
        ForeignKey("intake_tickets.ticket_id", ondelete="CASCADE"), nullable=False
    )
    same_verified_customer: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    matched_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    similarity_score: Mapped[float] = mapped_column(Float, nullable=False)
    deterministic_match: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    review_status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(String(400), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "action in ('NONE', 'AUTO_MERGE', 'UNCERTAIN_REVIEW')",
            name="ck_intake_dup_action",
        ),
        CheckConstraint(
            "review_status in ('NONE', 'PENDING_HUMAN_REVIEW', 'MERGED', 'REJECTED')",
            name="ck_intake_dup_review_status",
        ),
        Index("ix_intake_dup_tenant_review", "tenant_id", "review_status"),
    )
