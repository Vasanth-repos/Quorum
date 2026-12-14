from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from quorum_contracts import (
    CarrierEventAppendRequest,
    CarrierShipmentOut,
    CarrierTrackingEventOut,
    PaginatedResponse,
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
from quorum_api.sandbox_db import SandboxCarrierEvent, SandboxCarrierShipment, SandboxOMSOrder
from quorum_api.security.audit import record_security_event
from quorum_api.security.rbac import Principal, require_any_permission, require_permission

router = APIRouter(
    prefix="/api/v1/sandbox/carrier",
    tags=["sandbox-carrier"],
    dependencies=[Depends(ensure_sandbox_enabled)],
)

VALID_SHIPMENT_TRANSITIONS: dict[str, set[str]] = {
    "LABEL_CREATED": {"IN_TRANSIT", "EXCEPTION"},
    "IN_TRANSIT": {"OUT_FOR_DELIVERY", "DELIVERED", "LOST_SUSPECTED", "EXCEPTION", "RETURNED_TO_SENDER"},
    "OUT_FOR_DELIVERY": {"DELIVERED", "EXCEPTION", "LOST_SUSPECTED", "RETURNED_TO_SENDER"},
    "EXCEPTION": {"IN_TRANSIT", "OUT_FOR_DELIVERY", "LOST_SUSPECTED", "RETURNED_TO_SENDER", "DELIVERED"},
    "LOST_SUSPECTED": {"IN_TRANSIT", "RETURNED_TO_SENDER"},
    "DELIVERED": set(),
    "RETURNED_TO_SENDER": set(),
}


def _to_out(ship: SandboxCarrierShipment, events: list[SandboxCarrierEvent]) -> CarrierShipmentOut:
    return CarrierShipmentOut(
        tracking_id=ship.tracking_id,
        tenant_id=ship.tenant_id,
        order_id=ship.order_id,
        carrier_name=ship.carrier_name,
        shipment_status=ship.shipment_status,  # type: ignore[arg-type]
        last_scan_location=ship.last_scan_location,
        delivered_at=ship.delivered_at,
        estimated_delivery=ship.estimated_delivery,
        exception_code=ship.exception_code,
        events=[
            CarrierTrackingEventOut(
                event_id=e.event_id,
                tracking_id=e.tracking_id,
                status=e.status,  # type: ignore[arg-type]
                location=e.location,
                description=e.description,
                occurred_at=e.occurred_at,
            )
            for e in events
        ],
        version=ship.version,
        updated_at=ship.updated_at,
    )


@router.get("/shipments", response_model=PaginatedResponse[CarrierShipmentOut])
def list_shipments(
    order_id: str | None = Query(default=None),
    shipment_status: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_any_permission("carrier:read", "carrier:read_own")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[CarrierShipmentOut]:
    tenant_id = principal.tenant_id
    q = db.query(SandboxCarrierShipment).filter(SandboxCarrierShipment.tenant_id == tenant_id)
    if principal.role == "customer":
        own_order_ids = [
            o.order_id
            for o in db.query(SandboxOMSOrder)
            .filter(
                SandboxOMSOrder.tenant_id == tenant_id,
                SandboxOMSOrder.customer_id == (principal.customer_id or "__none__"),
            )
            .all()
        ]
        q = q.filter(SandboxCarrierShipment.order_id.in_(own_order_ids or ["__none__"]))
    if order_id:
        q = q.filter(SandboxCarrierShipment.order_id == order_id)
    if shipment_status:
        q = q.filter(SandboxCarrierShipment.shipment_status == shipment_status.upper().strip())
    total = q.count()
    ships = q.order_by(SandboxCarrierShipment.tracking_id.asc()).offset(offset).limit(limit).all()
    tids = [s.tracking_id for s in ships]
    events_by_tid: dict[str, list[SandboxCarrierEvent]] = {}
    if tids:
        for ev in (
            db.query(SandboxCarrierEvent)
            .filter(SandboxCarrierEvent.tenant_id == tenant_id, SandboxCarrierEvent.tracking_id.in_(tids))
            .order_by(SandboxCarrierEvent.occurred_at.asc())
            .all()
        ):
            events_by_tid.setdefault(ev.tracking_id, []).append(ev)
    return PaginatedResponse[CarrierShipmentOut](
        items=[_to_out(s, events_by_tid.get(s.tracking_id, [])) for s in ships],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/shipments/{tracking_id}", response_model=CarrierShipmentOut)
def get_shipment(
    tracking_id: str,
    principal: Principal = Depends(require_any_permission("carrier:read", "carrier:read_own")),
    db: Session = Depends(get_db),
) -> CarrierShipmentOut:
    tenant_id = principal.tenant_id
    ship = (
        db.query(SandboxCarrierShipment)
        .filter(
            SandboxCarrierShipment.tenant_id == tenant_id,
            SandboxCarrierShipment.tracking_id == tracking_id,
        )
        .first()
    )
    if not ship:
        raise HTTPException(status_code=404, detail=f"Shipment '{tracking_id}' not found")
    if principal.role == "customer":
        order = (
            db.query(SandboxOMSOrder)
            .filter(SandboxOMSOrder.tenant_id == tenant_id, SandboxOMSOrder.order_id == ship.order_id)
            .first()
        )
        if not order or order.customer_id != principal.customer_id:
            record_security_event(
                db,
                tenant_id=tenant_id,
                actor_user_id=principal.user_id,
                actor_role=principal.role,
                event_type="ACCESS_DENIED",
                resource_type="carrier_shipment",
                resource_id=tracking_id,
                outcome="DENIED",
                metadata={"reason": "Customer cannot access another customer's shipment"},
            )
            db.commit()
            raise HTTPException(status_code=403, detail="Cannot access another customer's shipment")
    events = (
        db.query(SandboxCarrierEvent)
        .filter(SandboxCarrierEvent.tenant_id == tenant_id, SandboxCarrierEvent.tracking_id == tracking_id)
        .order_by(SandboxCarrierEvent.occurred_at.asc())
        .all()
    )
    return _to_out(ship, events)


@router.post(
    "/shipments/{tracking_id}/events",
    response_model=CarrierShipmentOut,
    dependencies=[Depends(enforce_enterprise_write_guard)],
)
def append_tracking_event(
    tracking_id: str,
    body: CarrierEventAppendRequest,
    request: Request,
    principal: Principal = Depends(require_permission("carrier:write_event")),
    idempotency_key: str = Depends(require_idempotency_key),
    db: Session = Depends(get_db),
) -> CarrierShipmentOut | JSONResponse:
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

    ship = (
        db.query(SandboxCarrierShipment)
        .filter(
            SandboxCarrierShipment.tenant_id == tenant_id,
            SandboxCarrierShipment.tracking_id == tracking_id,
        )
        .first()
    )
    if not ship:
        raise HTTPException(status_code=404, detail=f"Shipment '{tracking_id}' not found")

    allowed = VALID_SHIPMENT_TRANSITIONS.get(ship.shipment_status, set())
    if body.status != ship.shipment_status and body.status not in allowed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invalid shipment transition '{ship.shipment_status}' -> '{body.status}'.",
        )

    now = utcnow()
    delivered_at = now if body.status == "DELIVERED" else ship.delivered_at
    res = db.execute(
        update(SandboxCarrierShipment)
        .where(
            SandboxCarrierShipment.tenant_id == tenant_id,
            SandboxCarrierShipment.tracking_id == tracking_id,
            SandboxCarrierShipment.version == body.expected_version,
        )
        .values(
            shipment_status=body.status,
            last_scan_location=body.location,
            exception_code=body.exception_code,
            delivered_at=delivered_at,
            version=body.expected_version + 1,
            updated_at=now,
        )
    )
    if res.rowcount == 0:  # type: ignore[attr-defined]
        db.rollback()
        raise HTTPException(status_code=409, detail="Optimistic concurrency conflict on shipment record.")

    db.add(
        SandboxCarrierEvent(
            event_id=f"CEV-{uuid.uuid4().hex[:10].upper()}",
            tenant_id=tenant_id,
            tracking_id=tracking_id,
            status=body.status,
            location=body.location,
            description=body.description,
            occurred_at=now,
        )
    )
    db.flush()
    db.expire_all()
    updated = (
        db.query(SandboxCarrierShipment)
        .filter(
            SandboxCarrierShipment.tenant_id == tenant_id,
            SandboxCarrierShipment.tracking_id == tracking_id,
        )
        .one()
    )
    events = (
        db.query(SandboxCarrierEvent)
        .filter(SandboxCarrierEvent.tenant_id == tenant_id, SandboxCarrierEvent.tracking_id == tracking_id)
        .order_by(SandboxCarrierEvent.occurred_at.asc())
        .all()
    )
    out = _to_out(updated, events)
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
        resource_type="carrier_shipment",
        resource_id=tracking_id,
        outcome="ALLOWED",
        metadata={"status": body.status},
    )
    db.commit()
    return out
