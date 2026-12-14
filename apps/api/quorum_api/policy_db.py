from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from quorum_api.db import Base, utcnow


class PolicyDecisionRecord(Base):
    __tablename__ = "policy_decisions"

    decision_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    case_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    ticket_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    intent_category: Mapped[str] = mapped_column(String(64), nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    policy_pack: Mapped[str] = mapped_column(String(80), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(80), nullable=False)
    clause_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    evaluated_conditions_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    evidence_refs_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    risk_tier: Mapped[str] = mapped_column(String(4), nullable=False)
    proposed_action: Mapped[str] = mapped_column(String(80), nullable=False)
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    parameters_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    source_state_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    source_state_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    required_roles_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    requires_dual_approval: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_synthetic_policy: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    untrusted_llm_proposal_ignored: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reasons_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        CheckConstraint(
            "decision in ('ALLOW', 'DENY', 'CLARIFICATION_REQUIRED', 'APPROVAL_REQUIRED')",
            name="ck_pol_dec_outcome",
        ),
        CheckConstraint("risk_tier in ('T0', 'T1', 'T2')", name="ck_pol_dec_tier"),
        Index("ix_pol_dec_tenant_case", "tenant_id", "case_id"),
    )


class ApprovalRequestRecord(Base):
    __tablename__ = "approval_requests"

    approval_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    case_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    ticket_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decision_id: Mapped[str] = mapped_column(
        ForeignKey("policy_decisions.decision_id", ondelete="RESTRICT"), nullable=False
    )
    order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    proposed_action: Mapped[str] = mapped_column(String(80), nullable=False)
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    parameters_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    amount_minor: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    evidence_refs_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    clause_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    before_preview_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    after_preview_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    source_state_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    required_roles_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    requires_dual_approval: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    requested_by_user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="PENDING", nullable=False)

    approver_1_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approver_1_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    approved_1_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    approver_2_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approver_2_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    approved_2_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    info_request_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint("amount_minor >= 0", name="ck_app_req_amount_nonneg"),
        CheckConstraint("length(currency) = 3", name="ck_app_req_currency_len"),
        CheckConstraint(
            "status in ('PENDING', 'PARTIALLY_APPROVED', 'APPROVED', 'REJECTED', 'INFO_REQUESTED', 'EXPIRED', 'INVALIDATED', 'EXECUTED')",
            name="ck_app_req_status",
        ),
        Index("ix_app_req_tenant_status", "tenant_id", "status"),
    )


class ApprovalCredentialRecord(Base):
    __tablename__ = "approval_credentials"

    credential_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    approval_id: Mapped[str] = mapped_column(
        ForeignKey("approval_requests.approval_id", ondelete="CASCADE"), nullable=False
    )
    case_id: Mapped[str] = mapped_column(String(64), nullable=False)
    proposed_action: Mapped[str] = mapped_column(String(80), nullable=False)
    parameters_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    amount_minor: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    binding_hmac: Mapped[str] = mapped_column(String(128), nullable=False)
    used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_app_cred_token_hash"),
        Index("ix_app_cred_tenant_approval", "tenant_id", "approval_id"),
    )
