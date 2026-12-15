from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status
from quorum_contracts import (
    CRMCustomerLookupArgs,
    CRMCustomerOut,
    CarrierOpenInvestigationArgs,
    CarrierShipmentOut,
    CarrierTrackingLookupArgs,
    ConnectorDomain,
    MinimalCustomerView,
    OMSCancelReplacementArgs,
    OMSCreateReplacementArgs,
    OMSOrderLookupArgs,
    OMSOrderOut,
    OMSUpdateAddressArgs,
    OMSAddressUpdateRequest,
    OMSReplacementCreateRequest,
    PaymentRefundDraftCreateRequest,
    PaymentsRefundStatusLookupArgs,
    PaymentsStageRefundDraftArgs,
    SandboxTicketOut,
    SandboxTicketTransitionRequest,
    TicketingHistoryLookupArgs,
    TicketingUpdateArgs,
)
from quorum_integrations.connectors import (
    ConnectorAuthError,
    ConnectorCapabilityError,
    ConnectorError,
    ConnectorRateLimitError,
)
from sqlalchemy.orm import Session

from quorum_api.integrations_service.runtime import get_active_connector
from quorum_api.sandbox_db import SandboxPaymentRefundDraft
from quorum_api.security.pii import mask_email, mask_phone
from quorum_api.security.rbac import Principal

TOOL_TO_DOMAIN: dict[str, ConnectorDomain] = {
    "crm_get_customer_scoped": "crm",
    "crm_update_account_access": "crm",
    "oms_get_order": "oms",
    "oms_update_shipping_address": "oms",
    "oms_create_replacement_request": "oms",
    "oms_cancel_replacement_request": "oms",
    "carrier_get_tracking": "carrier",
    "carrier_open_investigation": "carrier",
    "ticketing_get_history": "ticketing",
    "ticketing_update_status": "ticketing",
    "payments_get_refund_status": "payments",
    "payments_stage_refund_draft": "payments",
}

ACTION_TO_DOMAIN: dict[str, ConnectorDomain] = {
    "create_replacement_request": "oms",
    "update_shipping_address": "oms",
    "cancel_replacement_request": "oms",
    "open_carrier_investigation": "carrier",
    "update_account_access": "crm",
    "escalate_ticket_tier2": "ticketing",
    "stage_refund_draft": "payments",
}


def effective_adapter_capability_flags(
    db: Session,
    *,
    tenant_id: str,
    planned_action: str,
    state_reversal_override: bool = True,
) -> tuple[bool, bool, str]:
    domain = ACTION_TO_DOMAIN.get(planned_action)
    if domain is None:
        return bool(state_reversal_override), True, "sandbox"
    _rec, _inst, caps = get_active_connector(db, tenant_id=tenant_id, domain=domain)
    supports_reversal = (
        bool(state_reversal_override)
        and bool(caps.supports_reversal)
        and bool(caps.supports_readback_verification)
    )
    supports_idempotency = bool(caps.supports_idempotency)
    return supports_reversal, supports_idempotency, caps.provider


def enforce_connector_capabilities_for_tool(
    db: Session,
    *,
    tenant_id: str,
    tool_name: str,
    is_write: bool,
) -> None:
    domain = TOOL_TO_DOMAIN.get(tool_name)
    if domain is None or not is_write:
        return
    _rec, _inst, caps = get_active_connector(db, tenant_id=tenant_id, domain=domain)
    if tool_name == "payments_stage_refund_draft":
        if not caps.supports_refund_draft_handoff:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Connector capability limitation: {caps.provider} ({domain}) does not support "
                    "refund draft handoff."
                ),
            )
        return
    if not caps.supports_write:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Connector capability limitation: {caps.provider} ({domain}) restricts automated "
                f"writes ({', '.join(caps.restrictions)})."
            ),
        )
    if not caps.supports_idempotency:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Connector capability limitation: {caps.provider} ({domain}) lacks safe write "
                "idempotency guarantees; automated write blocked in gateway."
            ),
        )


