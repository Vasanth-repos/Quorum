from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.agents.orchestrator import get_orchestrator
from app.api.websocket import broadcaster
from app.db.models import ApprovalRequest, CaseStateRecord, DepartmentHandoff, RefundDraft, Ticket
from app.db.session import get_db
from app.guardrails.schemas import ApprovalDecisionRequest
from app.services.audit import append_audit_entry
from app.services.auth import AuthUser, require_role
from app.services.tokens import mint_approval_token, verify_and_consume_approval_token

router = APIRouter(prefix="/api", tags=["approvals"])


class ReleaseRefundBody(BaseModel):
    approver_id: str
    second_approver_id: str | None = None


@router.get("/approvals")
def list_approvals(
    db: Session = Depends(get_db),
    _user: AuthUser = Depends(require_role("supervisor")),
) -> list[dict[str, Any]]:
    rows = db.query(ApprovalRequest).order_by(ApprovalRequest.created_at.desc()).all()
    return [
        {
            "approval_id": r.approval_id,
            "case_id": r.case_id,
            "ticket_id": r.ticket_id,
            "action": r.action,
            "tier": r.tier,
            "amount": r.amount,
            "clause_id": r.clause_id,
            "policy_version": r.policy_version,
            "risk_flags": r.risk_flags,
            "before_state": r.before_state,
            "expected_after_state": r.expected_after_state,
            "proposed_payload": r.proposed_payload,
            "requires_second_approver": r.requires_second_approver,
            "approver_1": r.approver_1,
            "approver_2": r.approver_2,
            "status": r.status,
            "decision_note": r.decision_note,
            "created_at": r.created_at.isoformat(),
            "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None,
        }
        for r in rows
    ]


@router.post("/approvals/{approval_id}/decide")
def decide_approval(
    approval_id: str,
    body: ApprovalDecisionRequest,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_role("supervisor")),
) -> dict[str, Any]:
    effective_approver = user.user_id if (user.authenticated and user.role == "supervisor") else body.approver_id
    if user.authenticated and user.role == "supervisor" and body.approver_id.strip() != user.user_id:
        raise HTTPException(
            status_code=403,
            detail=f"Authenticated supervisor '{user.user_id}' cannot act as '{body.approver_id}'.",
        )
    req = db.query(ApprovalRequest).filter(ApprovalRequest.approval_id == approval_id).first()
    if not req:
        raise HTTPException(status_code=404, detail=f"Approval request {approval_id} not found")
    if req.status in ("APPROVED", "REJECTED"):
        raise HTTPException(status_code=409, detail=f"Approval {approval_id} already finalized ({req.status})")

    if body.decision == "reject":
        req.status = "REJECTED"
        req.approver_1 = req.approver_1 or effective_approver
        req.decision_note = body.note or "Rejected by human supervisor."
        req.resolved_at = datetime.now(timezone.utc)
        append_audit_entry(
            db,
            case_id=req.case_id,
            entry_type="APPROVAL",
            payload={"approval_id": approval_id, "decision": "reject", "approver": effective_approver, "note": req.decision_note},
        )
        db.commit()
        case_summary = get_orchestrator().resume_with_approval(
            req.case_id,
            decision="reject",
            approval_token=None,
            approver_1=req.approver_1,
            approver_2=req.approver_2,
            note=req.decision_note,
        )
        return {"approval_status": "REJECTED", "case": case_summary}

    # Edit / Approve path
    if body.edited_payload:
        merged = dict(req.proposed_payload or {})
        merged.update(body.edited_payload)
        req.proposed_payload = merged
        if "amount" in body.edited_payload:
            req.amount = float(body.edited_payload["amount"])

    # Dual-approver check (> ₹10,000)
    if req.requires_second_approver:
        if not req.approver_1:
            req.approver_1 = effective_approver
            req.status = "FIRST_APPROVED"
            req.decision_note = body.note or "First approval recorded."
            append_audit_entry(
                db,
                case_id=req.case_id,
                entry_type="APPROVAL",
                payload={"approval_id": approval_id, "step": 1, "approver_1": req.approver_1},
            )
            db.commit()
            broadcaster.emit_sync("approval_updated", {"approval_id": approval_id, "status": "FIRST_APPROVED"})
            return {
                "approval_status": "FIRST_APPROVED",
                "message": "First approval recorded; awaiting second distinct approver (> ₹10,000).",
            }
        if effective_approver.strip() == req.approver_1.strip():
            raise HTTPException(
                status_code=400,
                detail="Second approver must be a different person from the first approver.",
            )
        req.approver_2 = effective_approver
    else:
        req.approver_1 = effective_approver

    req.status = "APPROVED"
    req.decision_note = body.note or "Approved by supervisor."
    req.resolved_at = datetime.now(timezone.utc)

    raw_token = mint_approval_token(
        db,
        approval_id=req.approval_id,
        case_id=req.case_id,
        action=req.action,
        amount=float(req.amount),
        approver=req.approver_2 or req.approver_1 or body.approver_id,
    )
    append_audit_entry(
        db,
        case_id=req.case_id,
        entry_type="APPROVAL",
        payload={
            "approval_id": approval_id,
            "decision": "approve",
            "approver_1": req.approver_1,
            "approver_2": req.approver_2,
            "amount": req.amount,
        },
    )
    db.commit()

    case_summary = get_orchestrator().resume_with_approval(
        req.case_id,
        decision="approve",
        approval_token=raw_token,
        approver_1=req.approver_1,
        approver_2=req.approver_2,
        note=req.decision_note,
    )
    return {"approval_status": "APPROVED", "case": case_summary}


