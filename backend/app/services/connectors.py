from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any, Protocol, runtime_checkable

import httpx
from sqlalchemy.orm import Session

from app.config import settings


class ServiceUnavailableError(RuntimeError):
    """HTTP 503 service outage from an enterprise connector."""


class ServiceTimeoutError(TimeoutError):
    """API timeout from an enterprise connector."""


@runtime_checkable
class EnterpriseConnector(Protocol):
    """Pluggable interface for CRM, OMS, Billing, Carrier, Payments, and Ticketing backends."""

    def crm_get_customer(
        self,
        db: Session,
        *,
        customer_id: str | None = None,
        email: str | None = None,
        phone: str | None = None,
    ) -> dict[str, Any] | None: ...

    def oms_get_order(self, db: Session, *, order_id: str) -> dict[str, Any] | None: ...

    def oms_update_shipping_address(
        self, db: Session, *, order_id: str, new_address: str
    ) -> dict[str, Any]: ...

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
    ) -> dict[str, Any]: ...

    def oms_get_replacement_by_ticket(self, db: Session, *, ticket_id: str) -> dict[str, Any] | None: ...

    def billing_get_invoice(self, db: Session, *, order_id: str) -> dict[str, Any] | None: ...

    def carrier_get_tracking(self, db: Session, *, order_id: str) -> dict[str, Any] | None: ...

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
    ) -> dict[str, Any]: ...

    def payments_get_refund_by_ticket(self, db: Session, *, ticket_id: str) -> dict[str, Any] | None: ...

    def ticketing_get_customer_history(self, db: Session, *, customer_id: str) -> list[dict[str, Any]]: ...

    def ticketing_update_ticket(
        self,
        db: Session,
        *,
        ticket_id: str,
        status: str | None = None,
        priority: str | None = None,
        intent_category: str | None = None,
        assigned_team: str | None = None,
    ) -> dict[str, Any]: ...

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
    ) -> dict[str, Any]: ...

    def ticketing_get_handoff_by_ticket(self, db: Session, *, ticket_id: str) -> dict[str, Any] | None: ...


