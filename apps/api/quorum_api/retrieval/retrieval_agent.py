from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from quorum_contracts import (
    EvidenceStatus,
    FactRecord,
    FactSource,
    MaterialConflict,
    RetrievalAgentOutput,
    RetrievalAgentRequest,
)
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import utcnow
from quorum_api.intake_db import IntakeTicketRecord
from quorum_api.knowledge.search import hybrid_kb_search
from quorum_api.sandbox_db import (
    SandboxBillingInvoice,
    SandboxCarrierEvent,
    SandboxCarrierShipment,
    SandboxCRMCustomer,
    SandboxOMSOrder,
    SandboxOMSOrderItem,
    SandboxTicket,
)
from quorum_api.security.audit import record_security_event
from quorum_api.security.pii import mask_email, mask_phone, redact_pii_text
from quorum_api.security.rbac import Principal

SOURCE_OF_TRUTH_MATRIX: dict[str, FactSource] = {
    "customer_identity": "crm",
    "verified_contacts": "crm",
    "order_status": "oms",
    "order_line_items": "oms",
    "item_value_minor": "oms",
    "invoice_amount_minor": "billing",
    "payment_status": "billing",
    "shipment_status": "carrier",
    "delivered_at": "carrier",
    "ticket_history": "ticketing",
    "policy_clauses": "knowledge_base",
}


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _freshness_info(now: datetime, source_dt: datetime | None) -> tuple[int, bool]:
    if source_dt is None:
        return 0, False
    age = max(0, int((now - _as_utc(source_dt)).total_seconds()))  # type: ignore[operator]
    return age, age > settings.quorum_fact_freshness_max_seconds


