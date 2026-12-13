from __future__ import annotations

from typing import Protocol, runtime_checkable

import httpx
from quorum_contracts import (
    BillingInvoiceOut,
    CRMCustomerOut,
    CarrierShipmentOut,
    OMSAddressUpdateRequest,
    OMSOrderOut,
    OMSReplacementCreateRequest,
    OMSReplacementOut,
    PaymentRefundDraftCreateRequest,
    PaymentRefundDraftOut,
    RefundEligibilityOut,
    SandboxTicketCreateRequest,
    SandboxTicketOut,
    SandboxTicketTransitionRequest,
)


@runtime_checkable
class CRMAdapter(Protocol):
    def get_customer(
        self,
        *,
        tenant_id: str,
        customer_id: str | None = None,
        email: str | None = None,
    ) -> CRMCustomerOut | None: ...


@runtime_checkable
class OMSAdapter(Protocol):
    def get_order(self, *, tenant_id: str, order_id: str) -> OMSOrderOut | None: ...

    def update_address(
        self,
        *,
        tenant_id: str,
        order_id: str,
        payload: OMSAddressUpdateRequest,
        idempotency_key: str,
    ) -> OMSOrderOut: ...

    def create_replacement(
        self,
        *,
        tenant_id: str,
        payload: OMSReplacementCreateRequest,
        idempotency_key: str,
    ) -> OMSReplacementOut: ...


@runtime_checkable
class BillingAdapter(Protocol):
    def get_invoice_by_order(self, *, tenant_id: str, order_id: str) -> BillingInvoiceOut | None: ...


@runtime_checkable
class CarrierAdapter(Protocol):
    def get_shipment_by_order(self, *, tenant_id: str, order_id: str) -> CarrierShipmentOut | None: ...


@runtime_checkable
class TicketingAdapter(Protocol):
    def create_ticket(
        self,
        *,
        tenant_id: str,
        payload: SandboxTicketCreateRequest,
        idempotency_key: str,
    ) -> SandboxTicketOut: ...

    def transition_ticket(
        self,
        *,
        tenant_id: str,
        ticket_id: str,
        payload: SandboxTicketTransitionRequest,
        idempotency_key: str,
    ) -> SandboxTicketOut: ...


@runtime_checkable
class PaymentsAdapter(Protocol):
    """Refunds remain drafts inside Quorum; no automatic fund release method exists."""

    def check_refund_eligibility(self, *, tenant_id: str, order_id: str) -> RefundEligibilityOut: ...

    def stage_refund_draft(
        self,
        *,
        tenant_id: str,
        payload: PaymentRefundDraftCreateRequest,
        idempotency_key: str,
    ) -> PaymentRefundDraftOut: ...


