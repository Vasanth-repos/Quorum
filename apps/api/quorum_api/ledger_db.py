from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, DateTime, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from quorum_api.db import Base, utcnow


class AuditChainEntryRecord(Base):
    """
    Append-only canonical audit ledger entry chained via SHA-256.
    Note: Database hash chains provide tamper evidence rather than physical immutability;
    tampering is detected by verifying against separately signed/externally anchored checkpoints.
    """

    __tablename__ = "audit_chain_entries"

    seq_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entry_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    case_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    workflow_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    payload_redacted_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    canonical_payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    entry_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_at_iso: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (Index("ix_audit_chain_tenant_seq", "tenant_id", "seq_id"),)


class AuditChainCheckpointRecord(Base):
    """Separately signed periodic checkpoint anchored for independent tamper detection."""

    __tablename__ = "audit_chain_checkpoints"

    checkpoint_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    through_seq_id: Mapped[int] = mapped_column(Integer, nullable=False)
    head_entry_id: Mapped[str] = mapped_column(String(64), nullable=False)
    head_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    entry_count: Mapped[int] = mapped_column(Integer, nullable=False)
    checkpoint_hmac: Mapped[str] = mapped_column(String(64), nullable=False)
    anchor_uri: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at_iso: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (UniqueConstraint("tenant_id", "through_seq_id", name="uq_audit_chk_tenant_seq"),)


class ResolutionProofReceiptRecord(Base):
    __tablename__ = "resolution_proof_receipts"

    receipt_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    case_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    workflow_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    action_id: Mapped[str] = mapped_column(String(64), nullable=False)
    ticket_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    proposed_action: Mapped[str] = mapped_column(String(80), nullable=False)
    verification_outcome: Mapped[str] = mapped_column(String(40), nullable=False)
    policy_pack: Mapped[str] = mapped_column(String(80), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    clause_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    approval_refs_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    source_identifiers_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    before_state_redacted_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    after_state_redacted_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    expected_postconditions_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    state_diff_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    compensation_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    unresolved_dependencies_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    poll_attempts: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    audit_seq_id: Mapped[int] = mapped_column(Integer, nullable=False)
    audit_entry_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "verification_outcome in ('VERIFIED_SUCCESS', 'PARTIAL_COMPLETION', "
            "'VERIFICATION_PENDING', 'STATE_MISMATCH', 'UNKNOWN_EXTERNAL_OUTCOME', 'VERIFICATION_FAILURE')",
            name="ck_proof_receipt_outcome",
        ),
        Index("ix_proof_receipt_tenant_case", "tenant_id", "case_id"),
    )