def run_retrieval_agent(
    db: Session,
    *,
    principal: Principal,
    request: RetrievalAgentRequest,
) -> RetrievalAgentOutput:
    """
    Agent 3 (Retrieval): Gather tenant-scoped, provenance-tracked facts from CRM, OMS, Billing,
    Carrier, Ticketing, and active Knowledge Base chunks without reconciling material conflicts
    or inventing missing evidence.
    """
    now = utcnow()
    tenant_id = principal.tenant_id

    if principal.role == "customer":
        if request.customer_id and request.customer_id != principal.customer_id:
            record_security_event(
                db,
                tenant_id=tenant_id,
                actor_user_id=principal.user_id,
                actor_role=principal.role,
                event_type="ACCESS_DENIED",
                resource_type="retrieval_agent",
                resource_id=request.customer_id,
                outcome="DENIED",
                metadata={"reason": "Customer requested cross-customer retrieval"},
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot retrieve another customer's records",
            )

    facts: list[FactRecord] = []
    missing_evidence: list[str] = []
    conflicts: list[MaterialConflict] = []
    summary_notes: list[str] = []

    effective_order_id = request.order_id
    effective_customer_id = principal.customer_id if principal.role == "customer" else request.customer_id

    if request.ticket_id:
        tkt = (
            db.query(IntakeTicketRecord)
            .filter(
                IntakeTicketRecord.tenant_id == tenant_id,
                IntakeTicketRecord.ticket_id == request.ticket_id,
            )
            .first()
        )
        if tkt is None:
            missing_evidence.append(f"ticketing:intake_ticket:{request.ticket_id}")
        else:
            if principal.role == "customer" and tkt.customer_id != principal.customer_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Cannot retrieve another customer's ticket context",
                )
            effective_order_id = effective_order_id or tkt.order_id
            effective_customer_id = effective_customer_id or tkt.customer_id

    # 1. OMS Order + Items
    oms_order: SandboxOMSOrder | None = None
    if effective_order_id:
        oms_order = (
            db.query(SandboxOMSOrder)
            .filter(
                SandboxOMSOrder.tenant_id == tenant_id,
                SandboxOMSOrder.order_id == effective_order_id,
            )
            .first()
        )
        if oms_order is None:
            missing_evidence.append(f"oms:order:{effective_order_id}")
        else:
            if (
                principal.role == "customer"
                and principal.customer_id
                and oms_order.customer_id != principal.customer_id
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Cannot retrieve another customer's order",
                )
            effective_customer_id = effective_customer_id or oms_order.customer_id
            items = (
                db.query(SandboxOMSOrderItem)
                .filter(
                    SandboxOMSOrderItem.tenant_id == tenant_id,
                    SandboxOMSOrderItem.order_id == oms_order.order_id,
                )
                .all()
            )
            fresh_s, stale = _freshness_info(now, oms_order.updated_at)
            days_since_delivery = None
            if oms_order.delivered_at:
                days_since_delivery = max(0, (now - _as_utc(oms_order.delivered_at)).days)  # type: ignore[operator]
            facts.append(
                FactRecord(
                    source="oms",
                    record_id=oms_order.order_id,
                    retrieved_at=now,
                    provenance="authoritative_oms",
                    freshness_seconds=fresh_s,
                    is_stale=stale,
                    source_updated_at=_as_utc(oms_order.updated_at),
                    data={
                        "order_id": oms_order.order_id,
                        "customer_id": oms_order.customer_id,
                        "order_status": oms_order.order_status,
                        "total_minor": oms_order.total_minor,
                        "currency": oms_order.currency,
                        "delivered_at": oms_order.delivered_at.isoformat()
                        if oms_order.delivered_at
                        else None,
                        "days_since_delivery": days_since_delivery,
                        "shipping_address": (
                            oms_order.shipping_address if request.identity_verified else "[REDACTED]"
                        ),
                        "items": [
                            {
                                "sku": it.sku,
                                "product_name": it.product_name,
                                "quantity": it.quantity,
                                "unit_price_minor": it.unit_price_minor,
                            }
                            for it in items
                        ],
                    },
                    untrusted_data=True,
                )
            )
    else:
        summary_notes.append("No order_id provided; skipped order-specific OMS/Billing/Carrier lookups.")

    # 2. Billing Invoice
    billing_inv: SandboxBillingInvoice | None = None
    if effective_order_id:
        billing_inv = (
            db.query(SandboxBillingInvoice)
            .filter(
                SandboxBillingInvoice.tenant_id == tenant_id,
                SandboxBillingInvoice.order_id == effective_order_id,
            )
            .first()
        )
        if billing_inv is None:
            missing_evidence.append(f"billing:invoice:{effective_order_id}")
        else:
            fresh_s, stale = _freshness_info(now, billing_inv.updated_at)
            facts.append(
                FactRecord(
                    source="billing",
                    record_id=billing_inv.invoice_id,
                    retrieved_at=now,
                    provenance="authoritative_billing",
                    freshness_seconds=fresh_s,
                    is_stale=stale,
                    source_updated_at=_as_utc(billing_inv.updated_at),
                    data={
                        "invoice_id": billing_inv.invoice_id,
                        "order_id": billing_inv.order_id,
                        "customer_id": billing_inv.customer_id,
                        "amount_minor": billing_inv.amount_minor,
                        "currency": billing_inv.currency,
                        "payment_status": billing_inv.payment_status,
                        "transaction_ref": billing_inv.transaction_ref,
                    },
                    untrusted_data=True,
                )
            )

    # 3. Carrier Shipment & Events
    shipment: SandboxCarrierShipment | None = None
    if effective_order_id:
        shipment = (
            db.query(SandboxCarrierShipment)
            .filter(
                SandboxCarrierShipment.tenant_id == tenant_id,
                SandboxCarrierShipment.order_id == effective_order_id,
            )
            .first()
        )
        if shipment is None:
            missing_evidence.append(f"carrier:shipment:{effective_order_id}")
        else:
            events = (
                db.query(SandboxCarrierEvent)
                .filter(
                    SandboxCarrierEvent.tenant_id == tenant_id,
                    SandboxCarrierEvent.tracking_id == shipment.tracking_id,
                )
                .order_by(SandboxCarrierEvent.occurred_at.desc())
                .limit(10)
                .all()
            )
            fresh_s, stale = _freshness_info(now, shipment.updated_at)
            facts.append(
                FactRecord(
                    source="carrier",
                    record_id=shipment.tracking_id,
                    retrieved_at=now,
                    provenance="authoritative_carrier",
                    freshness_seconds=fresh_s,
                    is_stale=stale,
                    source_updated_at=_as_utc(shipment.updated_at),
                    data={
                        "tracking_id": shipment.tracking_id,
                        "order_id": shipment.order_id,
                        "carrier_name": shipment.carrier_name,
                        "shipment_status": shipment.shipment_status,
                        "last_scan_location": shipment.last_scan_location,
                        "delivered_at": shipment.delivered_at.isoformat() if shipment.delivered_at else None,
                        "exception_code": shipment.exception_code,
                        "recent_events": [
                            {
                                "status": e.status,
                                "location": e.location,
                                "description": redact_pii_text(e.description),
                                "occurred_at": e.occurred_at.isoformat(),
                            }
                            for e in events
                        ],
                    },
                    untrusted_data=True,
                )
            )

    # 4. CRM Customer Profile (strictly PII-masked unless identity verified & caller authorized)
    pii_masked = not (
        request.identity_verified
        and ("crm:read_full" in principal.permissions or principal.role == "customer")
    )
    if effective_customer_id:
        crm_cust = (
            db.query(SandboxCRMCustomer)
            .filter(
                SandboxCRMCustomer.tenant_id == tenant_id,
                SandboxCRMCustomer.customer_id == effective_customer_id,
            )
            .first()
        )
        if crm_cust is None:
            missing_evidence.append(f"crm:customer:{effective_customer_id}")
        else:
            fresh_s, stale = _freshness_info(now, crm_cust.updated_at)
            crm_data: dict[str, Any] = {
                "customer_id": crm_cust.customer_id,
                "account_status": crm_cust.account_status,
                "tier": crm_cust.tier,
                "has_verified_contacts": bool(crm_cust.verified_contacts),
            }
            if pii_masked:
                crm_data["email_masked"] = mask_email(crm_cust.email)
                crm_data["phone_masked"] = mask_phone(crm_cust.phone)
                crm_data["identity_refs_masked"] = "[MASKED]"
            else:
                crm_data["full_name"] = crm_cust.full_name
                crm_data["email"] = crm_cust.email
                crm_data["phone"] = crm_cust.phone
                crm_data["verified_contacts"] = crm_cust.verified_contacts
                crm_data["identity_refs"] = crm_cust.identity_refs
            facts.append(
                FactRecord(
                    source="crm",
                    record_id=crm_cust.customer_id,
                    retrieved_at=now,
                    provenance="authoritative_crm",
                    freshness_seconds=fresh_s,
                    is_stale=stale,
                    source_updated_at=_as_utc(crm_cust.updated_at),
                    data=crm_data,
                    untrusted_data=True,
                )
            )

            # 5. Ticketing history summary
            sandbox_tkt_count = (
                db.query(SandboxTicket)
                .filter(
                    SandboxTicket.tenant_id == tenant_id,
                    SandboxTicket.customer_id == crm_cust.customer_id,
                )
                .count()
            )
            omni_tkts = (
                db.query(IntakeTicketRecord)
                .filter(
                    IntakeTicketRecord.tenant_id == tenant_id,
                    IntakeTicketRecord.customer_id == crm_cust.customer_id,
                )
                .order_by(IntakeTicketRecord.updated_at.desc())
                .limit(10)
                .all()
            )
            latest_tkt_ts = omni_tkts[0].updated_at if omni_tkts else crm_cust.updated_at
            t_fresh, t_stale = _freshness_info(now, latest_tkt_ts)
            facts.append(
                FactRecord(
                    source="ticketing",
                    record_id=crm_cust.customer_id,
                    retrieved_at=now,
                    provenance="authoritative_ticketing",
                    freshness_seconds=t_fresh,
                    is_stale=t_stale,
                    source_updated_at=_as_utc(latest_tkt_ts),
                    data={
                        "customer_id": crm_cust.customer_id,
                        "sandbox_ticket_count": sandbox_tkt_count,
                        "omnichannel_ticket_count": len(omni_tkts),
                        "recent_ticket_ids": [t.ticket_id for t in omni_tkts],
                    },
                    untrusted_data=True,
                )
            )
    else:
        missing_evidence.append("crm:customer:unspecified")

    # 6. Scoped Knowledge Base Hybrid Search
    kb_query = f"{request.intent_category or ''} {request.query}".strip()
    kb_resp = hybrid_kb_search(
        db,
        tenant_id=tenant_id,
        role=principal.role,
        query=kb_query,
        top_k=request.top_k,
    )
    if not kb_resp.results:
        missing_evidence.append("knowledge_base:no_matching_active_policy")
    else:
        top_cite = kb_resp.results[0]
        facts.append(
            FactRecord(
                source="knowledge_base",
                record_id=top_cite.document_id,
                retrieved_at=now,
                provenance=f"tenant_kb:{kb_resp.embedding_provider}",
                freshness_seconds=0,
                is_stale=False,
                source_updated_at=_as_utc(top_cite.effective_from),
                data={
                    "citation_count": len(kb_resp.results),
                    "clause_ids": [c.clause_id for c in kb_resp.results if c.clause_id],
                    "policy_versions": sorted({c.policy_version for c in kb_resp.results}),
                    "pgvector_active": kb_resp.pgvector_active,
                },
                untrusted_data=True,
            )
        )

    # 7. Material Contradiction Detection (never silently reconcile!)
    if oms_order is not None and billing_inv is not None:
        if oms_order.currency != billing_inv.currency or (
            abs(oms_order.total_minor - billing_inv.amount_minor)
            > settings.quorum_material_conflict_amount_minor
        ):
            conflicts.append(
                MaterialConflict(
                    field="order_amount_minor",
                    source_a="oms",
                    value_a=f"{oms_order.total_minor} {oms_order.currency}",
                    source_b="billing",
                    value_b=f"{billing_inv.amount_minor} {billing_inv.currency}",
                    authoritative_source=SOURCE_OF_TRUTH_MATRIX["invoice_amount_minor"],
                    reason=(
                        "OMS order total_minor and Billing invoice amount_minor diverge beyond "
                        f"{settings.quorum_material_conflict_amount_minor} minor units or currency differs."
                    ),
                )
            )
        if oms_order.customer_id != billing_inv.customer_id:
            conflicts.append(
                MaterialConflict(
                    field="customer_id",
                    source_a="oms",
                    value_a=oms_order.customer_id,
                    source_b="billing",
                    value_b=billing_inv.customer_id,
                    authoritative_source=SOURCE_OF_TRUTH_MATRIX["customer_identity"],
                    reason="OMS order owner customer_id differs from Billing invoice customer_id.",
                )
            )

    if oms_order is not None and shipment is not None:
        if oms_order.order_status == "CANCELLED" and shipment.shipment_status == "DELIVERED":
            conflicts.append(
                MaterialConflict(
                    field="delivery_status",
                    source_a="oms",
                    value_a=oms_order.order_status,
                    source_b="carrier",
                    value_b=shipment.shipment_status,
                    authoritative_source=SOURCE_OF_TRUTH_MATRIX["shipment_status"],
                    reason="OMS reports CANCELLED while Carrier reports DELIVERED.",
                )
            )
        elif oms_order.order_status == "DELIVERED" and shipment.shipment_status in {
            "LABEL_CREATED",
            "LOST_SUSPECTED",
            "RETURNED_TO_SENDER",
        }:
            conflicts.append(
                MaterialConflict(
                    field="delivery_status",
                    source_a="oms",
                    value_a=oms_order.order_status,
                    source_b="carrier",
                    value_b=shipment.shipment_status,
                    authoritative_source=SOURCE_OF_TRUTH_MATRIX["shipment_status"],
                    reason=f"OMS reports DELIVERED while Carrier reports {shipment.shipment_status}.",
                )
            )

    evidence_status: EvidenceStatus
    if conflicts:
        evidence_status = "CONFLICTING"
        summary_notes.append(
            f"Detected {len(conflicts)} material contradiction(s); human escalation required."
        )
    elif missing_evidence:
        evidence_status = "INCOMPLETE"
        summary_notes.append(
            f"Incomplete evidence ({len(missing_evidence)} missing item(s)); no facts fabricated."
        )
    else:
        evidence_status = "COMPLETE"

    return RetrievalAgentOutput(
        tenant_id=tenant_id,
        retrieved_at=now,
        evidence_status=evidence_status,
        identity_verified=request.identity_verified,
        pii_masked=pii_masked,
        facts=facts,
        kb_citations=kb_resp.results,
        conflicts=conflicts,
        missing_evidence=missing_evidence,
        source_of_truth_rules=SOURCE_OF_TRUTH_MATRIX,
        summary_notes=summary_notes,
    )
