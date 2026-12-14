from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from quorum_contracts import (
    PaginatedResponse,
    SandboxTicketCreateRequest,
    SandboxTicketOut,
    SandboxTicketTransitionRequest,
    TicketHistoryOut,
    TicketMessageOut,
)
from sqlalchemy import update
from sqlalchemy.orm import Session

from quorum_api.db import get_db, utcnow
from quorum_api.mcp.guard import enforce_enterprise_write_guard
from quorum_api.sandbox_common import (
    canonical_request_hash,
    ensure_sandbox_enabled,
    lookup_idempotent_response,
    require_idempotency_key,
    save_idempotent_response,
)
from quorum_api.sandbox_db import (
    SandboxTicket,
    SandboxTicketMessage,
    SandboxTicketStatusHistory,
)
from quorum_api.security.audit import record_security_event
from quorum_api.security.rbac import Principal, require_any_permission, require_permission

router = APIRouter(
    prefix="/api/v1/sandbox/ticketing",
    tags=["sandbox-ticketing"],
    dependencies=[Depends(ensure_sandbox_enabled)],
)

VALID_TICKET_TRANSITIONS: dict[str, set[str]] = {
    "RECEIVED": {"INVESTIGATING", "ESCALATED"},
    "INVESTIGATING": {
        "AWAITING_CUSTOMER",
        "AWAITING_APPROVAL",
        "PENDING_SYSTEM_RECOVERY",
        "RESOLVED",
        "ESCALATED",
    },
    "AWAITING_CUSTOMER": {"INVESTIGATING", "ESCALATED"},
    "AWAITING_APPROVAL": {"INVESTIGATING", "ESCALATED", "RESOLVED"},
    "PENDING_SYSTEM_RECOVERY": {"INVESTIGATING", "RESOLVED", "ESCALATED"},
    "RESOLVED": {"CLOSED"},
    "ESCALATED": {"INVESTIGATING", "RESOLVED", "CLOSED"},
    "CLOSED": set(),
}


def _to_out(
    ticket: SandboxTicket,
    messages: list[SandboxTicketMessage],
    history: list[SandboxTicketStatusHistory],
) -> SandboxTicketOut:
    return SandboxTicketOut(
        ticket_id=ticket.ticket_id,
        tenant_id=ticket.tenant_id,
        customer_id=ticket.customer_id,
        order_id=ticket.order_id,
        master_ticket_id=ticket.master_ticket_id,
        channel=ticket.channel,  # type: ignore[arg-type]
        subject=ticket.subject,
        status=ticket.status,  # type: ignore[arg-type]
        priority=ticket.priority,  # type: ignore[arg-type]
        assigned_team=ticket.assigned_team,
        assigned_agent=ticket.assigned_agent,
        sla_deadline=ticket.sla_deadline,
        scenario_label=ticket.scenario_label,
        messages=[
            TicketMessageOut(
                message_id=m.message_id,
                sender_type=m.sender_type,
                channel=m.channel,  # type: ignore[arg-type]
                body=m.body,
                created_at=m.created_at,
            )
            for m in messages
        ],
        status_history=[
            TicketHistoryOut(
                history_id=h.history_id,
                from_status=h.from_status,
                to_status=h.to_status,
                actor=h.actor,
                reason=h.reason,
                changed_at=h.changed_at,
            )
            for h in history
        ],
        version=ticket.version,
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
    )


