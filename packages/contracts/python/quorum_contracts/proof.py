from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

VerificationOutcomeStatus = Literal[
    "VERIFIED_SUCCESS",
    "PARTIAL_COMPLETION",
    "VERIFICATION_PENDING",
    "STATE_MISMATCH",
    "UNKNOWN_EXTERNAL_OUTCOME",
    "VERIFICATION_FAILURE",
]

CompensationStatus = Literal[
    "NONE_REQUIRED",
    "COMPENSATED",
    "NOT_SAFE_ESCALATED",
    "COMPENSATION_FAILED",
]


class ResolutionProofReceiptOut(BaseModel):
    receipt_id: str
    case_id: str
    workflow_id: str
    action_id: str
    ticket_id: str | None = None
    tenant_id: str
    proposed_action: str
    verification_outcome: VerificationOutcomeStatus
    policy_pack: str
    policy_version: str
    clause_ids: list[str] = Field(default_factory=list)
    approval_references: dict[str, Any] = Field(default_factory=dict)
    source_identifiers: dict[str, Any] = Field(default_factory=dict)
    redacted_before_state: dict[str, Any] = Field(default_factory=dict)
    redacted_after_state: dict[str, Any] = Field(default_factory=dict)
    expected_postconditions: dict[str, Any] = Field(default_factory=dict)
    state_diff: dict[str, Any] = Field(default_factory=dict)
    compensation: dict[str, Any] = Field(default_factory=dict)
    unresolved_dependencies: list[dict[str, Any]] = Field(default_factory=list)
    poll_attempts: int = 1
    audit_seq_id: int
    audit_entry_hash: str
    verified_at: datetime
    created_at: datetime


class CustomerProofReceiptOut(BaseModel):
    """Customer-safe receipt view strictly excluding internal approver IDs, secrets, and unnecessary PII."""

    receipt_id: str
    case_id: str
    order_id: str | None = None
    proposed_action: str
    verification_outcome: VerificationOutcomeStatus
    policy_version: str
    clause_ids: list[str] = Field(default_factory=list)
    human_approved: bool = False
    redacted_before_summary: dict[str, Any] = Field(default_factory=dict)
    redacted_after_summary: dict[str, Any] = Field(default_factory=dict)
    unresolved_dependencies: list[dict[str, Any]] = Field(default_factory=list)
    audit_entry_hash: str
    verified_at: datetime


class AuditChainEntryOut(BaseModel):
    seq_id: int
    entry_id: str
    tenant_id: str
    case_id: str
    workflow_id: str | None = None
    event_type: str
    actor_user_id: str | None = None
    actor_role: str | None = None
    payload_redacted: dict[str, Any] = Field(default_factory=dict)
    canonical_payload_sha256: str
    prev_hash: str
    entry_hash: str
    created_at: datetime


class AuditCheckpointOut(BaseModel):
    checkpoint_id: str
    tenant_id: str
    through_seq_id: int
    head_entry_id: str
    head_hash: str
    entry_count: int
    checkpoint_hmac: str
    anchor_uri: str | None = None
    created_at: datetime


class LedgerIntegrityReport(BaseModel):
    valid: bool
    tenant_id: str
    checked_entries: int
    checked_checkpoints: int
    head_seq_id: int | None = None
    head_hash: str | None = None
    broken_at_seq_id: int | None = None
    broken_checkpoint_id: str | None = None
    reason: str | None = None
    limitations_notice: str = (
        "Database hash chaining is tamper-evident, not inherently immutable against privileged database admins; "
        "tampering detection relies on verification against separately signed/externally anchored checkpoints."
    )
    verified_at: datetime


class AuditLedgerExportOut(BaseModel):
    tenant_id: str
    exported_at: datetime
    integrity: LedgerIntegrityReport
    entries: list[AuditChainEntryOut] = Field(default_factory=list)
    checkpoints: list[AuditCheckpointOut] = Field(default_factory=list)