@router.get("/handoffs")
def list_handoffs(
    db: Session = Depends(get_db),
    _user: AuthUser = Depends(require_role("supervisor")),
) -> list[dict[str, Any]]:
    rows = db.query(DepartmentHandoff).order_by(DepartmentHandoff.created_at.desc()).all()
    return [
        {
            "handoff_id": r.handoff_id,
            "ticket_id": r.ticket_id,
            "department": r.department,
            "sla_hours": r.sla_hours,
            "status": r.status,
            "summary": r.summary,
            "evidence_pack": r.evidence_pack,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/refunds")
def list_refund_drafts(
    db: Session = Depends(get_db),
    _user: AuthUser = Depends(require_role("supervisor")),
) -> list[dict[str, Any]]:
    rows = db.query(RefundDraft).order_by(RefundDraft.created_at.desc()).all()
    return [
        {
            "refund_id": r.refund_id,
            "ticket_id": r.ticket_id,
            "order_id": r.order_id,
            "amount": r.amount,
            "currency": r.currency,
            "status": r.status,
            "requires_second_approver": r.requires_second_approver,
            "approver_1": r.approver_1,
            "approver_2": r.approver_2,
            "released_at": r.released_at.isoformat() if r.released_at else None,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/refunds/{refund_id}/release")
def human_release_refund(
    refund_id: str,
    body: ReleaseRefundBody,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_role("supervisor")),
) -> dict[str, Any]:
    """Human-only fund release endpoint. Agents have no tool for this."""
    if user.authenticated and user.role == "supervisor" and body.approver_id.strip() != user.user_id:
        raise HTTPException(
            status_code=403,
            detail=f"Authenticated supervisor '{user.user_id}' cannot release on behalf of '{body.approver_id}'.",
        )
    rec = db.query(RefundDraft).filter(RefundDraft.refund_id == refund_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail=f"Refund draft {refund_id} not found")
    if rec.status == "RELEASED":
        raise HTTPException(status_code=409, detail=f"Refund {refund_id} already released.")
    if rec.requires_second_approver and not (body.second_approver_id or rec.approver_2):
        raise HTTPException(status_code=400, detail="Refund > ₹10,000 requires second distinct approver ID.")
    if rec.requires_second_approver and (body.second_approver_id or rec.approver_2) == body.approver_id:
        raise HTTPException(status_code=400, detail="Second approver must differ from first approver.")

    tok = mint_approval_token(
        db,
        approval_id=f"REL-{refund_id}",
        case_id=rec.ticket_id,
        action="human_release_refund",
        amount=float(rec.amount),
        approver=body.approver_id,
    )
    ok, msg, meta = verify_and_consume_approval_token(
        db,
        raw_token=tok,
        case_id=rec.ticket_id,
        action="human_release_refund",
        amount=float(rec.amount),
    )
    if not ok:
        raise HTTPException(status_code=403, detail=msg)

    rec.status = "RELEASED"
    rec.released_at = datetime.now(timezone.utc)
    rec.approver_1 = rec.approver_1 or body.approver_id
    rec.approver_2 = body.second_approver_id or rec.approver_2
    append_audit_entry(
        db,
        case_id=rec.ticket_id,
        entry_type="APPROVAL",
        payload={
            "event": "human_refund_released",
            "refund_id": refund_id,
            "amount": rec.amount,
            "token_meta": meta,
        },
    )
    db.commit()
    return {"refund_id": refund_id, "status": "RELEASED", "released_at": rec.released_at.isoformat()}


@router.get("/fraud-queue")
def list_fraud_and_escalations(
    db: Session = Depends(get_db),
    _user: AuthUser = Depends(require_role("supervisor")),
) -> list[dict[str, Any]]:
    cases = (
        db.query(CaseStateRecord)
        .filter((CaseStateRecord.fraud_flagged.is_(True)) | (CaseStateRecord.status == "ESCALATED"))
        .all()
    )
    tickets = {t.ticket_id: t for t in db.query(Ticket).all()}
    out = []
    for cs in cases:
        t = tickets.get(cs.case_id)
        out.append({
            "case_id": cs.case_id,
            "status": cs.status,
            "fraud_flagged": cs.fraud_flagged,
            "priority": t.priority if t else "P1",
            "assigned_team": t.assigned_team if t else "Tier-2 Support",
            "subject": t.subject if t else "",
            "updated_at": cs.updated_at.isoformat(),
        })
    return out