@router.get("/tickets", response_model=PaginatedResponse[SandboxTicketOut])
def list_tickets(
    ticket_status: str | None = Query(default=None, alias="status"),
    channel: str | None = Query(default=None),
    scenario_label: str | None = Query(default=None),
    customer_id: str | None = Query(default=None),
    order_id: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=250),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_any_permission("ticketing:read", "ticketing:read_own")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[SandboxTicketOut]:
    tenant_id = principal.tenant_id
    q = db.query(SandboxTicket).filter(SandboxTicket.tenant_id == tenant_id)
    if principal.role == "customer":
        q = q.filter(SandboxTicket.customer_id == (principal.customer_id or "__none__"))
    elif customer_id:
        q = q.filter(SandboxTicket.customer_id == customer_id)
    if ticket_status:
        q = q.filter(SandboxTicket.status == ticket_status.upper().strip())
    if channel:
        q = q.filter(SandboxTicket.channel == channel.lower().strip())
    if scenario_label:
        q = q.filter(SandboxTicket.scenario_label == scenario_label.strip())
    if order_id:
        q = q.filter(SandboxTicket.order_id == order_id)
    total = q.count()
    tickets = q.order_by(SandboxTicket.ticket_id.asc()).offset(offset).limit(limit).all()
    tids = [t.ticket_id for t in tickets]
    msgs_by_tid: dict[str, list[SandboxTicketMessage]] = {}
    hist_by_tid: dict[str, list[SandboxTicketStatusHistory]] = {}
    if tids:
        for m in (
            db.query(SandboxTicketMessage)
            .filter(SandboxTicketMessage.tenant_id == tenant_id, SandboxTicketMessage.ticket_id.in_(tids))
            .order_by(SandboxTicketMessage.created_at.asc())
            .all()
        ):
            msgs_by_tid.setdefault(m.ticket_id, []).append(m)
        for h in (
            db.query(SandboxTicketStatusHistory)
            .filter(
                SandboxTicketStatusHistory.tenant_id == tenant_id,
                SandboxTicketStatusHistory.ticket_id.in_(tids),
            )
            .order_by(SandboxTicketStatusHistory.changed_at.asc())
            .all()
        ):
            hist_by_tid.setdefault(h.ticket_id, []).append(h)

    return PaginatedResponse[SandboxTicketOut](
        items=[
            _to_out(t, msgs_by_tid.get(t.ticket_id, []), hist_by_tid.get(t.ticket_id, [])) for t in tickets
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/tickets/{ticket_id}", response_model=SandboxTicketOut)
def get_ticket(
    ticket_id: str,
    principal: Principal = Depends(require_any_permission("ticketing:read", "ticketing:read_own")),
    db: Session = Depends(get_db),
) -> SandboxTicketOut:
    tenant_id = principal.tenant_id
    t = (
        db.query(SandboxTicket)
        .filter(SandboxTicket.tenant_id == tenant_id, SandboxTicket.ticket_id == ticket_id)
        .first()
    )
    if not t:
        raise HTTPException(status_code=404, detail=f"Ticket '{ticket_id}' not found")
    if principal.role == "customer" and t.customer_id != principal.customer_id:
        record_security_event(
            db,
            tenant_id=tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="ACCESS_DENIED",
            resource_type="ticket",
            resource_id=ticket_id,
            outcome="DENIED",
            metadata={"reason": "Customer cannot access another customer's ticket"},
        )
        db.commit()
        raise HTTPException(status_code=403, detail="Cannot access another customer's ticket")
    msgs = (
        db.query(SandboxTicketMessage)
        .filter(SandboxTicketMessage.tenant_id == tenant_id, SandboxTicketMessage.ticket_id == ticket_id)
        .order_by(SandboxTicketMessage.created_at.asc())
        .all()
    )
    hist = (
        db.query(SandboxTicketStatusHistory)
        .filter(
            SandboxTicketStatusHistory.tenant_id == tenant_id,
            SandboxTicketStatusHistory.ticket_id == ticket_id,
        )
        .order_by(SandboxTicketStatusHistory.changed_at.asc())
        .all()
    )
    return _to_out(t, msgs, hist)


@router.post(
    "/tickets",
    response_model=SandboxTicketOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_enterprise_write_guard)],
)
def create_ticket(
    body: SandboxTicketCreateRequest,
    request: Request,
    principal: Principal = Depends(require_any_permission("ticketing:write", "ticketing:write_own")),
    idempotency_key: str = Depends(require_idempotency_key),
    db: Session = Depends(get_db),
) -> SandboxTicketOut | JSONResponse:
    tenant_id = principal.tenant_id
    if principal.role == "customer" and body.customer_id and body.customer_id != principal.customer_id:
        raise HTTPException(status_code=403, detail="Customer cannot create a ticket for another customer")
    effective_customer_id = principal.customer_id if principal.role == "customer" else body.customer_id
    req_hash = canonical_request_hash(body.model_dump(mode="json"))
    cached = lookup_idempotent_response(
        db,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        method=request.method,
        path=request.url.path,
        request_hash=req_hash,
    )
    if cached is not None:
        return cached

    now = utcnow()
    sla_hours = 4 if body.priority == "P1" else 12 if body.priority == "P2" else 24
    ticket_id = f"TKT-{uuid.uuid4().hex[:8].upper()}"
    t = SandboxTicket(
        ticket_id=ticket_id,
        tenant_id=tenant_id,
        customer_id=effective_customer_id,
        order_id=body.order_id,
        master_ticket_id=body.master_ticket_id,
        channel=body.channel,
        subject=body.subject,
        status="RECEIVED",
        priority=body.priority,
        assigned_team=body.assigned_team,
        sla_deadline=now + timedelta(hours=sla_hours),
        scenario_label=body.scenario_label,
        version=1,
        created_at=now,
        updated_at=now,
    )
    msg = SandboxTicketMessage(
        message_id=f"MSG-{uuid.uuid4().hex[:10].upper()}",
        tenant_id=tenant_id,
        ticket_id=ticket_id,
        sender_type="customer",
        channel=body.channel,
        body=body.message,
        created_at=now,
    )
    hist = SandboxTicketStatusHistory(
        history_id=f"HIS-{uuid.uuid4().hex[:10].upper()}",
        tenant_id=tenant_id,
        ticket_id=ticket_id,
        from_status=None,
        to_status="RECEIVED",
        actor="intake-api",
        reason="Ticket created",
        changed_at=now,
    )
    db.add(t)
    db.add(msg)
    db.add(hist)
    db.flush()

    out = _to_out(t, [msg], [hist])
    save_idempotent_response(
        db,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        method=request.method,
        path=request.url.path,
        request_hash=req_hash,
        status_code=status.HTTP_201_CREATED,
        response_json=out.model_dump(mode="json"),
    )
    db.commit()
    return out


