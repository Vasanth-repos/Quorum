from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from quorum_contracts import (
    OMSAddressUpdateRequest,
    OMSInventoryOut,
    OMSOrderItemOut,
    OMSOrderOut,
    OMSReplacementCreateRequest,
    OMSReplacementOut,
    PaginatedResponse,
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
    SandboxOMSInventory,
    SandboxOMSOrder,
    SandboxOMSOrderItem,
    SandboxOMSReplacement,
)
from quorum_api.security.audit import record_security_event
from quorum_api.security.rbac import Principal, require_any_permission, require_permission

router = APIRouter(
    prefix="/api/v1/sandbox/oms",
    tags=["sandbox-oms"],
    dependencies=[Depends(ensure_sandbox_enabled)],
)


def _order_to_out(order: SandboxOMSOrder, items: list[SandboxOMSOrderItem]) -> OMSOrderOut:
    return OMSOrderOut(
        order_id=order.order_id,
        tenant_id=order.tenant_id,
        customer_id=order.customer_id,
        order_status=order.order_status,  # type: ignore[arg-type]
        shipping_address=order.shipping_address,
        total_minor=order.total_minor,
        currency=order.currency,
        delivered_at=order.delivered_at,
        items=[
            OMSOrderItemOut(
                item_id=i.item_id,
                sku=i.sku,
                product_name=i.product_name,
                quantity=i.quantity,
                unit_price_minor=i.unit_price_minor,
                currency=i.currency,
            )
            for i in items
        ],
        version=order.version,
        created_at=order.created_at,
        updated_at=order.updated_at,
    )


def _rep_to_out(rep: SandboxOMSReplacement) -> OMSReplacementOut:
    return OMSReplacementOut(
        replacement_id=rep.replacement_id,
        tenant_id=rep.tenant_id,
        order_id=rep.order_id,
        ticket_id=rep.ticket_id,
        customer_id=rep.customer_id,
        sku=rep.sku,
        quantity=rep.quantity,
        reason=rep.reason,
        status=rep.status,  # type: ignore[arg-type]
        tracking_id=rep.tracking_id,
        version=rep.version,
        created_at=rep.created_at,
        updated_at=rep.updated_at,
    )


