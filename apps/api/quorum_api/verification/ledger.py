from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import utcnow
from quorum_api.ledger_db import (
    AuditChainCheckpointRecord,
    AuditChainEntryRecord,
    ResolutionProofReceiptRecord,
)
from quorum_api.security.pii import redact_pii_dict

GENESIS_HASH = "0" * 64


def canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


def compute_entry_hash(
    *,
    prev_hash: str,
    tenant_id: str,
    entry_id: str,
    case_id: str,
    event_type: str,
    ts_iso: str,
    canonical_payload_sha256: str,
) -> str:
    material = "|".join(
        [
            prev_hash,
            tenant_id,
            entry_id,
            case_id,
            event_type,
            ts_iso,
            canonical_payload_sha256,
        ]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def sign_checkpoint_hmac(
    *,
    checkpoint_id: str,
    tenant_id: str,
    through_seq_id: int,
    head_entry_id: str,
    head_hash: str,
    entry_count: int,
    created_at_iso: str,
) -> str:
    material = "|".join(
        [
            checkpoint_id,
            tenant_id,
            str(through_seq_id),
            head_entry_id,
            head_hash,
            str(entry_count),
            created_at_iso,
        ]
    ).encode("utf-8")
    return hmac.new(
        settings.quorum_audit_anchor_hmac_secret.encode("utf-8"),
        material,
        hashlib.sha256,
    ).hexdigest()


def _write_external_anchor(checkpoint: AuditChainCheckpointRecord) -> str | None:
    anchor_raw = (settings.quorum_audit_anchor_path or "").strip()
    if not anchor_raw:
        return None
    path = Path(anchor_raw)
    if not path.is_absolute():
        repo_root = Path(__file__).resolve().parents[4]
        path = (repo_root / path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "checkpoint_id": checkpoint.checkpoint_id,
        "tenant_id": checkpoint.tenant_id,
        "through_seq_id": checkpoint.through_seq_id,
        "head_entry_id": checkpoint.head_entry_id,
        "head_hash": checkpoint.head_hash,
        "entry_count": checkpoint.entry_count,
        "checkpoint_hmac": checkpoint.checkpoint_hmac,
        "created_at": checkpoint.created_at_iso,
    }
    with path.open("a", encoding="utf-8") as handle:
        handle.write(canonical_json(record) + "\n")
    return path.as_uri()


def create_signed_checkpoint(
    db: Session,
    *,
    tenant_id: str,
) -> AuditChainCheckpointRecord | None:
    """Create and separately sign/anchor a checkpoint at the tenant's current chain head."""
    head = (
        db.query(AuditChainEntryRecord)
        .filter(AuditChainEntryRecord.tenant_id == tenant_id)
        .order_by(AuditChainEntryRecord.seq_id.desc())
        .first()
    )
    if head is None:
        return None

    existing = (
        db.query(AuditChainCheckpointRecord)
        .filter(
            AuditChainCheckpointRecord.tenant_id == tenant_id,
            AuditChainCheckpointRecord.through_seq_id == head.seq_id,
        )
        .first()
    )
    if existing is not None:
        return existing

    entry_count = (
        db.query(AuditChainEntryRecord)
        .filter(
            AuditChainEntryRecord.tenant_id == tenant_id,
            AuditChainEntryRecord.seq_id <= head.seq_id,
        )
        .count()
    )
    now = utcnow()
    ts_iso = now.isoformat()
    chk_id = f"CHK-{uuid.uuid4().hex[:10].upper()}"
    chk_hmac = sign_checkpoint_hmac(
        checkpoint_id=chk_id,
        tenant_id=tenant_id,
        through_seq_id=head.seq_id,
        head_entry_id=head.entry_id,
        head_hash=head.entry_hash,
        entry_count=entry_count,
        created_at_iso=ts_iso,
    )
    chk = AuditChainCheckpointRecord(
        checkpoint_id=chk_id,
        tenant_id=tenant_id,
        through_seq_id=head.seq_id,
        head_entry_id=head.entry_id,
        head_hash=head.entry_hash,
        entry_count=entry_count,
        checkpoint_hmac=chk_hmac,
        anchor_uri=None,
        created_at_iso=ts_iso,
        created_at=now,
    )
    chk.anchor_uri = _write_external_anchor(chk)
    db.add(chk)
    db.flush()
    return chk


def append_ledger_entry(
    db: Session,
    *,
    tenant_id: str,
    case_id: str,
    workflow_id: str | None,
    event_type: str,
    actor_user_id: str | None,
    actor_role: str | None,
    payload: dict[str, Any],
) -> AuditChainEntryRecord:
    """Append a canonicalized, PII-scrubbed, hash-chained entry and emit periodic checkpoints."""
    last = (
        db.query(AuditChainEntryRecord)
        .filter(AuditChainEntryRecord.tenant_id == tenant_id)
        .order_by(AuditChainEntryRecord.seq_id.desc())
        .first()
    )
    prev_hash = last.entry_hash if last else GENESIS_HASH
    now = utcnow()
    ts_iso = now.isoformat()
    entry_id = f"AUD-{uuid.uuid4().hex[:12].upper()}"
    safe_payload = redact_pii_dict(payload)
    canon_str = canonical_json(safe_payload)
    payload_sha = hashlib.sha256(canon_str.encode("utf-8")).hexdigest()
    entry_hash = compute_entry_hash(
        prev_hash=prev_hash,
        tenant_id=tenant_id,
        entry_id=entry_id,
        case_id=case_id,
        event_type=event_type,
        ts_iso=ts_iso,
        canonical_payload_sha256=payload_sha,
    )
    row = AuditChainEntryRecord(
        entry_id=entry_id,
        tenant_id=tenant_id,
        case_id=case_id,
        workflow_id=workflow_id,
        event_type=event_type,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        payload_redacted_json=safe_payload,
        canonical_payload_sha256=payload_sha,
        prev_hash=prev_hash,
        entry_hash=entry_hash,
        created_at_iso=ts_iso,
        created_at=now,
    )
    db.add(row)
    db.flush()

    interval = max(1, int(settings.quorum_audit_checkpoint_interval))
    total = db.query(AuditChainEntryRecord).filter(AuditChainEntryRecord.tenant_id == tenant_id).count()
    if total % interval == 0:
        create_signed_checkpoint(db, tenant_id=tenant_id)
    return row


def verify_ledger_integrity(db: Session, *, tenant_id: str) -> dict[str, Any]:
    """Verify hash-chain continuity, canonical payload hashes, and signed checkpoint anchors."""
    entries = (
        db.query(AuditChainEntryRecord)
        .filter(AuditChainEntryRecord.tenant_id == tenant_id)
        .order_by(AuditChainEntryRecord.seq_id.asc())
        .all()
    )
    checkpoints = (
        db.query(AuditChainCheckpointRecord)
        .filter(AuditChainCheckpointRecord.tenant_id == tenant_id)
        .order_by(AuditChainCheckpointRecord.through_seq_id.asc())
        .all()
    )
    expected_prev = GENESIS_HASH
    by_seq: dict[int, AuditChainEntryRecord] = {}
    for row in entries:
        by_seq[row.seq_id] = row
        if row.prev_hash != expected_prev:
            return {
                "valid": False,
                "tenant_id": tenant_id,
                "checked_entries": len(by_seq),
                "checked_checkpoints": 0,
                "broken_at_seq_id": row.seq_id,
                "reason": "prev_hash linkage mismatch",
                "verified_at": utcnow(),
            }
        recomputed_payload_sha = hashlib.sha256(
            canonical_json(row.payload_redacted_json).encode("utf-8")
        ).hexdigest()
        if recomputed_payload_sha != row.canonical_payload_sha256:
            return {
                "valid": False,
                "tenant_id": tenant_id,
                "checked_entries": len(by_seq),
                "checked_checkpoints": 0,
                "broken_at_seq_id": row.seq_id,
                "reason": "canonical_payload_sha256 mismatch (payload altered)",
                "verified_at": utcnow(),
            }
        recomputed_hash = compute_entry_hash(
            prev_hash=row.prev_hash,
            tenant_id=row.tenant_id,
            entry_id=row.entry_id,
            case_id=row.case_id,
            event_type=row.event_type,
            ts_iso=row.created_at_iso,
            canonical_payload_sha256=row.canonical_payload_sha256,
        )
        if recomputed_hash != row.entry_hash:
            return {
                "valid": False,
                "tenant_id": tenant_id,
                "checked_entries": len(by_seq),
                "checked_checkpoints": 0,
                "broken_at_seq_id": row.seq_id,
                "reason": "entry_hash mismatch (record modified)",
                "verified_at": utcnow(),
            }
        expected_prev = row.entry_hash

    checked_chks = 0
    for chk in checkpoints:
        expected_hmac = sign_checkpoint_hmac(
            checkpoint_id=chk.checkpoint_id,
            tenant_id=chk.tenant_id,
            through_seq_id=chk.through_seq_id,
            head_entry_id=chk.head_entry_id,
            head_hash=chk.head_hash,
            entry_count=chk.entry_count,
            created_at_iso=chk.created_at_iso,
        )
        if not hmac.compare_digest(expected_hmac, chk.checkpoint_hmac):
            return {
                "valid": False,
                "tenant_id": tenant_id,
                "checked_entries": len(entries),
                "checked_checkpoints": checked_chks + 1,
                "broken_checkpoint_id": chk.checkpoint_id,
                "reason": "checkpoint_hmac signature invalid",
                "verified_at": utcnow(),
            }
        target_entry = by_seq.get(chk.through_seq_id)
        if target_entry is None or target_entry.entry_hash != chk.head_hash:
            return {
                "valid": False,
                "tenant_id": tenant_id,
                "checked_entries": len(entries),
                "checked_checkpoints": checked_chks + 1,
                "broken_at_seq_id": chk.through_seq_id,
                "broken_checkpoint_id": chk.checkpoint_id,
                "reason": "database hash chain diverges from separately signed checkpoint head_hash",
                "verified_at": utcnow(),
            }
        checked_chks += 1

    receipts = (
        db.query(ResolutionProofReceiptRecord)
        .filter(ResolutionProofReceiptRecord.tenant_id == tenant_id)
        .all()
    )
    for rcpt in receipts:
        linked = by_seq.get(rcpt.audit_seq_id)
        if (
            linked is None
            or linked.entry_hash != rcpt.audit_entry_hash
            or linked.event_type != "PROOF_RECEIPT_ISSUED"
        ):
            return {
                "valid": False,
                "tenant_id": tenant_id,
                "checked_entries": len(entries),
                "checked_checkpoints": checked_chks,
                "broken_at_seq_id": rcpt.audit_seq_id,
                "reason": f"Resolution proof receipt {rcpt.receipt_id} linkage mismatch with audit chain",
                "verified_at": utcnow(),
            }
        expected_receipt_fields = redact_pii_dict(
            {
                "receipt_id": rcpt.receipt_id,
                "action_id": rcpt.action_id,
                "proposed_action": rcpt.proposed_action,
                "verification_outcome": rcpt.verification_outcome,
                "policy_version": rcpt.policy_version,
                "clause_ids": list(rcpt.clause_ids_json or []),
                "state_diff": dict(rcpt.state_diff_json or {}),
                "unresolved_dependencies": list(rcpt.unresolved_dependencies_json or []),
            }
        )
        recorded = linked.payload_redacted_json or {}
        if any(recorded.get(k) != v for k, v in expected_receipt_fields.items()):
            return {
                "valid": False,
                "tenant_id": tenant_id,
                "checked_entries": len(entries),
                "checked_checkpoints": checked_chks,
                "broken_at_seq_id": rcpt.audit_seq_id,
                "reason": f"Resolution proof receipt {rcpt.receipt_id} payload modified vs audit ledger",
                "verified_at": utcnow(),
            }

    head_row = entries[-1] if entries else None
    return {
        "valid": True,
        "tenant_id": tenant_id,
        "checked_entries": len(entries),
        "checked_checkpoints": checked_chks,
        "head_seq_id": head_row.seq_id if head_row else None,
        "head_hash": head_row.entry_hash if head_row else None,
        "verified_at": utcnow(),
    }


def as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
