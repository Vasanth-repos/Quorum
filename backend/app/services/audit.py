from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import AuditChainEntry, ResolutionProofReceipt


GENESIS_HASH = "0" * 64


def _canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


def compute_entry_hash(prev_hash: str, case_id: str, entry_type: str, payload: dict[str, Any], ts_iso: str) -> str:
    material = f"{prev_hash}|{case_id}|{entry_type}|{ts_iso}|{_canonical_json(payload)}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def append_audit_entry(
    db: Session,
    *,
    case_id: str,
    entry_type: str,
    payload: dict[str, Any],
) -> AuditChainEntry:
    """Append a tamper-evident hash-chained record to the audit log."""
    last = db.query(AuditChainEntry).order_by(AuditChainEntry.seq_id.desc()).first()
    prev_hash = last.entry_hash if last else GENESIS_HASH
    now = datetime.now(timezone.utc)
    ts_iso = now.isoformat()
    safe_payload = dict(payload)
    safe_payload["_ts"] = ts_iso
    entry_hash = compute_entry_hash(prev_hash, case_id, entry_type, safe_payload, ts_iso)
    row = AuditChainEntry(
        case_id=case_id,
        entry_type=entry_type,
        payload=safe_payload,
        prev_hash=prev_hash,
        entry_hash=entry_hash,
        created_at=now,
    )
    db.add(row)
    db.flush()
    return row


def verify_audit_chain(db: Session) -> dict[str, Any]:
    """Verify full SHA-256 hash chain integrity across all audit entries."""
    entries = db.query(AuditChainEntry).order_by(AuditChainEntry.seq_id.asc()).all()
    expected_prev = GENESIS_HASH
    for row in entries:
        if row.prev_hash != expected_prev:
            return {
                "valid": False,
                "checked_entries": row.seq_id,
                "broken_at_seq_id": row.seq_id,
                "reason": "prev_hash mismatch",
            }
        ts_iso = row.payload.get("_ts") or row.created_at.isoformat()
        recomputed = compute_entry_hash(row.prev_hash, row.case_id, row.entry_type, row.payload, ts_iso)
        if recomputed != row.entry_hash:
            return {
                "valid": False,
                "checked_entries": row.seq_id,
                "broken_at_seq_id": row.seq_id,
                "reason": "entry_hash payload tampering detected",
            }
        expected_prev = row.entry_hash
    return {
        "valid": True,
        "checked_entries": len(entries),
        "head_hash": expected_prev,
    }


def write_resolution_proof_receipt(
    db: Session,
    *,
    case_id: str,
    ticket_id: str,
    request_summary: dict[str, Any],
    verified_facts: dict[str, Any],
    policy_decision: dict[str, Any],
    agent_handoffs: list[dict[str, Any]],
    approval: dict[str, Any] | None,
    tool_calls: list[dict[str, Any]],
    state_diff: dict[str, Any],
) -> ResolutionProofReceipt:
    """Create or return the per-case Resolution Proof Receipt linked into the hash chain."""
    existing = db.query(ResolutionProofReceipt).filter(ResolutionProofReceipt.case_id == case_id).first()
    if existing:
        return existing

    receipt_id = f"RCP-{uuid.uuid4().hex[:8].upper()}"
    receipt_payload = {
        "receipt_id": receipt_id,
        "case_id": case_id,
        "ticket_id": ticket_id,
        "request": request_summary,
        "verified_facts": verified_facts,
        "policy_decision": policy_decision,
        "agent_handoffs": agent_handoffs,
        "approval": approval,
        "tool_calls": tool_calls,
        "state_diff": state_diff,
    }
    audit_row = append_audit_entry(
        db,
        case_id=case_id,
        entry_type="PROOF_RECEIPT",
        payload=receipt_payload,
    )
    receipt = ResolutionProofReceipt(
        receipt_id=receipt_id,
        case_id=case_id,
        ticket_id=ticket_id,
        audit_entry_hash=audit_row.entry_hash,
        request_summary=request_summary,
        verified_facts=verified_facts,
        policy_decision=policy_decision,
        agent_handoffs=agent_handoffs,
        approval=approval,
        tool_calls=tool_calls,
        state_diff=state_diff,
    )
    db.add(receipt)
    db.flush()
    return receipt