@router.get("/orders", response_model=PaginatedResponse[OMSOrderOut])
def list_orders(
    customer_id: str | None = Query(default=None),
    order_status: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_any_permission("oms:read", "oms:read_own")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[OMSOrderOut]:
    tenant_id = principal.tenant_id
    q = db.query(SandboxOMSOrder).filter(SandboxOMSOrder.tenant_id == tenant_id)
    if principal.role == "customer":
        q = q.filter(SandboxOMSOrder.customer_id == (principal.customer_id or "__none__"))
    elif customer_id:
        q = q.filter(SandboxOMSOrder.customer_id == customer_id)
    if order_status:
        q = q.filter(SandboxOMSOrder.order_status == order_status.upper().strip())
    total = q.count()
    orders = q.order_by(SandboxOMSOrder.order_id.asc()).offset(offset).limit(limit).all()
    order_ids = [o.order_id for o in orders]
    items_by_order: dict[str, list[SandboxOMSOrderItem]] = {}
    if order_ids:
        for item in (
            db.query(SandboxOMSOrderItem)
            .filter(
                SandboxOMSOrderItem.tenant_id == tenant_id,
                SandboxOMSOrderItem.order_id.in_(order_ids),
            )
            .all()
        ):
            items_by_order.setdefault(item.order_id, []).append(item)
    return PaginatedResponse[OMSOrderOut](
        items=[_order_to_out(o, items_by_order.get(o.order_id, [])) for o in orders],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/orders/{order_id}", response_model=OMSOrderOut)
def get_order(
    order_id: str,
    principal: Principal = Depends(require_any_permission("oms:read", "oms:read_own")),
    db: Session = Depends(get_db),
) -> OMSOrderOut:
    tenant_id = principal.tenant_id
    order = (
        db.query(SandboxOMSOrder)
        .filter(SandboxOMSOrder.tenant_id == tenant_id, SandboxOMSOrder.order_id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail=f"Order '{order_id}' not found")
    if principal.role == "customer" and order.customer_id != principal.customer_id:
        record_security_event(
            db,
            tenant_id=tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="ACCESS_DENIED",
            resource_type="oms_order",
            resource_id=order_id,
            outcome="DENIED",
            metadata={"reason": "Customer cannot access another customer's order"},
        )
        db.commit()
        raise HTTPException(status_code=403, detail="Cannot access another customer's order")
    items = (
        db.query(SandboxOMSOrderItem)
        .filter(SandboxOMSOrderItem.tenant_id == tenant_id, SandboxOMSOrderItem.order_id == order_id)
        .all()
    )
    return _order_to_out(order, items)


@router.get("/inventory", response_model=PaginatedResponse[OMSInventoryOut])
def list_inventory(
    sku: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_permission("oms:read")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[OMSInventoryOut]:
    tenant_id = principal.tenant_id
    q = db.query(SandboxOMSInventory).filter(SandboxOMSInventory.tenant_id == tenant_id)
    if sku:
        q = q.filter(SandboxOMSInventory.sku == sku)
    total = q.count()
    rows = q.order_by(SandboxOMSInventory.sku.asc()).offset(offset).limit(limit).all()
    return PaginatedResponse[OMSInventoryOut](
        items=[
            OMSInventoryOut(
                sku=r.sku,
                tenant_id=r.tenant_id,
                product_name=r.product_name,
                stock_on_hand=r.stock_on_hand,
                reserved_qty=r.reserved_qty,
                unit_price_minor=r.unit_price_minor,
                currency=r.currency,
                version=r.version,
            )
            for r in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.patch(
    "/orders/{order_id}/address",
    response_model=OMSOrderOut,
    dependencies=[Depends(enforce_enterprise_write_guard)],
)
def update_order_address(
    order_id: str,
    body: OMSAddressUpdateRequest,
    request: Request,
    principal: Principal = Depends(require_permission("oms:write_address")),
    idempotency_key: str = Depends(require_idempotency_key),
    db: Session = Depends(get_db),
) -> OMSOrderOut | JSONResponse:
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

    order = (
        db.query(SandboxOMSOrder)
        .filter(SandboxOMSOrder.tenant_id == tenant_id, SandboxOMSOrder.order_id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail=f"Order '{order_id}' not found")
    if order.order_status not in ("PLACED", "PACKED"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Shipping address cannot be modified once order is '{order.order_status}'.",
        )

    res = db.execute(
        update(SandboxOMSOrder)
        .where(
            SandboxOMSOrder.tenant_id == tenant_id,
            SandboxOMSOrder.order_id == order_id,
            SandboxOMSOrder.version == body.expected_version,
        )
        .values(
            shipping_address=body.shipping_address,
            version=body.expected_version + 1,
            updated_at=utcnow(),
        )
    )
    if res.rowcount == 0:  # type: ignore[attr-defined]
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Optimistic concurrency conflict on order record.",
        )

    db.expire_all()
    updated = (
        db.query(SandboxOMSOrder)
        .filter(SandboxOMSOrder.tenant_id == tenant_id, SandboxOMSOrder.order_id == order_id)
        .one()
    )
    items = (
        db.query(SandboxOMSOrderItem)
        .filter(SandboxOMSOrderItem.tenant_id == tenant_id, SandboxOMSOrderItem.order_id == order_id)
        .all()
    )
    out = _order_to_out(updated, items)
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
        resource_type="oms_order",
        resource_id=order_id,
        outcome="ALLOWED",
        metadata={"action": "update_address"},
    )
    db.commit()
    return out


@router.get("/replacements", response_model=PaginatedResponse[OMSReplacementOut])
def list_replacements(
    order_id: str | None = Query(default=None),
    ticket_id: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_any_permission("oms:read", "oms:read_own")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[OMSReplacementOut]:
    tenant_id = principal.tenant_id
    q = db.query(SandboxOMSReplacement).filter(SandboxOMSReplacement.tenant_id == tenant_id)
    if principal.role == "customer":
        q = q.filter(SandboxOMSReplacement.customer_id == (principal.customer_id or "__none__"))
    if order_id:
        q = q.filter(SandboxOMSReplacement.order_id == order_id)
    if ticket_id:
        q = q.filter(SandboxOMSReplacement.ticket_id == ticket_id)
    total = q.count()
    rows = q.order_by(SandboxOMSReplacement.created_at.desc()).offset(offset).limit(limit).all()
    return PaginatedResponse[OMSReplacementOut](
        items=[_rep_to_out(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/replacements",
    response_model=OMSReplacementOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_enterprise_write_guard)],
)
def create_replacement_order(
    body: OMSReplacementCreateRequest,
    request: Request,
    principal: Principal = Depends(require_permission("oms:write_replacement")),
    idempotency_key: str = Depends(require_idempotency_key),
    db: Session = Depends(get_db),
) -> OMSReplacementOut | JSONResponse:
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

    order = (
        db.query(SandboxOMSOrder)
        .filter(SandboxOMSOrder.tenant_id == tenant_id, SandboxOMSOrder.order_id == body.order_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail=f"Order '{body.order_id}' not found")
    if order.customer_id != body.customer_id:
        raise HTTPException(status_code=409, detail="Customer does not own the specified order.")
    if order.order_status not in ("DELIVERED", "PARTIALLY_DELIVERED"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Replacement not allowed for order status '{order.order_status}'.",
        )

    order_item = (
        db.query(SandboxOMSOrderItem)
        .filter(
            SandboxOMSOrderItem.tenant_id == tenant_id,
            SandboxOMSOrderItem.order_id == body.order_id,
            SandboxOMSOrderItem.sku == body.sku,
        )
        .first()
    )
    if not order_item:
        raise HTTPException(
            status_code=422, detail=f"SKU '{body.sku}' is not part of order '{body.order_id}'."
        )

    # Atomically decrement inventory with optimistic stock guard
    inv_res = db.execute(
        update(SandboxOMSInventory)
        .where(
            SandboxOMSInventory.tenant_id == tenant_id,
            SandboxOMSInventory.sku == body.sku,
            SandboxOMSInventory.stock_on_hand >= body.quantity,
        )
        .values(
            stock_on_hand=SandboxOMSInventory.stock_on_hand - body.quantity,
            reserved_qty=SandboxOMSInventory.reserved_qty + body.quantity,
            version=SandboxOMSInventory.version + 1,
            updated_at=utcnow(),
        )
    )
    if inv_res.rowcount == 0:  # type: ignore[attr-defined]
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Insufficient inventory for SKU '{body.sku}'.",
        )

    replacement_id = f"REP-{uuid.uuid4().hex[:8].upper()}"
    tracking_id = f"TRK-REP-{replacement_id.split('-')[1]}"
    rec = SandboxOMSReplacement(
        replacement_id=replacement_id,
        tenant_id=tenant_id,
        order_id=body.order_id,
        ticket_id=body.ticket_id,
        customer_id=body.customer_id,
        sku=body.sku,
        quantity=body.quantity,
        reason=body.reason,
        status="CREATED",
        tracking_id=tracking_id,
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
            detail=f"Replacement already exists for order '{body.order_id}' and SKU '{body.sku}'.",
        ) from exc

    out = _rep_to_out(rec)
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
        resource_type="oms_replacement",
        resource_id=rec.replacement_id,
        outcome="ALLOWED",
        metadata={"order_id": body.order_id, "sku": body.sku},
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
        raise HTTPException(status_code=409, detail="Concurrent replacement creation conflict.") from exc
    return out