def try_execute_external_mcp_tool(
    db: Session,
    *,
    principal: Principal,
    tool_name: str,
    args: Any,
    idempotency_key: str,
    ticket_id: str | None = None,
) -> dict[str, Any] | None:
    domain = TOOL_TO_DOMAIN.get(tool_name)
    if domain is None:
        return None
    rec, instance, caps = get_active_connector(
        db,
        tenant_id=principal.tenant_id,
        domain=domain,
    )
    if rec is None or instance is None or rec.provider == "sandbox":
        return None

    try:
        if isinstance(args, CRMCustomerLookupArgs) and domain == "crm":
            cust: CRMCustomerOut | None = instance.get_customer(
                tenant_id=principal.tenant_id,
                customer_id=args.customer_id,
                email=args.email,
            )
            if cust is None:
                raise HTTPException(status_code=404, detail="Customer not found in external CRM")
            if "crm:read_full" in principal.permissions or principal.role == "customer":
                return {
                    "customer_id": cust.customer_id,
                    "full_name": cust.full_name,
                    "email": cust.email,
                    "phone": cust.phone,
                    "account_status": cust.account_status,
                    "tier": cust.tier,
                    "provider": caps.provider,
                }
            return MinimalCustomerView(
                customer_id=cust.customer_id,
                tenant_id=cust.tenant_id,
                account_status=cust.account_status,
                tier=cust.tier,
                email_masked=mask_email(cust.email),
                phone_masked=mask_phone(cust.phone),
                email_verified=bool((cust.verified_contacts or {}).get("email", True)),
                phone_verified=bool((cust.verified_contacts or {}).get("phone", True)),
            ).model_dump()

        if isinstance(args, OMSOrderLookupArgs) and domain == "oms":
            order: OMSOrderOut | None = instance.get_order(
                tenant_id=principal.tenant_id,
                order_id=args.order_id,
            )
            if order is None:
                raise HTTPException(status_code=404, detail="Order not found in external OMS")
            return {
                "order_id": order.order_id,
                "customer_id": order.customer_id,
                "order_status": order.order_status,
                "total_minor": order.total_minor,
                "currency": order.currency,
                "version": order.version,
                "items": [{"sku": i.sku, "quantity": i.quantity} for i in order.items],
                "provider": caps.provider,
            }

        if isinstance(args, OMSUpdateAddressArgs) and domain == "oms":
            updated = instance.update_address(
                tenant_id=principal.tenant_id,
                order_id=args.order_id,
                payload=OMSAddressUpdateRequest(
                    shipping_address=args.new_shipping_address,
                    expected_version=args.expected_version,
                ),
                idempotency_key=idempotency_key,
            )
            return {
                "order_id": updated.order_id,
                "shipping_address": updated.shipping_address,
                "version": updated.version,
                "provider": caps.provider,
            }

        if isinstance(args, OMSCreateReplacementArgs) and domain == "oms":
            rep = instance.create_replacement(
                tenant_id=principal.tenant_id,
                payload=OMSReplacementCreateRequest(
                    order_id=args.order_id,
                    ticket_id=args.ticket_id,
                    customer_id=args.customer_id,
                    sku=args.sku,
                    quantity=args.quantity,
                    reason=args.reason,
                ),
                idempotency_key=idempotency_key,
            )
            return {
                "replacement_id": rep.replacement_id,
                "tracking_id": rep.tracking_id,
                "status": rep.status,
                "provider": caps.provider,
            }

        if isinstance(args, OMSCancelReplacementArgs) and domain == "oms":
            if hasattr(instance, "cancel_replacement"):
                deleted = instance.cancel_replacement(replacement_id=args.replacement_id)
                return {
                    "replacement_id": args.replacement_id,
                    "status": "CANCELLED" if deleted else "UNCHANGED",
                    "provider": caps.provider,
                }

        if isinstance(args, CarrierTrackingLookupArgs) and domain == "carrier":
            shp: CarrierShipmentOut | None = instance.get_tracker(
                tenant_id=principal.tenant_id,
                tracker_id=args.tracking_id or args.order_id or "",
                order_id=args.order_id or "external-order",
            )
            if shp is None:
                raise HTTPException(status_code=404, detail="Shipment tracker not found in EasyPost")
            return {
                "tracking_id": shp.tracking_id,
                "order_id": shp.order_id,
                "shipment_status": shp.shipment_status,
                "last_scan_location": shp.last_scan_location,
                "exception_code": shp.exception_code,
                "event_count": len(shp.events),
                "provider": caps.provider,
            }

        if isinstance(args, CarrierOpenInvestigationArgs) and domain == "carrier":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Connector capability limitation: {caps.provider} cannot submit carrier "
                    "investigations or reverse tracking writes automatically."
                ),
            )

        if isinstance(args, TicketingHistoryLookupArgs) and domain == "ticketing":
            if args.ticket_id:
                tkt: SandboxTicketOut | None = instance.get_ticket(
                    tenant_id=principal.tenant_id,
                    ticket_id=args.ticket_id,
                )
                return {
                    "tickets": (
                        [
                            {
                                "ticket_id": tkt.ticket_id,
                                "status": tkt.status,
                                "priority": tkt.priority,
                                "version": tkt.version,
                            }
                        ]
                        if tkt
                        else []
                    ),
                    "provider": caps.provider,
                }
            page = instance.list_tickets(tenant_id=principal.tenant_id, page_size=10)
            return {
                "tickets": [
                    {
                        "ticket_id": t.ticket_id,
                        "status": t.status,
                        "priority": t.priority,
                        "version": t.version,
                    }
                    for t in page.items
                ],
                "provider": caps.provider,
            }

        if isinstance(args, TicketingUpdateArgs) and domain == "ticketing":
            tkt_out = instance.transition_ticket(
                tenant_id=principal.tenant_id,
                ticket_id=args.ticket_id,
                payload=SandboxTicketTransitionRequest(
                    to_status=args.to_status,  # type: ignore[arg-type]
                    actor=f"mcp:{principal.user_id}",
                    reason=args.reason,
                    expected_version=args.expected_version,
                ),
                idempotency_key=idempotency_key,
            )
            return {
                "ticket_id": tkt_out.ticket_id,
                "status": tkt_out.status,
                "version": tkt_out.version,
                "provider": caps.provider,
            }

        if isinstance(args, PaymentsRefundStatusLookupArgs) and domain == "payments":
            elig = instance.check_refund_eligibility(
                tenant_id=principal.tenant_id,
                order_id=args.order_id,
                payment_intent_id=args.order_id,
            )
            return {
                "order_id": args.order_id,
                "draft_count": db.query(SandboxPaymentRefundDraft)
                .filter(
                    SandboxPaymentRefundDraft.tenant_id == principal.tenant_id,
                    SandboxPaymentRefundDraft.order_id == args.order_id,
                )
                .count(),
                "stripe_eligible": elig.eligible,
                "max_refundable_minor": elig.max_refundable_minor,
                "currency": elig.currency,
                "provider": caps.provider,
            }

        if isinstance(args, PaymentsStageRefundDraftArgs) and domain == "payments":
            draft_out = instance.stage_external_refund_handoff(
                tenant_id=principal.tenant_id,
                payload=PaymentRefundDraftCreateRequest(
                    order_id=args.order_id,
                    invoice_id=args.order_id,
                    ticket_id=args.ticket_id or ticket_id or "EXT-TICKET",
                    customer_id="external-stripe",
                    amount_minor=args.amount_minor,
                    currency=args.currency,  # type: ignore[arg-type]
                    reason=args.reason,
                ),
                idempotency_key=idempotency_key,
                payment_intent_id=args.order_id,
            )
            return {
                "refund_id": draft_out.refund_id,
                "status": draft_out.status,
                "amount_minor": draft_out.amount_minor,
                "currency": draft_out.currency,
                "eligibility_ref": draft_out.eligibility_ref,
                "disbursement_executed": False,
                "provider": caps.provider,
            }
    except ConnectorRateLimitError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc
    except ConnectorAuthError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    except ConnectorCapabilityError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ConnectorError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    return None
