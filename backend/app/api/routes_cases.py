from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.agents.orchestrator import get_orchestrator
from app.api.websocket import broadcaster
from app.db.models import CaseStateRecord, Ticket
from app.db.session import get_db
from app.guardrails.schemas import CustomerFollowUpRequest, InboundMessageRequest, OTPVerifyRequest

router = APIRouter(prefix="/api/cases", tags=["cases"])


@router.post("")
def submit_case(req: InboundMessageRequest) -> dict[str, Any]:
    orch = get_orchestrator()
    return orch.submit_inbound_message(req)


@router.get("")
def list_cases(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    tickets = (
        db.query(Ticket)
        .filter(Ticket.master_ticket_id.is_(None))
        .order_by(Ticket.created_at.desc())
        .all()
    )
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
def get_case(case_id: str) -> dict[str, Any]:
    try:
        return get_orchestrator().get_case_summary(case_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{case_id}/reply")
def reply_to_case(case_id: str, req: CustomerFollowUpRequest) -> dict[str, Any]:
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
def verify_case_otp(case_id: str, req: OTPVerifyRequest) -> dict[str, Any]:
    try:
        return get_orchestrator().submit_otp(case_id, otp_code=req.otp_code)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{case_id}/recover")
def recover_case(case_id: str) -> dict[str, Any]:
    return get_orchestrator().recover_pending_jobs(case_id)


@router.get("/events/recent")
def recent_events() -> list[dict[str, Any]]:
    return broadcaster.recent(80)