@router.post(
    "/tickets/{ticket_id}/transition",
    response_model=SandboxTicketOut,
    dependencies=[Depends(enforce_enterprise_write_guard)],
)
def transition_ticket(
    ticket_id: str,
    body: SandboxTicketTransitionRequest,
    request: Request,
    principal: Principal = Depends(require_permission("ticketing:write")),
    idempotency_key: str = Depends(require_idempotency_key),
    db: Session = Depends(get_db),
) -> SandboxTicketOut | JSONResponse:
    tenant_id = principal.tenant_id
    req_hash = canonical_request_hash(body.model_dump(mode="json"))
    cached = lookup_idempotent_response(
        db,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        method=request.method,
        path=request.url.path,
        request_hash=req_hash,
    )
    if cached is not None:
        return cached

    t = (
        db.query(SandboxTicket)
        .filter(SandboxTicket.tenant_id == tenant_id, SandboxTicket.ticket_id == ticket_id)
        .first()
    )
    if not t:
        raise HTTPException(status_code=404, detail=f"Ticket '{ticket_id}' not found")

    allowed = VALID_TICKET_TRANSITIONS.get(t.status, set())
    if body.to_status not in allowed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invalid ticket transition '{t.status}' -> '{body.to_status}'.",
        )

    now = utcnow()
    res = db.execute(
        update(SandboxTicket)
        .where(
            SandboxTicket.tenant_id == tenant_id,
            SandboxTicket.ticket_id == ticket_id,
            SandboxTicket.version == body.expected_version,
        )
        .values(
            status=body.to_status,
            assigned_team=body.assigned_team if body.assigned_team is not None else t.assigned_team,
            assigned_agent=body.assigned_agent if body.assigned_agent is not None else t.assigned_agent,
            version=body.expected_version + 1,
            updated_at=now,
        )
    )
    if res.rowcount == 0:  # type: ignore[attr-defined]
        db.rollback()
        raise HTTPException(status_code=409, detail="Optimistic concurrency conflict on ticket record.")

    db.add(
        SandboxTicketStatusHistory(
            history_id=f"HIS-{uuid.uuid4().hex[:10].upper()}",
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            from_status=t.status,
            to_status=body.to_status,
            actor=body.actor,
            reason=body.reason,
            changed_at=now,
        )
    )
    db.flush()
    db.expire_all()
    updated = (
        db.query(SandboxTicket)
        .filter(SandboxTicket.tenant_id == tenant_id, SandboxTicket.ticket_id == ticket_id)
        .one()
    )
    msgs = (
        db.query(SandboxTicketMessage)
        .filter(SandboxTicketMessage.tenant_id == tenant_id, SandboxTicketMessage.ticket_id == ticket_id)
        .order_by(SandboxTicketMessage.created_at.asc())
        .all()
    )
    hist = (
        db.query(SandboxTicketStatusHistory)
        .filter(
            SandboxTicketStatusHistory.tenant_id == tenant_id,
            SandboxTicketStatusHistory.ticket_id == ticket_id,
        )
        .order_by(SandboxTicketStatusHistory.changed_at.asc())
        .all()
    )
    out = _to_out(updated, msgs, hist)
    save_idempotent_response(
        db,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        method=request.method,
        path=request.url.path,
        request_hash=req_hash,
        status_code=200,
        response_json=out.model_dump(mode="json"),
    )
    record_security_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="PRIVILEGED_ACTION",
        resource_type="ticket",
        resource_id=ticket_id,
        outcome="ALLOWED",
        metadata={"to_status": body.to_status},
    )
    db.commit()
    return out