class HttpSandboxEnterpriseClient:
    """HTTP client implementing the six enterprise adapter interfaces against a sandbox or external API."""

    def __init__(
        self,
        *,
        base_url: str,
        prefix: str = "/api/v1/sandbox",
        timeout_s: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._prefix = prefix.rstrip("/")
        self._timeout_s = timeout_s
        self._transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(base_url=self._base_url, timeout=self._timeout_s, transport=self._transport)

    def get_customer(
        self,
        *,
        tenant_id: str,
        customer_id: str | None = None,
        email: str | None = None,
    ) -> CRMCustomerOut | None:
        with self._client() as client:
            if customer_id:
                r = client.get(f"{self._prefix}/crm/customers/{customer_id}", params={"tenant_id": tenant_id})
                if r.status_code == 404:
                    return None
                r.raise_for_status()
                return CRMCustomerOut.model_validate(r.json())
            r = client.get(
                f"{self._prefix}/crm/customers",
                params={"tenant_id": tenant_id, "email": email, "limit": 1},
            )
            r.raise_for_status()
            items = r.json().get("items", [])
            return CRMCustomerOut.model_validate(items[0]) if items else None

    def get_order(self, *, tenant_id: str, order_id: str) -> OMSOrderOut | None:
        with self._client() as client:
            r = client.get(f"{self._prefix}/oms/orders/{order_id}", params={"tenant_id": tenant_id})
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return OMSOrderOut.model_validate(r.json())

    def update_address(
        self,
        *,
        tenant_id: str,
        order_id: str,
        payload: OMSAddressUpdateRequest,
        idempotency_key: str,
    ) -> OMSOrderOut:
        with self._client() as client:
            r = client.patch(
                f"{self._prefix}/oms/orders/{order_id}/address",
                params={"tenant_id": tenant_id},
                headers={"Idempotency-Key": idempotency_key},
                json=payload.model_dump(mode="json"),
            )
            r.raise_for_status()
            return OMSOrderOut.model_validate(r.json())

    def create_replacement(
        self,
        *,
        tenant_id: str,
        payload: OMSReplacementCreateRequest,
        idempotency_key: str,
    ) -> OMSReplacementOut:
        with self._client() as client:
            r = client.post(
                f"{self._prefix}/oms/replacements",
                params={"tenant_id": tenant_id},
                headers={"Idempotency-Key": idempotency_key},
                json=payload.model_dump(mode="json"),
            )
            r.raise_for_status()
            return OMSReplacementOut.model_validate(r.json())

    def get_invoice_by_order(self, *, tenant_id: str, order_id: str) -> BillingInvoiceOut | None:
        with self._client() as client:
            r = client.get(
                f"{self._prefix}/billing/invoices",
                params={"tenant_id": tenant_id, "order_id": order_id, "limit": 1},
            )
            r.raise_for_status()
            items = r.json().get("items", [])
            return BillingInvoiceOut.model_validate(items[0]) if items else None

    def get_shipment_by_order(self, *, tenant_id: str, order_id: str) -> CarrierShipmentOut | None:
        with self._client() as client:
            r = client.get(
                f"{self._prefix}/carrier/shipments",
                params={"tenant_id": tenant_id, "order_id": order_id, "limit": 1},
            )
            r.raise_for_status()
            items = r.json().get("items", [])
            return CarrierShipmentOut.model_validate(items[0]) if items else None

    def create_ticket(
        self,
        *,
        tenant_id: str,
        payload: SandboxTicketCreateRequest,
        idempotency_key: str,
    ) -> SandboxTicketOut:
        with self._client() as client:
            r = client.post(
                f"{self._prefix}/ticketing/tickets",
                params={"tenant_id": tenant_id},
                headers={"Idempotency-Key": idempotency_key},
                json=payload.model_dump(mode="json"),
            )
            r.raise_for_status()
            return SandboxTicketOut.model_validate(r.json())

    def transition_ticket(
        self,
        *,
        tenant_id: str,
        ticket_id: str,
        payload: SandboxTicketTransitionRequest,
        idempotency_key: str,
    ) -> SandboxTicketOut:
        with self._client() as client:
            r = client.post(
                f"{self._prefix}/ticketing/tickets/{ticket_id}/transition",
                params={"tenant_id": tenant_id},
                headers={"Idempotency-Key": idempotency_key},
                json=payload.model_dump(mode="json"),
            )
            r.raise_for_status()
            return SandboxTicketOut.model_validate(r.json())

    def check_refund_eligibility(self, *, tenant_id: str, order_id: str) -> RefundEligibilityOut:
        with self._client() as client:
            r = client.get(
                f"{self._prefix}/payments/eligibility/{order_id}",
                params={"tenant_id": tenant_id},
            )
            r.raise_for_status()
            return RefundEligibilityOut.model_validate(r.json())

    def stage_refund_draft(
        self,
        *,
        tenant_id: str,
        payload: PaymentRefundDraftCreateRequest,
        idempotency_key: str,
    ) -> PaymentRefundDraftOut:
        with self._client() as client:
            r = client.post(
                f"{self._prefix}/payments/refund-drafts",
                params={"tenant_id": tenant_id},
                headers={"Idempotency-Key": idempotency_key},
                json=payload.model_dump(mode="json"),
            )
            r.raise_for_status()
            return PaymentRefundDraftOut.model_validate(r.json())
