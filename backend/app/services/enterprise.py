from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    BillingInvoice,
    CarrierShipment,
    Customer,
    DepartmentHandoff,
    Order,
    RefundDraft,
    ReplacementRequest,
    Ticket,
)
from app.services.chaos import chaos_board
from app.services.connectors import (
    EnterpriseConnector,
    ServiceTimeoutError,
    ServiceUnavailableError,
    WebhookRESTConnector,
)


class SimulatedEnterpriseServices:
    """Simulated CRM, OMS, Billing, Carrier/Logistics, Ticketing, and Payments microservices."""

    @staticmethod
    def _days_since(dt: datetime | None) -> int:
        if not dt:
            return 0
        now = datetime.now(timezone.utc)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0, (now - dt).days)

    # --- CRM ---
    def crm_get_customer(
        self,
        db: Session,
        *,
        customer_id: str | None = None,
        email: str | None = None,
        phone: str | None = None,
    ) -> dict[str, Any] | None:
        q = db.query(Customer)
        row = None
        if customer_id:
            row = q.filter(Customer.customer_id == customer_id).first()
        elif email:
            row = q.filter(Customer.email == email.lower().strip()).first()
        elif phone:
            row = q.filter(Customer.phone == phone.strip()).first()
        if not row:
            return None
        return {
            "source_system": "CRM",
            "customer_id": row.customer_id,
            "name": row.name,
            "email": row.email,
            "phone": row.phone,
            "tier": row.tier,
            "address": row.address,
            "payment_last4": row.payment_last4,
        }

    # --- OMS ---
    def oms_get_order(self, db: Session, *, order_id: str) -> dict[str, Any] | None:
        if chaos_board.get_flags().get("oms_503") or chaos_board.is_oms_circuit_open():
            chaos_board.record_oms_failure()
            raise ServiceUnavailableError("OMS HTTP 503 Service Unavailable (Chaos Switchboard)")

        normalized = order_id if order_id.startswith("#") else f"#{order_id.lstrip('#')}"
        row = db.query(Order).filter(Order.order_id == normalized).first()
        if not row:
            return None
        return {
            "source_system": "OMS",
            "order_id": row.order_id,
            "customer_id": row.customer_id,
            "sku": row.sku,
            "product_name": row.product_name,
            "item_value": float(row.item_value),
            "currency": row.currency,
            "order_status": row.status,
            "shipping_address": row.shipping_address,
            "order_date": row.order_date.isoformat(),
            "delivered_at": row.delivered_at.isoformat() if row.delivered_at else None,
            "days_since_delivery": self._days_since(row.delivered_at),
            "facts_degraded": False,
        }

    def oms_update_shipping_address(self, db: Session, *, order_id: str, new_address: str) -> dict[str, Any]:
        if chaos_board.get_flags().get("oms_503"):
            raise ServiceUnavailableError("OMS HTTP 503 Service Unavailable during write")
        normalized = order_id if order_id.startswith("#") else f"#{order_id.lstrip('#')}"
        row = db.query(Order).filter(Order.order_id == normalized).first()
        if not row:
            raise ValueError(f"Order {normalized} not found")
        row.shipping_address = new_address
        db.flush()
        return {
            "order_id": row.order_id,
            "shipping_address": row.shipping_address,
            "order_status": row.status,
        }

    def oms_create_replacement_request(
        self,
        db: Session,
        *,
        ticket_id: str,
        order_id: str,
        customer_id: str,
        sku: str,
        reason: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        existing = db.query(ReplacementRequest).filter(ReplacementRequest.idempotency_key == idempotency_key).first()
        if existing:
            return {
                "replacement_id": existing.replacement_id,
                "ticket_id": existing.ticket_id,
                "order_id": existing.order_id,
                "sku": existing.sku,
                "status": existing.status,
                "tracking_id": existing.tracking_id,
                "idempotent_replay": True,
            }
        # Flagship story uses R-552 when ticket is T-104 or sequential ID
        count = db.query(ReplacementRequest).count()
        rep_id = "R-552" if (order_id == "#8841" and count == 0) else f"R-{553 + count}"
        tracking_id = f"TRK-REP-{rep_id.split('-')[1]}"
        rec = ReplacementRequest(
            replacement_id=rep_id,
            ticket_id=ticket_id,
            order_id=order_id,
            customer_id=customer_id,
            sku=sku,
            reason=reason,
            status="CREATED",
            tracking_id=tracking_id,
            idempotency_key=idempotency_key,
        )
        db.add(rec)
        db.flush()
        return {
            "replacement_id": rec.replacement_id,
            "ticket_id": rec.ticket_id,
            "order_id": rec.order_id,
            "sku": rec.sku,
            "status": rec.status,
            "tracking_id": rec.tracking_id,
            "idempotent_replay": False,
        }

    def oms_get_replacement_by_ticket(self, db: Session, *, ticket_id: str) -> dict[str, Any] | None:
        rec = (
            db.query(ReplacementRequest)
            .filter(ReplacementRequest.ticket_id == ticket_id)
            .order_by(ReplacementRequest.created_at.desc())
            .first()
        )
        if not rec:
            return None
        return {
            "replacement_id": rec.replacement_id,
            "ticket_id": rec.ticket_id,
            "order_id": rec.order_id,
            "sku": rec.sku,
            "status": rec.status,
            "tracking_id": rec.tracking_id,
        }

    # --- Billing ---
    def billing_get_invoice(self, db: Session, *, order_id: str) -> dict[str, Any] | None:
        normalized = order_id if order_id.startswith("#") else f"#{order_id.lstrip('#')}"
        row = db.query(BillingInvoice).filter(BillingInvoice.order_id == normalized).first()
        if not row:
            return None
        return {
            "source_system": "Billing",
            "invoice_id": row.invoice_id,
            "order_id": row.order_id,
            "customer_id": row.customer_id,
            "sku": row.sku,
            "product_name": row.product_name,
            "amount": float(row.amount),
            "currency": row.currency,
            "payment_method_last4": row.payment_method_last4,
            "payment_status": row.payment_status,
            "issued_at": row.issued_at.isoformat(),
        }

    # --- Carrier / Logistics ---
    def carrier_get_tracking(self, db: Session, *, order_id: str) -> dict[str, Any] | None:
        normalized = order_id if order_id.startswith("#") else f"#{order_id.lstrip('#')}"
        row = db.query(CarrierShipment).filter(CarrierShipment.order_id == normalized).first()
        if not row:
            return None
        return {
            "source_system": "Carrier",
            "tracking_id": row.tracking_id,
            "order_id": row.order_id,
            "carrier_name": row.carrier_name,
            "carrier_status": row.status,
            "last_scan_location": row.last_scan_location,
            "delivered_at": row.delivered_at.isoformat() if row.delivered_at else None,
            "days_since_delivery": self._days_since(row.delivered_at),
            "estimated_delivery": row.estimated_delivery.isoformat() if row.estimated_delivery else None,
            "scan_history": row.scan_history,
        }

    # --- Payments (Drafts ONLY for agents; release is human-only!) ---
    def payments_stage_refund_draft(
        self,
        db: Session,
        *,
        ticket_id: str,
        order_id: str,
        customer_id: str,
        amount: float,
        reason: str,
        approver_1: str,
        approver_2: str | None,
        requires_second_approver: bool,
        idempotency_key: str,
    ) -> dict[str, Any]:
        if chaos_board.consume_payment_timeout_once(idempotency_key):
            raise ServiceTimeoutError("Payments API timed out (Chaos Switchboard); retry safely with idempotency key.")

        existing = db.query(RefundDraft).filter(RefundDraft.idempotency_key == idempotency_key).first()
        if existing:
            return {
                "refund_id": existing.refund_id,
                "ticket_id": existing.ticket_id,
                "order_id": existing.order_id,
                "amount": float(existing.amount),
                "status": existing.status,
                "idempotent_replay": True,
            }
        count = db.query(RefundDraft).count()
        refund_id = f"RF-{301 + count}"
        rec = RefundDraft(
            refund_id=refund_id,
            ticket_id=ticket_id,
            order_id=order_id,
            customer_id=customer_id,
            amount=float(amount),
            reason=reason,
            status="DRAFT",
            requires_second_approver=requires_second_approver,
            approver_1=approver_1,
            approver_2=approver_2,
            idempotency_key=idempotency_key,
        )
        db.add(rec)
        db.flush()
        return {
            "refund_id": rec.refund_id,
            "ticket_id": rec.ticket_id,
            "order_id": rec.order_id,
            "amount": float(rec.amount),
            "status": rec.status,
            "requires_second_approver": rec.requires_second_approver,
            "idempotent_replay": False,
        }

    def payments_get_refund_by_ticket(self, db: Session, *, ticket_id: str) -> dict[str, Any] | None:
        rec = (
            db.query(RefundDraft)
            .filter(RefundDraft.ticket_id == ticket_id)
            .order_by(RefundDraft.created_at.desc())
            .first()
        )
        if not rec:
            return None
        return {
            "refund_id": rec.refund_id,
            "ticket_id": rec.ticket_id,
            "order_id": rec.order_id,
            "amount": float(rec.amount),
            "status": rec.status,
            "requires_second_approver": rec.requires_second_approver,
            "approver_1": rec.approver_1,
            "approver_2": rec.approver_2,
        }

    # --- Ticketing & Department Hand-offs ---
    def ticketing_get_customer_history(self, db: Session, *, customer_id: str) -> list[dict[str, Any]]:
        rows = (
            db.query(Ticket)
            .filter(Ticket.customer_id == customer_id)
            .order_by(Ticket.created_at.desc())
            .limit(10)
            .all()
        )
        return [
            {
                "ticket_id": r.ticket_id,
                "order_id": r.order_id,
                "channel": r.channel,
                "intent_category": r.intent_category,
                "status": r.status,
                "priority": r.priority,
                "subject": r.subject,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]

    def ticketing_update_ticket(
        self,
        db: Session,
        *,
        ticket_id: str,
        status: str | None = None,
        priority: str | None = None,
        intent_category: str | None = None,
        assigned_team: str | None = None,
    ) -> dict[str, Any]:
        t = db.query(Ticket).filter(Ticket.ticket_id == ticket_id).first()
        if not t:
            raise ValueError(f"Ticket {ticket_id} not found")
        if status is not None:
            t.status = status
        if priority is not None:
            t.priority = priority
        if intent_category is not None:
            t.intent_category = intent_category
        if assigned_team is not None:
            t.assigned_team = assigned_team
        db.flush()
        return {
            "ticket_id": t.ticket_id,
            "status": t.status,
            "priority": t.priority,
            "intent_category": t.intent_category,
            "assigned_team": t.assigned_team,
        }

    def ticketing_open_department_handoff(
        self,
        db: Session,
        *,
        ticket_id: str,
        department: str,
        sla_hours: int,
        summary: str,
        evidence_pack: dict[str, Any],
        idempotency_key: str,
    ) -> dict[str, Any]:
        existing = db.query(DepartmentHandoff).filter(DepartmentHandoff.idempotency_key == idempotency_key).first()
        if existing:
            return {
                "handoff_id": existing.handoff_id,
                "ticket_id": existing.ticket_id,
                "department": existing.department,
                "sla_hours": existing.sla_hours,
                "status": existing.status,
                "idempotent_replay": True,
            }
        handoff_id = f"HO-{uuid.uuid4().hex[:6].upper()}"
        rec = DepartmentHandoff(
            handoff_id=handoff_id,
            ticket_id=ticket_id,
            department=department,
            sla_hours=sla_hours,
            status="OPEN",
            summary=summary,
            evidence_pack=evidence_pack,
            idempotency_key=idempotency_key,
        )
        db.add(rec)
        db.flush()
        return {
            "handoff_id": rec.handoff_id,
            "ticket_id": rec.ticket_id,
            "department": rec.department,
            "sla_hours": rec.sla_hours,
            "status": rec.status,
            "idempotent_replay": False,
        }

    def ticketing_get_handoff_by_ticket(self, db: Session, *, ticket_id: str) -> dict[str, Any] | None:
        rec = (
            db.query(DepartmentHandoff)
            .filter(DepartmentHandoff.ticket_id == ticket_id)
            .order_by(DepartmentHandoff.created_at.desc())
            .first()
        )
        if not rec:
            return None
        return {
            "handoff_id": rec.handoff_id,
            "ticket_id": rec.ticket_id,
            "department": rec.department,
            "sla_hours": rec.sla_hours,
            "status": rec.status,
        }


_simulated_services = SimulatedEnterpriseServices()


def build_enterprise_connector() -> EnterpriseConnector:
    if settings.quorum_enterprise_mode.lower().strip() == "rest":
        fallback = _simulated_services if settings.quorum_connector_fallback_simulated else None
        return WebhookRESTConnector(fallback=fallback)
    return _simulated_services


class _EnterpriseServiceProxy:
    """Delegates to the configured EnterpriseConnector (simulated or REST/webhook)."""

    def __getattr__(self, name: str) -> Any:
        return getattr(build_enterprise_connector(), name)


enterprise_services: EnterpriseConnector = _EnterpriseServiceProxy()  # type: ignore[assignment]
