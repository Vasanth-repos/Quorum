from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from quorum_contracts import (
    CanonicalInboundMessage,
    ChannelChatPayload,
    ChannelEmailPayload,
    ChannelTicketAPIPayload,
    ChannelWebFormPayload,
    CustomerFollowUpMessageRequest,
    DuplicateCandidateOut,
    DuplicateReviewDecisionRequest,
    IntakeChannel,
    OmnichannelIngestResponse,
    OmnichannelTicketOut,
    PaginatedResponse,
    TicketLifecycleTransitionRequest,
)
from quorum_integrations import (
    ChatChannelAdapter,
    EmailChannelAdapter,
    TicketAPIChannelAdapter,
    WebFormChannelAdapter,
)
from sqlalchemy.orm import Session

from quorum_api.db import get_db
from quorum_api.intake import (
    decide_duplicate_candidate,
    get_omnichannel_ticket,
    handle_customer_followup,
    ingest_canonical_message,
    list_omnichannel_tickets,
    transition_ticket_lifecycle,
)
from quorum_api.intake_db import DuplicateCandidateRecord
from quorum_api.security.rbac import Principal, require_any_permission, require_permission

router = APIRouter(prefix="/api/v1/intake", tags=["omnichannel-intake"])

_web_adapter = WebFormChannelAdapter()
_chat_adapter = ChatChannelAdapter()
_email_adapter = EmailChannelAdapter()
_api_adapter = TicketAPIChannelAdapter()


@router.post("/messages", response_model=OmnichannelIngestResponse, status_code=status.HTTP_201_CREATED)
def ingest_canonical_endpoint(
    body: CanonicalInboundMessage,
    principal: Principal = Depends(require_any_permission("ticketing:write", "ticketing:write_own")),
    db: Session = Depends(get_db),
) -> OmnichannelIngestResponse:
    return ingest_canonical_message(db, message=body, principal=principal)


@router.post("/web-form", response_model=OmnichannelIngestResponse, status_code=status.HTTP_201_CREATED)
def ingest_web_form(
    body: ChannelWebFormPayload,
    principal: Principal = Depends(require_any_permission("ticketing:write", "ticketing:write_own")),
    db: Session = Depends(get_db),
) -> OmnichannelIngestResponse:
    canonical = _web_adapter.normalize(tenant_id=principal.tenant_id, payload=body)
    return ingest_canonical_message(db, message=canonical, principal=principal)


@router.post("/chat", response_model=OmnichannelIngestResponse, status_code=status.HTTP_201_CREATED)
def ingest_chat(
    body: ChannelChatPayload,
    principal: Principal = Depends(require_any_permission("ticketing:write", "ticketing:write_own")),
    db: Session = Depends(get_db),
) -> OmnichannelIngestResponse:
    canonical = _chat_adapter.normalize(tenant_id=principal.tenant_id, payload=body)
    return ingest_canonical_message(db, message=canonical, principal=principal)


@router.post("/email", response_model=OmnichannelIngestResponse, status_code=status.HTTP_201_CREATED)
def ingest_email(
    body: ChannelEmailPayload,
    principal: Principal = Depends(require_any_permission("ticketing:write", "ticketing:write_own")),
    db: Session = Depends(get_db),
) -> OmnichannelIngestResponse:
    canonical = _email_adapter.normalize(tenant_id=principal.tenant_id, payload=body)
    return ingest_canonical_message(db, message=canonical, principal=principal)


@router.post("/ticket-api", response_model=OmnichannelIngestResponse, status_code=status.HTTP_201_CREATED)
def ingest_ticket_api(
    body: ChannelTicketAPIPayload,
    principal: Principal = Depends(require_any_permission("ticketing:write", "ticketing:write_own")),
    db: Session = Depends(get_db),
) -> OmnichannelIngestResponse:
    canonical = _api_adapter.normalize(tenant_id=principal.tenant_id, payload=body)
    return ingest_canonical_message(db, message=canonical, principal=principal)


@router.get("/tickets", response_model=PaginatedResponse[OmnichannelTicketOut])
def list_tickets_endpoint(
    ticket_status: str | None = Query(default=None, alias="status"),
    channel: IntakeChannel | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_any_permission("ticketing:read", "ticketing:read_own")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[OmnichannelTicketOut]:
    items, total = list_omnichannel_tickets(
        db,
        principal=principal,
        ticket_status=ticket_status,
        channel=channel,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[OmnichannelTicketOut](items=items, total=total, limit=limit, offset=offset)


@router.get("/tickets/{ticket_id}", response_model=OmnichannelTicketOut)
def get_ticket_endpoint(
    ticket_id: str,
    principal: Principal = Depends(require_any_permission("ticketing:read", "ticketing:read_own")),
    db: Session = Depends(get_db),
) -> OmnichannelTicketOut:
    return get_omnichannel_ticket(db, ticket_id=ticket_id, principal=principal)


@router.post("/tickets/{ticket_id}/reply", response_model=OmnichannelTicketOut)
def reply_ticket_endpoint(
    ticket_id: str,
    body: CustomerFollowUpMessageRequest,
    principal: Principal = Depends(require_any_permission("ticketing:write", "ticketing:write_own")),
    db: Session = Depends(get_db),
) -> OmnichannelTicketOut:
    return handle_customer_followup(db, ticket_id=ticket_id, body=body, principal=principal)


@router.post("/tickets/{ticket_id}/transition", response_model=OmnichannelTicketOut)
def transition_ticket_endpoint(
    ticket_id: str,
    body: TicketLifecycleTransitionRequest,
    principal: Principal = Depends(require_permission("ticketing:write")),
    db: Session = Depends(get_db),
) -> OmnichannelTicketOut:
    return transition_ticket_lifecycle(db, ticket_id=ticket_id, body=body, principal=principal)


@router.get("/duplicate-candidates", response_model=PaginatedResponse[DuplicateCandidateOut])
def list_duplicate_candidates(
    review_status: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_permission("ticketing:read")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[DuplicateCandidateOut]:
    q = db.query(DuplicateCandidateRecord).filter(DuplicateCandidateRecord.tenant_id == principal.tenant_id)
    if review_status:
        q = q.filter(DuplicateCandidateRecord.review_status == review_status.upper().strip())
    total = q.count()
    rows = q.order_by(DuplicateCandidateRecord.created_at.desc()).offset(offset).limit(limit).all()
    items = [
        DuplicateCandidateOut(
            candidate_id=r.candidate_id,
            tenant_id=r.tenant_id,
            source_ticket_id=r.source_ticket_id,
            target_master_ticket_id=r.target_master_ticket_id,
            same_verified_customer=r.same_verified_customer,
            matched_order_id=r.matched_order_id,
            similarity_score=r.similarity_score,
            deterministic_match=r.deterministic_match,
            action=r.action,  # type: ignore[arg-type]
            review_status=r.review_status,  # type: ignore[arg-type]
            reason=r.reason,
            reviewed_by=r.reviewed_by,
            reviewed_at=r.reviewed_at,
            created_at=r.created_at,
        )
        for r in rows
    ]
    return PaginatedResponse[DuplicateCandidateOut](items=items, total=total, limit=limit, offset=offset)


@router.post("/duplicate-candidates/{candidate_id}/decide", response_model=DuplicateCandidateOut)
def decide_duplicate_candidate_endpoint(
    candidate_id: str,
    body: DuplicateReviewDecisionRequest,
    principal: Principal = Depends(require_permission("ticketing:write")),
    db: Session = Depends(get_db),
) -> DuplicateCandidateOut:
    return decide_duplicate_candidate(db, candidate_id=candidate_id, body=body, principal=principal)
