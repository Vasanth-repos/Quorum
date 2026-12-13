from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db.models import AuditChainEntry, ResolutionProofReceipt
from app.db.session import get_db
from app.services.audit import verify_audit_chain
from app.services.auth import AuthUser, require_role

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("/receipts")
def list_receipts(
    db: Session = Depends(get_db),
    _user: AuthUser = Depends(require_role("supervisor")),
) -> list[dict[str, Any]]:
    rows = db.query(ResolutionProofReceipt).order_by(ResolutionProofReceipt.verified_at.desc()).all()
    return [
        {
            "receipt_id": r.receipt_id,
            "case_id": r.case_id,
            "ticket_id": r.ticket_id,
            "audit_entry_hash": r.audit_entry_hash,
            "request_summary": r.request_summary,
            "verified_facts": r.verified_facts,
            "policy_decision": r.policy_decision,
            "agent_handoffs": r.agent_handoffs,
            "approval": r.approval,
            "tool_calls": r.tool_calls,
            "state_diff": r.state_diff,
            "verified_at": r.verified_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/receipts/{case_id}")
def get_receipt_by_case(
    case_id: str,
    db: Session = Depends(get_db),
    _user: AuthUser = Depends(require_role("supervisor")),
) -> dict[str, Any]:
    r = db.query(ResolutionProofReceipt).filter(ResolutionProofReceipt.case_id == case_id).first()
    if not r:
        raise HTTPException(status_code=404, detail=f"Receipt for case {case_id} not found")
    return {
        "receipt_id": r.receipt_id,
        "case_id": r.case_id,
        "ticket_id": r.ticket_id,
        "audit_entry_hash": r.audit_entry_hash,
        "request_summary": r.request_summary,
        "verified_facts": r.verified_facts,
        "policy_decision": r.policy_decision,
        "agent_handoffs": r.agent_handoffs,
        "approval": r.approval,
        "tool_calls": r.tool_calls,
        "state_diff": r.state_diff,
        "verified_at": r.verified_at.isoformat(),
    }


@router.get("/chain")
def get_audit_chain(
    limit: int = 100,
    db: Session = Depends(get_db),
    _user: AuthUser = Depends(require_role("supervisor")),
) -> dict[str, Any]:
    entries = db.query(AuditChainEntry).order_by(AuditChainEntry.seq_id.desc()).limit(limit).all()
    integrity = verify_audit_chain(db)
    return {
        "integrity": integrity,
        "entries": [
            {
                "seq_id": e.seq_id,
                "case_id": e.case_id,
                "entry_type": e.entry_type,
                "payload": e.payload,
                "prev_hash": e.prev_hash,
                "entry_hash": e.entry_hash,
                "created_at": e.created_at.isoformat(),
            }
            for e in entries
        ],
    }


@router.get("/verify")
def verify_chain_endpoint(
    db: Session = Depends(get_db),
    _user: AuthUser = Depends(require_role("supervisor")),
) -> dict[str, Any]:
    return verify_audit_chain(db)
