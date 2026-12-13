from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.websocket import broadcaster
from app.db.models import BillingInvoice, CarrierShipment, Customer, Order, ReplacementRequest
from app.db.session import get_db
from app.guardrails.schemas import ChaosSwitchUpdate
from app.services.auth import AuthUser, require_role
from app.services.chaos import chaos_board

router = APIRouter(prefix="/api/chaos", tags=["chaos"])


@router.get("")
def get_chaos_flags(_user: AuthUser = Depends(require_role("admin"))) -> dict[str, Any]:
    return chaos_board.get_flags()


@router.post("")
def update_chaos_flags(
    body: ChaosSwitchUpdate,
    _user: AuthUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    updated = chaos_board.update(**body.model_dump())
    broadcaster.emit_sync("chaos_updated", updated)
    return updated


@router.post("/reset")
def reset_chaos_flags(_user: AuthUser = Depends(require_role("admin"))) -> dict[str, Any]:
    updated = chaos_board.reset()
    broadcaster.emit_sync("chaos_updated", updated)
    return updated


@router.get("/enterprise-snapshot")
def enterprise_snapshot(
    db: Session = Depends(get_db),
    _user: AuthUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    """Inspect current simulated CRM, OMS, Billing, Carrier, and Replacement records."""
    return {
        "customers": db.query(Customer).count(),
        "orders": [
            {
                "order_id": o.order_id,
                "customer_id": o.customer_id,
                "product_name": o.product_name,
                "item_value": o.item_value,
                "status": o.status,
                "shipping_address": o.shipping_address,
            }
            for o in db.query(Order).all()
        ],
        "invoices": db.query(BillingInvoice).count(),
        "shipments": db.query(CarrierShipment).count(),
        "replacements": [
            {
                "replacement_id": r.replacement_id,
                "ticket_id": r.ticket_id,
                "order_id": r.order_id,
                "status": r.status,
                "tracking_id": r.tracking_id,
            }
            for r in db.query(ReplacementRequest).all()
        ],
    }
