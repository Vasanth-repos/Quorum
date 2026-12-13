from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.agents.orchestrator import get_orchestrator
from app.api.websocket import broadcaster
from app.db.models import CaseStateRecord, Ticket
from app.db.session import get_db
from app.guardrails.schemas import CustomerFollowUpRequest, InboundMessageRequest, OTPVerifyRequest
from app.services.auth import AuthUser, require_role

router = APIRouter(prefix="/api/cases", tags=["cases"])


def _assert_case_access(user: AuthUser, ticket: Ticket | None) -> None:
    if user.authenticated and user.role == "customer" and ticket is not None:
        if user.email and ticket.sender_email and ticket.sender_email.lower() != user.email.lower():
            raise HTTPException(status_code=403, detail="Customers may only access their own cases")


@router.post("")
def submit_case(
    req: InboundMessageRequest,
    _user: AuthUser = Depends(require_role("customer")),
) -> dict[str, Any]:
    orch = get_orchestrator()
    return orch.submit_inbound_message(req)


@router.get("")
def list_cases(
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_role("customer")),
) -> list[dict[str, Any]]:
    q = db.query(Ticket).filter(Ticket.master_ticket_id.is_(None))
    if user.authenticated and user.role == "customer" and user.email:
        q = q.filter(Ticket.sender_email == user.email.lower())
    tickets = q.order_by(Ticket.created_at.desc()).all()
    states = {cs.case_id: cs for cs in db.query(CaseStateRecord).all()}
    result = []
    for t in tickets:
        cs = states.get(t.ticket_id)
        snap = (cs.state_snapshot if cs else {}) or {}
        result.append({
            "case_id": t.ticket_id,
            "ticket_id": t.ticket_id,
            "status": t.status,
            "channel": t.channel,
            "linked_channels": t.linked_channels,
            "related_ticket_ids": t.related_ticket_ids,
            "order_id": t.order_id,
            "subject": t.subject,
            "intent_category": t.intent_category,
            "priority": t.priority,
            "assigned_team": t.assigned_team,
            "identity_verified": cs.identity_verified if cs else False,
            "fraud_flagged": cs.fraud_flagged if cs else False,
            "pending_question": cs.pending_question if cs else None,
            "receipt_id": snap.get("receipt_id"),
            "facts_degraded": (snap.get("verified_facts") or {}).get("facts_degraded", False),
            "created_at": t.created_at.isoformat(),
            "updated_at": t.updated_at.isoformat(),
        })
    return result


@router.get("/{case_id}")
def get_case(
    case_id: str,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_role("customer")),
) -> dict[str, Any]:
    _assert_case_access(user, db.query(Ticket).filter(Ticket.ticket_id == case_id).first())
    try:
        return get_orchestrator().get_case_summary(case_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{case_id}/reply")
def reply_to_case(
    case_id: str,
    req: CustomerFollowUpRequest,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_role("customer")),
) -> dict[str, Any]:
    _assert_case_access(user, db.query(Ticket).filter(Ticket.ticket_id == case_id).first())
    try:
        return get_orchestrator().resume_with_customer_info(
            case_id,
            order_id=req.order_id,
            message=req.message,
            channel=req.channel,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{case_id}/verify-otp")
def verify_case_otp(
    case_id: str,
    req: OTPVerifyRequest,
    db: Session = Depends(get_db),
    user: AuthUser = Depends(require_role("customer")),
) -> dict[str, Any]:
    _assert_case_access(user, db.query(Ticket).filter(Ticket.ticket_id == case_id).first())
    try:
        return get_orchestrator().submit_otp(case_id, otp_code=req.otp_code)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{case_id}/recover")
def recover_case(
    case_id: str,
    _user: AuthUser = Depends(require_role("supervisor")),
) -> dict[str, Any]:
    return get_orchestrator().recover_pending_jobs(case_id)


@router.get("/events/recent")
def recent_events(_user: AuthUser = Depends(require_role("customer"))) -> list[dict[str, Any]]:
    return broadcaster.recent(80)
