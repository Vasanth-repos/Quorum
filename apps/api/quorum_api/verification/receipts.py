from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from quorum_contracts import CustomerProofReceiptOut, ResolutionProofReceiptOut
from sqlalchemy.orm import Session

from quorum_api.db import utcnow
from quorum_api.ledger_db import ResolutionProofReceiptRecord
from quorum_api.security.pii import redact_pii_dict
from quorum_api.security.rbac import Principal
from quorum_api.verification.ledger import append_ledger_entry

_SENSITIVE_RECEIPT_KEYS = frozenset(
    {
        "shipping_address",
        "new_shipping_address",
        "email",
        "phone",
        "sender_ref",
        "credential_token",
        "token",
        "secret",
        "password",
        "otp",
    }
)


def redact_state_for_receipt(state: dict[str, Any]) -> dict[str, Any]:
    """Produce minimal PII-safe state snapshot for proof receipts."""
    cleaned = redact_pii_dict(dict(state or {}))
    out: dict[str, Any] = {}
    for k, v in cleaned.items():
        if str(k).lower() in _SENSITIVE_RECEIPT_KEYS:
            out[k] = "[REDACTED]"
        else:
            out[k] = v
    return out


def to_full_receipt(rec: ResolutionProofReceiptRecord) -> ResolutionProofReceiptOut:
    return ResolutionProofReceiptOut(
        receipt_id=rec.receipt_id,
        case_id=rec.case_id,
        workflow_id=rec.workflow_id,
        action_id=rec.action_id,
        ticket_id=rec.ticket_id,
        tenant_id=rec.tenant_id,
        proposed_action=rec.proposed_action,
        verification_outcome=rec.verification_outcome,  # type: ignore[arg-type]
        policy_pack=rec.policy_pack,
        policy_version=rec.policy_version,
        clause_ids=list(rec.clause_ids_json or []),
        approval_references=dict(rec.approval_refs_json or {}),
        source_identifiers=dict(rec.source_identifiers_json or {}),
        redacted_before_state=dict(rec.before_state_redacted_json or {}),
        redacted_after_state=dict(rec.after_state_redacted_json or {}),
        expected_postconditions=dict(rec.expected_postconditions_json or {}),
        state_diff=dict(rec.state_diff_json or {}),
        compensation=dict(rec.compensation_json or {}),
        unresolved_dependencies=list(rec.unresolved_dependencies_json or []),
        poll_attempts=rec.poll_attempts,
        audit_seq_id=rec.audit_seq_id,
        audit_entry_hash=rec.audit_entry_hash,
        verified_at=rec.verified_at,
        created_at=rec.created_at,
    )


def to_customer_safe_receipt(rec: ResolutionProofReceiptRecord) -> CustomerProofReceiptOut:
    """Strictly exclude internal operator user IDs, secrets, and unnecessary PII for customers."""
    src_ids = dict(rec.source_identifiers_json or {})
    app_refs = dict(rec.approval_refs_json or {})
    human_approved = bool(
        app_refs.get("approved") or app_refs.get("approval_status") in {"APPROVED", "EXECUTED"}
    )
    before_summary = {
        k: v
        for k, v in (rec.before_state_redacted_json or {}).items()
        if str(k).lower() not in _SENSITIVE_RECEIPT_KEYS and not str(k).lower().endswith("user_id")
    }
    after_summary = {
        k: v
        for k, v in (rec.after_state_redacted_json or {}).items()
        if str(k).lower() not in _SENSITIVE_RECEIPT_KEYS and not str(k).lower().endswith("user_id")
    }
    return CustomerProofReceiptOut(
        receipt_id=rec.receipt_id,
        case_id=rec.case_id,
        order_id=src_ids.get("order_id"),
        proposed_action=rec.proposed_action,
        verification_outcome=rec.verification_outcome,  # type: ignore[arg-type]
        policy_version=rec.policy_version,
        clause_ids=list(rec.clause_ids_json or []),
        human_approved=human_approved,
        redacted_before_summary=before_summary,
        redacted_after_summary=after_summary,
        unresolved_dependencies=list(rec.unresolved_dependencies_json or []),
        audit_entry_hash=rec.audit_entry_hash,
        verified_at=rec.verified_at,
    )


def write_resolution_proof_receipt(
    db: Session,
    *,
    principal: Principal,
    case_id: str,
    workflow_id: str,
    ticket_id: str | None,
    action_id: str,
    proposed_action: str,
    verification_outcome: str,
    policy_pack: str,
    policy_version: str,
    clause_ids: list[str],
    approval_references: dict[str, Any],
    source_identifiers: dict[str, Any],
    before_state: dict[str, Any],
    after_state: dict[str, Any],
    expected_postconditions: dict[str, Any],
    state_diff: dict[str, Any],
    compensation: dict[str, Any],
    unresolved_dependencies: list[dict[str, Any]],
    poll_attempts: int,
    verified_at: datetime,
) -> ResolutionProofReceiptRecord:
    """Create or return the per-workflow Resolution Proof Receipt linked into the hash-chained audit ledger."""
    existing = (
        db.query(ResolutionProofReceiptRecord)
        .filter(
            ResolutionProofReceiptRecord.tenant_id == principal.tenant_id,
            ResolutionProofReceiptRecord.workflow_id == workflow_id,
        )
        .first()
    )
    if existing is not None:
        return existing

    receipt_id = f"RCP-{uuid.uuid4().hex[:10].upper()}"
    safe_before = redact_state_for_receipt(before_state)
    safe_after = redact_state_for_receipt(after_state)
    safe_src = redact_state_for_receipt(source_identifiers)

    audit_row = append_ledger_entry(
        db,
        tenant_id=principal.tenant_id,
        case_id=case_id,
        workflow_id=workflow_id,
        event_type="PROOF_RECEIPT_ISSUED",
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        payload={
            "receipt_id": receipt_id,
            "action_id": action_id,
            "proposed_action": proposed_action,
            "verification_outcome": verification_outcome,
            "policy_version": policy_version,
            "clause_ids": clause_ids,
            "source_identifiers": safe_src,
            "state_diff": state_diff,
            "unresolved_dependencies": unresolved_dependencies,
        },
    )

    rec = ResolutionProofReceiptRecord(
        receipt_id=receipt_id,
        tenant_id=principal.tenant_id,
        case_id=case_id,
        workflow_id=workflow_id,
        action_id=action_id,
        ticket_id=ticket_id,
        proposed_action=proposed_action,
        verification_outcome=verification_outcome,
        policy_pack=policy_pack,
        policy_version=policy_version,
        clause_ids_json=list(clause_ids),
        approval_refs_json=dict(approval_references),
        source_identifiers_json=safe_src,
        before_state_redacted_json=safe_before,
        after_state_redacted_json=safe_after,
        expected_postconditions_json=dict(expected_postconditions),
        state_diff_json=dict(state_diff),
        compensation_json=dict(compensation),
        unresolved_dependencies_json=list(unresolved_dependencies),
        poll_attempts=poll_attempts,
        audit_seq_id=audit_row.seq_id,
        audit_entry_hash=audit_row.entry_hash,
        verified_at=verified_at,
        created_at=utcnow(),
    )
    db.add(rec)
    db.flush()
    return rec
