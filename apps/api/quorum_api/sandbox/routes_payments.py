from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from quorum_contracts import (
    PaginatedResponse,
    PaymentRefundDraftCreateRequest,
    PaymentRefundDraftOut,
    PaymentRefundDraftTransitionRequest,
    RefundEligibilityOut,
)
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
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
    SandboxBillingInvoice,
    SandboxOMSOrder,
    SandboxPaymentRefundDraft,
)
from quorum_api.security.audit import record_security_event
from quorum_api.security.rbac import Principal, require_permission

router = APIRouter(
    prefix="/api/v1/sandbox/payments",
    tags=["sandbox-payments"],
    dependencies=[Depends(ensure_sandbox_enabled)],
)

# Draft-only state transitions inside Quorum. Automatic fund release does NOT exist.
VALID_REFUND_DRAFT_TRANSITIONS: dict[str, set[str]] = {
    "DRAFT": {"APPROVED_FOR_EXTERNAL_RELEASE", "CANCELLED"},
    "APPROVED_FOR_EXTERNAL_RELEASE": {"CANCELLED"},
    "CANCELLED": set(),
    "EXTERNALLY_SETTLED": set(),
}


def _to_out(rec: SandboxPaymentRefundDraft) -> PaymentRefundDraftOut:
    return PaymentRefundDraftOut(
        refund_id=rec.refund_id,
        tenant_id=rec.tenant_id,
        invoice_id=rec.invoice_id,
        order_id=rec.order_id,
        ticket_id=rec.ticket_id,
        customer_id=rec.customer_id,
        amount_minor=rec.amount_minor,
        currency=rec.currency,
        eligibility_ref=rec.eligibility_ref,
        reason=rec.reason,
        status=rec.status,  # type: ignore[arg-type]
        requires_second_approver=rec.requires_second_approver,
        approver_1=rec.approver_1,
        approver_2=rec.approver_2,
        version=rec.version,
        created_at=rec.created_at,
        updated_at=rec.updated_at,
    )


@router.get("/eligibility/{order_id}", response_model=RefundEligibilityOut)
def get_refund_eligibility(
    order_id: str,
    principal: Principal = Depends(require_permission("payments:read_eligibility")),
    db: Session = Depends(get_db),
) -> RefundEligibilityOut:
    tenant_id = principal.tenant_id
    order = (
        db.query(SandboxOMSOrder)
        .filter(SandboxOMSOrder.tenant_id == tenant_id, SandboxOMSOrder.order_id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail=f"Order '{order_id}' not found")
    invoice = (
        db.query(SandboxBillingInvoice)
        .filter(SandboxBillingInvoice.tenant_id == tenant_id, SandboxBillingInvoice.order_id == order_id)
        .first()
    )
    if not invoice:
        raise HTTPException(status_code=404, detail=f"Invoice for order '{order_id}' not found")

    eligible = invoice.payment_status == "PAID" and order.order_status in (
        "DELIVERED",
        "RETURNED",
        "CANCELLED",
        "PARTIALLY_DELIVERED",
    )
    reason = (
        "Paid invoice eligible for human-approved refund draft staging."
        if eligible
        else f"Ineligible under billing status '{invoice.payment_status}' and order status '{order.order_status}'."
    )
    return RefundEligibilityOut(
        order_id=order.order_id,
        invoice_id=invoice.invoice_id,
        eligible=eligible,
        max_refundable_minor=invoice.amount_minor if eligible else 0,
        currency=invoice.currency,
        reason=reason,
    )


@router.get("/refund-drafts", response_model=PaginatedResponse[PaymentRefundDraftOut])
def list_refund_drafts(
    order_id: str | None = Query(default=None),
    draft_status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_permission("payments:read_eligibility")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[PaymentRefundDraftOut]:
    tenant_id = principal.tenant_id
    q = db.query(SandboxPaymentRefundDraft).filter(SandboxPaymentRefundDraft.tenant_id == tenant_id)
    if order_id:
        q = q.filter(SandboxPaymentRefundDraft.order_id == order_id)
    if draft_status:
        q = q.filter(SandboxPaymentRefundDraft.status == draft_status.upper().strip())
    total = q.count()
    rows = q.order_by(SandboxPaymentRefundDraft.created_at.desc()).offset(offset).limit(limit).all()
    return PaginatedResponse[PaymentRefundDraftOut](
        items=[_to_out(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/refund-drafts",
    response_model=PaymentRefundDraftOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_enterprise_write_guard)],
)
def stage_refund_draft(
    body: PaymentRefundDraftCreateRequest,
    request: Request,
    principal: Principal = Depends(require_permission("payments:stage_draft")),
    idempotency_key: str = Depends(require_idempotency_key),
    db: Session = Depends(get_db),
) -> PaymentRefundDraftOut | JSONResponse:
    """Stage a refund draft only. Actual fund release belongs strictly to an external human workflow."""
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

    invoice = (
        db.query(SandboxBillingInvoice)
        .filter(
            SandboxBillingInvoice.tenant_id == tenant_id,
            SandboxBillingInvoice.invoice_id == body.invoice_id,
            SandboxBillingInvoice.order_id == body.order_id,
        )
        .first()
    )
    if not invoice:
        raise HTTPException(
            status_code=404,
            detail=f"Invoice '{body.invoice_id}' for order '{body.order_id}' not found.",
        )
    if invoice.payment_status != "PAID":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Refund draft rejected: invoice payment_status is '{invoice.payment_status}', expected 'PAID'.",
        )
    if invoice.currency != body.currency:
        raise HTTPException(
            status_code=422,
            detail=f"Currency mismatch: invoice is '{invoice.currency}', request is '{body.currency}'.",
        )
    if body.amount_minor > invoice.amount_minor:
        raise HTTPException(
            status_code=422,
            detail=f"Refund amount {body.amount_minor} exceeds paid invoice amount {invoice.amount_minor}.",
        )

    refund_id = f"RFD-{uuid.uuid4().hex[:8].upper()}"
    eligibility_ref = f"ELIG-{invoice.invoice_id}-{invoice.transaction_ref}"
    rec = SandboxPaymentRefundDraft(
        refund_id=refund_id,
        tenant_id=tenant_id,
        invoice_id=body.invoice_id,
        order_id=body.order_id,
        ticket_id=body.ticket_id,
        customer_id=body.customer_id,
        amount_minor=body.amount_minor,
        currency=body.currency,
        eligibility_ref=eligibility_ref,
        reason=body.reason,
        status="DRAFT",
        requires_second_approver=body.requires_second_approver,
        idempotency_key=idempotency_key,
    )
    db.add(rec)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        replay = lookup_idempotent_response(
            db,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            method=request.method,
            path=request.url.path,
            request_hash=req_hash,
        )
        if replay is not None:
            return replay
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Refund draft already exists for order '{body.order_id}'.",
        ) from exc

    out = _to_out(rec)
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
    record_security_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="PRIVILEGED_ACTION",
        resource_type="payment_refund_draft",
        resource_id=rec.refund_id,
        outcome="ALLOWED",
        metadata={"order_id": body.order_id, "amount_minor": body.amount_minor},
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        replay = lookup_idempotent_response(
            db,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            method=request.method,
            path=request.url.path,
            request_hash=req_hash,
        )
        if replay is not None:
            return replay
        raise HTTPException(status_code=409, detail="Concurrent refund draft conflict.") from exc
    return out


