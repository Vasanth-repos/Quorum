from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from quorum_contracts import (
    AuditChainEntryOut,
    AuditCheckpointOut,
    AuditLedgerExportOut,
    CustomerProofReceiptOut,
    LedgerIntegrityReport,
    ResolutionProofReceiptOut,
)
from sqlalchemy.orm import Session

from quorum_api.db import get_db, utcnow
from quorum_api.ledger_db import (
    AuditChainCheckpointRecord,
    AuditChainEntryRecord,
    ResolutionProofReceiptRecord,
)
from quorum_api.security.audit import record_security_event
from quorum_api.security.rbac import Principal, get_current_principal, require_permission
from quorum_api.verification import (
    create_signed_checkpoint,
    to_customer_safe_receipt,
    to_full_receipt,
    verify_ledger_integrity,
)

router = APIRouter(prefix="/api/v1", tags=["verification-proof-ledger"])


@router.get(
    "/proofs/receipts",
    response_model=dict[str, Any],
    summary="List tenant-scoped Resolution Proof Receipts (customers receive PII-safe views only)",
)
def list_proof_receipts(
    case_id: str | None = Query(default=None),
    workflow_id: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    q = db.query(ResolutionProofReceiptRecord).filter(
        ResolutionProofReceiptRecord.tenant_id == principal.tenant_id
    )
    if case_id:
        q = q.filter(ResolutionProofReceiptRecord.case_id == case_id)
    if workflow_id:
        q = q.filter(ResolutionProofReceiptRecord.workflow_id == workflow_id)

    rows = q.order_by(ResolutionProofReceiptRecord.created_at.desc()).all()
    if principal.role == "customer":
        cid = principal.customer_id or "__none__"
        rows = [r for r in rows if (r.source_identifiers_json or {}).get("customer_id") == cid]
        total = len(rows)
        paged = rows[offset : offset + limit]
        return {
            "items": [to_customer_safe_receipt(r).model_dump(mode="json") for r in paged],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    total = len(rows)
    paged = rows[offset : offset + limit]
    return {
        "items": [to_full_receipt(r).model_dump(mode="json") for r in paged],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get(
    "/proofs/receipts/{receipt_id}",
    response_model=ResolutionProofReceiptOut | CustomerProofReceiptOut,
    summary="Retrieve a tenant-scoped Resolution Proof Receipt (customers receive CustomerProofReceiptOut)",
)
def get_proof_receipt(
    receipt_id: str,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> ResolutionProofReceiptOut | CustomerProofReceiptOut:
    rec = (
        db.query(ResolutionProofReceiptRecord)
        .filter(
            ResolutionProofReceiptRecord.receipt_id == receipt_id,
            ResolutionProofReceiptRecord.tenant_id == principal.tenant_id,
        )
        .first()
    )
    if rec is None:
        raise HTTPException(status_code=404, detail="Resolution proof receipt not found in tenant")
    if principal.role == "customer":
        owner_cid = (rec.source_identifiers_json or {}).get("customer_id")
        if owner_cid != (principal.customer_id or "__none__"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-customer access to resolution proof receipt denied",
            )
        return to_customer_safe_receipt(rec)
    return to_full_receipt(rec)


@router.get(
    "/proofs/receipts/{receipt_id}/customer-view",
    response_model=CustomerProofReceiptOut,
    summary="Return strictly customer-safe proof receipt excluding internal operator IDs and secrets",
)
def get_customer_safe_proof_receipt(
    receipt_id: str,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> CustomerProofReceiptOut:
    rec = (
        db.query(ResolutionProofReceiptRecord)
        .filter(
            ResolutionProofReceiptRecord.receipt_id == receipt_id,
            ResolutionProofReceiptRecord.tenant_id == principal.tenant_id,
        )
        .first()
    )
    if rec is None:
        raise HTTPException(status_code=404, detail="Resolution proof receipt not found in tenant")
    if principal.role == "customer":
        owner_cid = (rec.source_identifiers_json or {}).get("customer_id")
        if owner_cid != (principal.customer_id or "__none__"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-customer access to resolution proof receipt denied",
            )
    return to_customer_safe_receipt(rec)


@router.post(
    "/audit-ledger/checkpoints",
    response_model=AuditCheckpointOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a separately signed / externally anchorable checkpoint of the audit ledger head",
)
def create_audit_ledger_checkpoint(
    principal: Principal = Depends(require_permission("audit:read")),
    db: Session = Depends(get_db),
) -> AuditCheckpointOut:
    chk = create_signed_checkpoint(db, tenant_id=principal.tenant_id)
    if chk is None:
        raise HTTPException(status_code=404, detail="No audit ledger entries present to checkpoint")
    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="AUDIT_CHECKPOINT_CREATED",
        resource_type="audit_chain_checkpoint",
        resource_id=chk.checkpoint_id,
        outcome="ALLOWED",
        metadata={"through_seq_id": chk.through_seq_id},
    )
    db.commit()
    return AuditCheckpointOut(
        checkpoint_id=chk.checkpoint_id,
        tenant_id=chk.tenant_id,
        through_seq_id=chk.through_seq_id,
        head_entry_id=chk.head_entry_id,
        head_hash=chk.head_hash,
        entry_count=chk.entry_count,
        checkpoint_hmac=chk.checkpoint_hmac,
        anchor_uri=chk.anchor_uri,
        created_at=chk.created_at,
    )


@router.get(
    "/audit-ledger/verify",
    response_model=LedgerIntegrityReport,
    summary="Verify hash-chain integrity and signed checkpoint consistency for the tenant audit ledger",
)
def verify_audit_ledger(
    principal: Principal = Depends(require_permission("audit:read")),
    db: Session = Depends(get_db),
) -> LedgerIntegrityReport:
    report = verify_ledger_integrity(db, tenant_id=principal.tenant_id)
    return LedgerIntegrityReport(**report)


@router.get(
    "/audit-ledger/export",
    response_model=AuditLedgerExportOut,
    summary="Export canonicalized redacted audit chain entries, signed checkpoints, and integrity report",
)
def export_audit_ledger(
    principal: Principal = Depends(require_permission("audit:read")),
    db: Session = Depends(get_db),
) -> AuditLedgerExportOut:
    entries = (
        db.query(AuditChainEntryRecord)
        .filter(AuditChainEntryRecord.tenant_id == principal.tenant_id)
        .order_by(AuditChainEntryRecord.seq_id.asc())
        .all()
    )
    checkpoints = (
        db.query(AuditChainCheckpointRecord)
        .filter(AuditChainCheckpointRecord.tenant_id == principal.tenant_id)
        .order_by(AuditChainCheckpointRecord.through_seq_id.asc())
        .all()
    )
    integrity = LedgerIntegrityReport(**verify_ledger_integrity(db, tenant_id=principal.tenant_id))
    return AuditLedgerExportOut(
        tenant_id=principal.tenant_id,
        exported_at=utcnow(),
        integrity=integrity,
        entries=[
            AuditChainEntryOut(
                seq_id=e.seq_id,
                entry_id=e.entry_id,
                tenant_id=e.tenant_id,
                case_id=e.case_id,
                workflow_id=e.workflow_id,
                event_type=e.event_type,
                actor_user_id=e.actor_user_id,
                actor_role=e.actor_role,
                payload_redacted=dict(e.payload_redacted_json or {}),
                canonical_payload_sha256=e.canonical_payload_sha256,
                prev_hash=e.prev_hash,
                entry_hash=e.entry_hash,
                created_at=e.created_at,
            )
            for e in entries
        ],
        checkpoints=[
            AuditCheckpointOut(
                checkpoint_id=c.checkpoint_id,
                tenant_id=c.tenant_id,
                through_seq_id=c.through_seq_id,
                head_entry_id=c.head_entry_id,
                head_hash=c.head_hash,
                entry_count=c.entry_count,
                checkpoint_hmac=c.checkpoint_hmac,
                anchor_uri=c.anchor_uri,
                created_at=c.created_at,
            )
            for c in checkpoints
        ],
    )
