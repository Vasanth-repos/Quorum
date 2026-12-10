from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import CaseStateRecord
from app.guardrails.pii import mask_email, mask_phone, redact_customer_dict
from app.services.chaos import chaos_board
from app.services.enterprise import ServiceUnavailableError
from app.services.mcp_gateway import mcp_gateway


def _days_between(iso_dt: str | None) -> int:
    if not iso_dt:
        return 0
    dt = datetime.fromisoformat(iso_dt)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return max(0, (datetime.now(timezone.utc) - dt).days)


def run_retrieval_agent(
    db: Session,
    *,
    case_id: str,
    order_id: str | None,
    sender_email: str | None,
    sender_phone: str | None,
    intent_category: str,
    raw_message: str,
    already_verified: bool = False,
) -> dict[str, Any]:
    """
    Agent 3: Read-only retrieval across CRM, OMS, Billing, Carrier, Ticketing & Hybrid RAG KB.
    Implements OMS 503 circuit-breaker fallback reconstruction + source-of-truth precedence + identity check.
    """
    tool_calls: list[dict[str, Any]] = []
    facts_degraded = False
    order_facts: dict[str, Any] | None = None
    billing_facts: dict[str, Any] | None = None
    carrier_facts: dict[str, Any] | None = None
    customer_facts: dict[str, Any] | None = None
    history: list[dict[str, Any]] = []

    # 1. Fetch OMS order (may trip circuit breaker on OMS 503)
    if order_id:
        try:
            oms_res = mcp_gateway.invoke(
                db,
                agent="retrieval",
                case_id=case_id,
                tool_name="oms_get_order",
                arguments={"order_id": order_id},
            )
            tool_calls.append({"tool_name": "oms_get_order", "status": "ok", "latency_ms": oms_res["latency_ms"], "tier": "T0"})
            order_facts = oms_res["data"]
        except ServiceUnavailableError as exc:
            facts_degraded = True
            tool_calls.append({"tool_name": "oms_get_order", "status": "503_circuit_breaker", "error": str(exc), "tier": "T0"})

        # Always fetch Billing + Carrier for cross-checking and fallback reconstruction
        bill_res = mcp_gateway.invoke(
            db,
            agent="retrieval",
            case_id=case_id,
            tool_name="billing_get_invoice",
            arguments={"order_id": order_id},
        )
        tool_calls.append({"tool_name": "billing_get_invoice", "status": "ok", "latency_ms": bill_res["latency_ms"], "tier": "T0"})
        billing_facts = bill_res["data"]

        car_res = mcp_gateway.invoke(
            db,
            agent="retrieval",
            case_id=case_id,
            tool_name="carrier_get_tracking",
            arguments={"order_id": order_id},
        )
        tool_calls.append({"tool_name": "carrier_get_tracking", "status": "ok", "latency_ms": car_res["latency_ms"], "tier": "T0"})
        carrier_facts = car_res["data"]

        # Reconstruct order from Billing + Carrier if OMS was down
        if order_facts is None and (billing_facts or carrier_facts):
            delivered_at = (carrier_facts or {}).get("delivered_at")
            c_status = (carrier_facts or {}).get("carrier_status", "unknown")
            inferred_order_status = "delivered" if c_status == "delivered" else "in_transit"
            order_facts = {
                "source_system": "Billing+Carrier (reconstructed)",
                "order_id": order_id,
                "customer_id": (billing_facts or {}).get("customer_id"),
                "sku": (billing_facts or {}).get("sku"),
                "product_name": (billing_facts or {}).get("product_name"),
                "item_value": float((billing_facts or {}).get("amount", 0.0)),
                "currency": (billing_facts or {}).get("currency", "INR"),
                "order_status": inferred_order_status,
                "delivered_at": delivered_at,
                "days_since_delivery": _days_between(delivered_at),
                "facts_degraded": True,
            }

    # 2. Fetch CRM customer profile
    target_customer_id = (order_facts or {}).get("customer_id") or (billing_facts or {}).get("customer_id")
    crm_args: dict[str, Any] = {}
    if target_customer_id:
        crm_args["customer_id"] = target_customer_id
    elif sender_email:
        crm_args["email"] = sender_email
    elif sender_phone:
        crm_args["phone"] = sender_phone

    if crm_args:
        crm_res = mcp_gateway.invoke(
            db,
            agent="retrieval",
            case_id=case_id,
            tool_name="crm_get_customer",
            arguments=crm_args,
        )
        tool_calls.append({"tool_name": "crm_get_customer", "status": "ok", "latency_ms": crm_res["latency_ms"], "tier": "T0"})
        customer_facts = crm_res["data"]

    if customer_facts:
        hist_res = mcp_gateway.invoke(
            db,
            agent="retrieval",
            case_id=case_id,
            tool_name="ticketing_get_history",
            arguments={"customer_id": customer_facts["customer_id"]},
        )
        tool_calls.append({"tool_name": "ticketing_get_history", "status": "ok", "latency_ms": hist_res["latency_ms"], "tier": "T0"})
        history = hist_res["data"] or []

    # 3. Hybrid RAG search over Policy KB, FAQs, Product Docs
    kb_query = f"{intent_category} {raw_message[:240]}"
    kb_res = mcp_gateway.invoke(
        db,
        agent="retrieval",
        case_id=case_id,
        tool_name="kb_hybrid_search",
        arguments={"query": kb_query, "top_k": 3},
    )
    tool_calls.append({"tool_name": "kb_hybrid_search", "status": "ok", "latency_ms": kb_res["latency_ms"], "tier": "T0"})
    kb_citations = kb_res["data"] or []

    # 4. Source-of-truth precedence & material conflict detection
    material_conflict = False
    conflict_notes: list[str] = []
    if order_facts and billing_facts and not facts_degraded:
        if abs(float(order_facts.get("item_value", 0)) - float(billing_facts.get("amount", 0))) > 100.0:
            material_conflict = True
            conflict_notes.append("OMS item_value and Billing invoice amount diverge by > ₹100.")
        if order_facts.get("customer_id") != billing_facts.get("customer_id"):
            material_conflict = True
            conflict_notes.append("OMS customer_id and Billing customer_id mismatch.")

    # 5. Identity verification & Chaos Switchboard identity_mismatch simulation
    identity_verified = already_verified
    otp_required = False
    otp_target_masked: str | None = None
    if not already_verified:
        if chaos_board.get_flags().get("identity_mismatch"):
            identity_verified = False
            otp_required = True
        elif customer_facts:
            email_match = bool(sender_email and sender_email.lower().strip() == customer_facts["email"].lower().strip())
            phone_match = bool(sender_phone and sender_phone.strip() == customer_facts["phone"].strip())
            # If sender provided a mismatched email/phone relative to the order's CRM owner -> OTP required
            if (sender_email or sender_phone) and not (email_match or phone_match):
                identity_verified = False
                otp_required = True
            elif email_match or phone_match:
                identity_verified = True
            else:
                # Web form without contact provided -> require OTP to owner on file
                identity_verified = False
                otp_required = True
        else:
            identity_verified = False

    if otp_required and customer_facts:
        otp_target_masked = f"{mask_email(customer_facts['email'])} / {mask_phone(customer_facts['phone'])}"
        cs = db.query(CaseStateRecord).filter(CaseStateRecord.case_id == case_id).first()
        if cs and not cs.otp_code_hash:
            # Deterministic demo OTP '482910' stored hashed on the case state for verifiable testing
            demo_otp = "482910"
            cs.otp_code_hash = hashlib.sha256(demo_otp.encode("utf-8")).hexdigest()
            cs.otp_target_masked = otp_target_masked
            db.flush()

    item_value = float((order_facts or {}).get("item_value", 0.0))
    if chaos_board.get_flags().get("high_value_item") and order_facts:
        item_value = max(item_value, 54990.0)
        order_facts["item_value"] = item_value

    masked_customer = redact_customer_dict(customer_facts, identity_verified) if customer_facts else None

    verified_facts = {
        "order_id": (order_facts or {}).get("order_id") or order_id,
        "customer_id": (customer_facts or {}).get("customer_id"),
        "customer_name": (customer_facts or {}).get("name") if identity_verified else None,
        "customer_view": masked_customer,
        "sku": (order_facts or {}).get("sku"),
        "product_name": (order_facts or {}).get("product_name"),
        "item_value": item_value,
        "amount": item_value,
        "order_status": (order_facts or {}).get("order_status", "unknown"),
        "shipping_address": (order_facts or {}).get("shipping_address") if identity_verified else "[MASKED]",
        "days_since_delivery": (order_facts or {}).get("days_since_delivery", 999),
        "carrier_status": (carrier_facts or {}).get("carrier_status", "unknown"),
        "tracking_id": (carrier_facts or {}).get("tracking_id"),
        "last_scan_location": (carrier_facts or {}).get("last_scan_location"),
        "facts_degraded": facts_degraded,
        "source_systems": (
            ["CRM", "Billing", "Carrier", "Ticketing", "KB"]
            if facts_degraded
            else ["CRM", "OMS", "Billing", "Carrier", "Ticketing", "KB"]
        ),
        "material_conflict": material_conflict,
        "conflict_notes": conflict_notes,
        "identity_verified": identity_verified,
        "prior_ticket_count": len(history),
        "kb_citations": kb_citations,
    }

    return {
        "verified_facts": verified_facts,
        "identity_verified": identity_verified,
        "otp_required": otp_required,
        "otp_challenge_sent": otp_target_masked if otp_required else None,
        "tool_calls": tool_calls,
        "handoff": {
            "agent": "retrieval",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "output": {
                "order_id": verified_facts["order_id"],
                "facts_degraded": facts_degraded,
                "identity_verified": identity_verified,
                "otp_required": otp_required,
                "kb_clauses": [c["clause_id"] for c in kb_citations],
            },
        },
    }
