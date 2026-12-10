from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import CaseStateRecord, Ticket
from app.services.llm import llm_gateway


def run_communicator_agent(
    db: Session,
    *,
    case_id: str,
    ticket_id: str,
    channel: str,
    status: str,
    verified_facts: dict[str, Any],
    policy_decision: dict[str, Any] | None,
    action_result: dict[str, Any] | None,
    state_diff: dict[str, Any] | None,
    pending_question: str | None,
    otp_challenge_sent: str | None,
    identity_verified: bool,
) -> dict[str, Any]:
    """Agent 7: Channel-appropriate response strictly from verified facts; PII stripped unless verified."""
    customer_name = verified_facts.get("customer_name") or ""
    reply = llm_gateway.draft_customer_reply(
        channel=channel,
        customer_name=customer_name,
        ticket_id=ticket_id,
        status=status,
        verified_facts=verified_facts,
        policy_decision=policy_decision,
        action_result=action_result,
        state_diff=state_diff,
        pending_question=pending_question,
        otp_challenge_sent=otp_challenge_sent,
        identity_verified=identity_verified,
    )

    t = db.query(Ticket).filter(Ticket.ticket_id == ticket_id).first()
    if t:
        t.status = status
        msgs = list(t.messages or [])
        msgs.append(
            {
                "sender": "quorum-ai",
                "channel": channel,
                "text": reply,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "status_at_reply": status,
            }
        )
        t.messages = msgs
        if status == "ESCALATED" and action_result and action_result.get("department"):
            t.assigned_team = action_result["department"]
        db.flush()

    cs = db.query(CaseStateRecord).filter(CaseStateRecord.case_id == case_id).first()
    if cs:
        cs.status = status
        cs.pending_question = pending_question
        cs.identity_verified = identity_verified
        db.flush()

    return {
        "customer_reply": reply,
        "handoff": {
            "agent": "communicator",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "output": {
                "channel": channel,
                "status": status,
                "reply_preview": reply[:140],
            },
        },
    }