@router.patch(
    "/refund-drafts/{refund_id}/status",
    response_model=PaymentRefundDraftOut,
    dependencies=[Depends(enforce_enterprise_write_guard)],
)
def transition_refund_draft_status(
    refund_id: str,
    body: PaymentRefundDraftTransitionRequest,
    request: Request,
    principal: Principal = Depends(require_permission("payments:approve_draft")),
    idempotency_key: str = Depends(require_idempotency_key),
    db: Session = Depends(get_db),
) -> PaymentRefundDraftOut | JSONResponse:
    """Updates refund draft governance state without releasing money."""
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

    rec = (
        db.query(SandboxPaymentRefundDraft)
        .filter(
            SandboxPaymentRefundDraft.tenant_id == tenant_id,
            SandboxPaymentRefundDraft.refund_id == refund_id,
        )
        .first()
    )
    if not rec:
        raise HTTPException(status_code=404, detail=f"Refund draft '{refund_id}' not found")

    allowed = VALID_REFUND_DRAFT_TRANSITIONS.get(rec.status, set())
    if body.status not in allowed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invalid refund draft transition '{rec.status}' -> '{body.status}'.",
        )

    if body.status == "APPROVED_FOR_EXTERNAL_RELEASE" and rec.requires_second_approver:
        if not body.second_approver_id or body.second_approver_id.strip() == body.approver_id.strip():
            raise HTTPException(
                status_code=422,
                detail="Second distinct approver is required for this refund draft.",
            )

    res = db.execute(
        update(SandboxPaymentRefundDraft)
        .where(
            SandboxPaymentRefundDraft.tenant_id == tenant_id,
            SandboxPaymentRefundDraft.refund_id == refund_id,
            SandboxPaymentRefundDraft.version == body.expected_version,
        )
        .values(
            status=body.status,
            approver_1=body.approver_id,
            approver_2=body.second_approver_id,
            version=body.expected_version + 1,
            updated_at=utcnow(),
        )
    )
    if res.rowcount == 0:  # type: ignore[attr-defined]
        db.rollback()
        raise HTTPException(status_code=409, detail="Optimistic concurrency conflict on refund draft.")

    db.expire_all()
    updated = (
        db.query(SandboxPaymentRefundDraft)
        .filter(
            SandboxPaymentRefundDraft.tenant_id == tenant_id,
            SandboxPaymentRefundDraft.refund_id == refund_id,
        )
        .one()
    )
    out = _to_out(updated)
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
        resource_type="payment_refund_draft",
        resource_id=refund_id,
        outcome="ALLOWED",
        metadata={"status": body.status},
    )
    db.commit()
    return out