class WebhookRESTConnector:
    """HTTP/REST adapter for live CRM, OMS, Billing, Carrier, Payments, and Ticketing endpoints.

    Dispatches signed JSON requests to `<base_url>/<operation>` and optionally delegates to a
    fallback connector (e.g., `SimulatedEnterpriseServices`) when `base_url` is unset.
    """

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        hmac_secret: str | None = None,
        timeout_s: float | None = None,
        fallback: EnterpriseConnector | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url if base_url is not None else settings.quorum_connector_base_url).rstrip("/")
        self.api_key = api_key if api_key is not None else settings.quorum_connector_api_key
        self.hmac_secret = hmac_secret if hmac_secret is not None else settings.quorum_connector_hmac_secret
        self.timeout_s = timeout_s if timeout_s is not None else settings.quorum_connector_timeout_s
        self.fallback = fallback
        self._transport = transport

    def _sign(self, body_bytes: bytes) -> str:
        if not self.hmac_secret:
            return ""
        return hmac.new(self.hmac_secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()

    def _call(self, operation: str, payload: dict[str, Any], fallback_fn: Any) -> Any:
        if not self.base_url:
            if self.fallback is not None:
                return fallback_fn()
            raise ServiceUnavailableError(f"Enterprise connector base_url not configured for {operation}")

        url = f"{self.base_url}/{operation.lstrip('/')}"
        raw_body = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        sig = self._sign(raw_body)
        if sig:
            headers["X-Quorum-Signature"] = f"sha256={sig}"

        try:
            with httpx.Client(timeout=self.timeout_s, transport=self._transport) as client:
                resp = client.post(url, content=raw_body, headers=headers)
        except httpx.TimeoutException as exc:
            raise ServiceTimeoutError(f"Connector timeout on {operation}: {exc}") from exc
        except httpx.HTTPError as exc:
            raise ServiceUnavailableError(f"Connector transport error on {operation}: {exc}") from exc

        if resp.status_code == 503:
            raise ServiceUnavailableError(f"Connector HTTP 503 on {operation}")
        if resp.status_code == 504:
            raise ServiceTimeoutError(f"Connector HTTP 504 on {operation}")
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json()

    def crm_get_customer(
        self,
        db: Session,
        *,
        customer_id: str | None = None,
        email: str | None = None,
        phone: str | None = None,
    ) -> dict[str, Any] | None:
        return self._call(
            "crm/customer",
            {"customer_id": customer_id, "email": email, "phone": phone},
            lambda: self.fallback.crm_get_customer(db, customer_id=customer_id, email=email, phone=phone),  # type: ignore[union-attr]
        )

    def oms_get_order(self, db: Session, *, order_id: str) -> dict[str, Any] | None:
        return self._call(
            "oms/order",
            {"order_id": order_id},
            lambda: self.fallback.oms_get_order(db, order_id=order_id),  # type: ignore[union-attr]
        )

    def oms_update_shipping_address(self, db: Session, *, order_id: str, new_address: str) -> dict[str, Any]:
        return self._call(
            "oms/order/address",
            {"order_id": order_id, "new_address": new_address},
            lambda: self.fallback.oms_update_shipping_address(db, order_id=order_id, new_address=new_address),  # type: ignore[union-attr]
        )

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
        return self._call(
            "oms/replacements",
            {
                "ticket_id": ticket_id,
                "order_id": order_id,
                "customer_id": customer_id,
                "sku": sku,
                "reason": reason,
                "idempotency_key": idempotency_key,
            },
            lambda: self.fallback.oms_create_replacement_request(  # type: ignore[union-attr]
                db,
                ticket_id=ticket_id,
                order_id=order_id,
                customer_id=customer_id,
                sku=sku,
                reason=reason,
                idempotency_key=idempotency_key,
            ),
        )

    def oms_get_replacement_by_ticket(self, db: Session, *, ticket_id: str) -> dict[str, Any] | None:
        return self._call(
            "oms/replacements/by-ticket",
            {"ticket_id": ticket_id},
            lambda: self.fallback.oms_get_replacement_by_ticket(db, ticket_id=ticket_id),  # type: ignore[union-attr]
        )

    def billing_get_invoice(self, db: Session, *, order_id: str) -> dict[str, Any] | None:
        return self._call(
            "billing/invoice",
            {"order_id": order_id},
            lambda: self.fallback.billing_get_invoice(db, order_id=order_id),  # type: ignore[union-attr]
        )

    def carrier_get_tracking(self, db: Session, *, order_id: str) -> dict[str, Any] | None:
        return self._call(
            "carrier/tracking",
            {"order_id": order_id},
            lambda: self.fallback.carrier_get_tracking(db, order_id=order_id),  # type: ignore[union-attr]
        )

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
        return self._call(
            "payments/refund-drafts",
            {
                "ticket_id": ticket_id,
                "order_id": order_id,
                "customer_id": customer_id,
                "amount": amount,
                "reason": reason,
                "approver_1": approver_1,
                "approver_2": approver_2,
                "requires_second_approver": requires_second_approver,
                "idempotency_key": idempotency_key,
            },
            lambda: self.fallback.payments_stage_refund_draft(  # type: ignore[union-attr]
                db,
                ticket_id=ticket_id,
                order_id=order_id,
                customer_id=customer_id,
                amount=amount,
                reason=reason,
                approver_1=approver_1,
                approver_2=approver_2,
                requires_second_approver=requires_second_approver,
                idempotency_key=idempotency_key,
            ),
        )

    def payments_get_refund_by_ticket(self, db: Session, *, ticket_id: str) -> dict[str, Any] | None:
        return self._call(
            "payments/refund-drafts/by-ticket",
            {"ticket_id": ticket_id},
            lambda: self.fallback.payments_get_refund_by_ticket(db, ticket_id=ticket_id),  # type: ignore[union-attr]
        )

    def ticketing_get_customer_history(self, db: Session, *, customer_id: str) -> list[dict[str, Any]]:
        return self._call(
            "ticketing/history",
            {"customer_id": customer_id},
            lambda: self.fallback.ticketing_get_customer_history(db, customer_id=customer_id),  # type: ignore[union-attr]
        )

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
        return self._call(
            "ticketing/update",
            {
                "ticket_id": ticket_id,
                "status": status,
                "priority": priority,
                "intent_category": intent_category,
                "assigned_team": assigned_team,
            },
            lambda: self.fallback.ticketing_update_ticket(  # type: ignore[union-attr]
                db,
                ticket_id=ticket_id,
                status=status,
                priority=priority,
                intent_category=intent_category,
                assigned_team=assigned_team,
            ),
        )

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
        return self._call(
            "ticketing/handoffs",
            {
                "ticket_id": ticket_id,
                "department": department,
                "sla_hours": sla_hours,
                "summary": summary,
                "evidence_pack": evidence_pack,
                "idempotency_key": idempotency_key,
            },
            lambda: self.fallback.ticketing_open_department_handoff(  # type: ignore[union-attr]
                db,
                ticket_id=ticket_id,
                department=department,
                sla_hours=sla_hours,
                summary=summary,
                evidence_pack=evidence_pack,
                idempotency_key=idempotency_key,
            ),
        )

    def ticketing_get_handoff_by_ticket(self, db: Session, *, ticket_id: str) -> dict[str, Any] | None:
        return self._call(
            "ticketing/handoffs/by-ticket",
            {"ticket_id": ticket_id},
            lambda: self.fallback.ticketing_get_handoff_by_ticket(db, ticket_id=ticket_id),  # type: ignore[union-attr]
        )
