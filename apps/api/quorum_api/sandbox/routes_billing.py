from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from quorum_contracts import BillingInvoiceOut, BillingStatusUpdateRequest, PaginatedResponse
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
from quorum_api.sandbox_db import SandboxBillingInvoice
from quorum_api.security.audit import record_security_event
from quorum_api.security.rbac import Principal, require_any_permission, require_permission

router = APIRouter(
    prefix="/api/v1/sandbox/billing",
    tags=["sandbox-billing"],
    dependencies=[Depends(ensure_sandbox_enabled)],
)

VALID_INVOICE_TRANSITIONS: dict[str, set[str]] = {
    "PENDING": {"PAID", "VOID"},
    "PAID": {"PARTIALLY_REFUNDED", "REFUNDED"},
    "PARTIALLY_REFUNDED": {"REFUNDED"},
    "REFUNDED": set(),
    "VOID": set(),
}


def _to_out(row: SandboxBillingInvoice) -> BillingInvoiceOut:
    return BillingInvoiceOut(
        invoice_id=row.invoice_id,
        tenant_id=row.tenant_id,
        order_id=row.order_id,
        customer_id=row.customer_id,
        amount_minor=row.amount_minor,
        currency=row.currency,
        payment_status=row.payment_status,  # type: ignore[arg-type]
        transaction_ref=row.transaction_ref,
        issued_at=row.issued_at,
        version=row.version,
    )


@router.get("/invoices", response_model=PaginatedResponse[BillingInvoiceOut])
def list_invoices(
    order_id: str | None = Query(default=None),
    customer_id: str | None = Query(default=None),
    payment_status: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_any_permission("billing:read", "billing:read_own")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[BillingInvoiceOut]:
    tenant_id = principal.tenant_id
    q = db.query(SandboxBillingInvoice).filter(SandboxBillingInvoice.tenant_id == tenant_id)
    if principal.role == "customer":
        q = q.filter(SandboxBillingInvoice.customer_id == (principal.customer_id or "__none__"))
    elif customer_id:
        q = q.filter(SandboxBillingInvoice.customer_id == customer_id)
    if order_id:
        q = q.filter(SandboxBillingInvoice.order_id == order_id)
    if payment_status:
        q = q.filter(SandboxBillingInvoice.payment_status == payment_status.upper().strip())
    total = q.count()
    rows = q.order_by(SandboxBillingInvoice.invoice_id.asc()).offset(offset).limit(limit).all()
    return PaginatedResponse[BillingInvoiceOut](
        items=[_to_out(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/invoices/{invoice_id}", response_model=BillingInvoiceOut)
def get_invoice(
    invoice_id: str,
    principal: Principal = Depends(require_any_permission("billing:read", "billing:read_own")),
    db: Session = Depends(get_db),
) -> BillingInvoiceOut:
    row = (
        db.query(SandboxBillingInvoice)
        .filter(
            SandboxBillingInvoice.tenant_id == principal.tenant_id,
            SandboxBillingInvoice.invoice_id == invoice_id,
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail=f"Invoice '{invoice_id}' not found")
    if principal.role == "customer" and row.customer_id != principal.customer_id:
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="ACCESS_DENIED",
            resource_type="billing_invoice",
            resource_id=invoice_id,
            outcome="DENIED",
            metadata={"reason": "Customer cannot access another customer's invoice"},
        )
        db.commit()
        raise HTTPException(status_code=403, detail="Cannot access another customer's invoice")
    return _to_out(row)


@router.patch(
    "/invoices/{invoice_id}/status",
    response_model=BillingInvoiceOut,
    dependencies=[Depends(enforce_enterprise_write_guard)],
)
def update_invoice_status(
    invoice_id: str,
    body: BillingStatusUpdateRequest,
    request: Request,
    principal: Principal = Depends(require_permission("billing:write_status")),
    idempotency_key: str = Depends(require_idempotency_key),
    db: Session = Depends(get_db),
) -> BillingInvoiceOut | JSONResponse:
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

    row = (
        db.query(SandboxBillingInvoice)
        .filter(
            SandboxBillingInvoice.tenant_id == tenant_id,
            SandboxBillingInvoice.invoice_id == invoice_id,
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail=f"Invoice '{invoice_id}' not found")

    allowed = VALID_INVOICE_TRANSITIONS.get(row.payment_status, set())
    if body.payment_status not in allowed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invalid invoice transition '{row.payment_status}' -> '{body.payment_status}'.",
        )

    res = db.execute(
        update(SandboxBillingInvoice)
        .where(
            SandboxBillingInvoice.tenant_id == tenant_id,
            SandboxBillingInvoice.invoice_id == invoice_id,
            SandboxBillingInvoice.version == body.expected_version,
        )
        .values(
            payment_status=body.payment_status,
            version=body.expected_version + 1,
            updated_at=utcnow(),
        )
    )
    if res.rowcount == 0:  # type: ignore[attr-defined]
        db.rollback()
        raise HTTPException(status_code=409, detail="Optimistic concurrency conflict on invoice record.")

    db.expire_all()
    updated = (
        db.query(SandboxBillingInvoice)
        .filter(
            SandboxBillingInvoice.tenant_id == tenant_id,
            SandboxBillingInvoice.invoice_id == invoice_id,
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
        resource_type="billing_invoice",
        resource_id=invoice_id,
        outcome="ALLOWED",
        metadata={"payment_status": body.payment_status},
    )
    db.commit()
    return out
