from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import PendingWriteJob, Ticket
from app.services.enterprise import ServiceUnavailableError, enterprise_services
from app.services.mcp_gateway import mcp_gateway


def capture_before_snapshot(
    db: Session,
    *,
    ticket_id: str,
    order_id: str | None,
    action: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Snapshot current source-system state and define expected post-condition before writing."""
    t = db.query(Ticket).filter(Ticket.ticket_id == ticket_id).first()
    existing_rep = enterprise_services.oms_get_replacement_by_ticket(db, ticket_id=ticket_id)
    existing_ref = enterprise_services.payments_get_refund_by_ticket(db, ticket_id=ticket_id)
    existing_ho = enterprise_services.ticketing_get_handoff_by_ticket(db, ticket_id=ticket_id)

    order_shipping = None
    if order_id:
        try:
            o = enterprise_services.oms_get_order(db, order_id=order_id)
            if o:
                order_shipping = o.get("shipping_address")
        except ServiceUnavailableError:
            order_shipping = "[OMS_UNAVAILABLE_DEGRADED]"

    before = {
        "ticket_status": t.status if t else "UNKNOWN",
        "shipping_address": order_shipping,
        "replacement_exists": existing_rep is not None,
        "refund_draft_exists": existing_ref is not None,
        "handoff_exists": existing_ho is not None,
    }

    if action == "create_replacement_request":
        expected = {"replacement_status": "CREATED", "order_id": order_id, "ticket_id": ticket_id}
    elif action == "stage_refund_draft":
        expected = {"refund_status": "DRAFT", "order_id": order_id, "ticket_id": ticket_id}
    elif action == "update_shipping_address":
        expected = {"shipping_address_changed": True, "order_id": order_id}
    elif action in ("open_department_handoff", "open_ownership_review", "escalate_to_human"):
        expected = {"handoff_status": "OPEN", "ticket_id": ticket_id}
    else:
        expected = {"ticket_verified": True, "ticket_id": ticket_id}

    return before, expected


def run_executor_agent(
    db: Session,
    *,
    case_id: str,
    ticket_id: str,
    verified_facts: dict[str, Any],
    policy_decision: dict[str, Any],
    new_shipping_address: str | None,
    raw_message: str,
    replan_count: int,
    approval_token: str | None,
    approver_1: str | None,
    approver_2: str | None,
) -> dict[str, Any]:
    """Agent 5: Execute approved, allow-listed, idempotent MCP writes."""
    action = policy_decision.get("proposed_action", "")
    tier = policy_decision.get("tier", "T0")
    order_id = verified_facts.get("order_id") or "#0000"
    customer_id = verified_facts.get("customer_id") or "UNKNOWN"
    sku = verified_facts.get("sku") or "UNKNOWN"
    amount = float(verified_facts.get("item_value") or 0.0)
    requires_second = bool(policy_decision.get("requires_second_approver", False))

    tool_calls: list[dict[str, Any]] = []
    action_result: dict[str, Any] = {"action": action}
    pending_recovery = False

    idem_key = f"{case_id}:{action}:r{replan_count}"

    try:
        if action == "create_replacement_request":
            res = mcp_gateway.invoke(
                db,
                agent="executor",
                case_id=case_id,
                tool_name="oms_create_replacement_request",
                arguments={
                    "ticket_id": ticket_id,
                    "order_id": order_id,
                    "customer_id": customer_id,
                    "sku": sku,
                    "reason": f"Policy {policy_decision.get('clause_id')} verified replacement",
                },
                idempotency_key=idem_key,
                require_t2_token=(tier == "T2"),
                approval_token=approval_token,
                token_amount=amount,
                policy_action_name="create_replacement_request",
            )
            tool_calls.append({
                "tool_name": "oms_create_replacement_request",
                "tier": res["tier"],
                "idempotency_key": idem_key,
                "latency_ms": res["latency_ms"],
                "status": "ok",
            })
            action_result.update(res["data"])

        elif action == "stage_refund_draft":
            res = mcp_gateway.invoke(
                db,
                agent="executor",
                case_id=case_id,
                tool_name="payments_stage_refund_draft",
                arguments={
                    "ticket_id": ticket_id,
                    "order_id": order_id,
                    "customer_id": customer_id,
                    "amount": amount,
                    "reason": f"Policy {policy_decision.get('clause_id')} refund draft",
                    "approver_1": approver_1 or "supervisor-1",
                    "approver_2": approver_2,
                    "requires_second_approver": requires_second,
                },
                idempotency_key=idem_key,
                require_t2_token=True,
                approval_token=approval_token,
                token_amount=amount,
                policy_action_name="stage_refund_draft",
            )
            tool_calls.append({
                "tool_name": "payments_stage_refund_draft",
                "tier": "T2",
                "idempotency_key": idem_key,
                "attempts": res.get("attempts", 1),
                "latency_ms": res["latency_ms"],
                "status": "ok",
            })
            action_result.update(res["data"])

        elif action == "update_shipping_address":
            target_addr = new_shipping_address or "21, MG Road, Indiranagar, Bengaluru 560001"
            res = mcp_gateway.invoke(
                db,
                agent="executor",
                case_id=case_id,
                tool_name="oms_update_shipping_address",
                arguments={"order_id": order_id, "new_address": target_addr},
                idempotency_key=idem_key,
            )
            tool_calls.append({
                "tool_name": "oms_update_shipping_address",
                "tier": "T1",
                "idempotency_key": idem_key,
                "latency_ms": res["latency_ms"],
                "status": "ok",
            })
            action_result["updated_address"] = res["data"]["shipping_address"]

        elif action in ("open_department_handoff", "open_ownership_review", "escalate_to_human"):
            dept = policy_decision.get("handoff_department") or (
                "Account Security Review" if action == "open_ownership_review" else "Tier-2 Support"
            )
            sla = int(policy_decision.get("sla_hours") or 12)
            res = mcp_gateway.invoke(
                db,
                agent="executor",
                case_id=case_id,
                tool_name="ticketing_open_department_handoff",
                arguments={
                    "ticket_id": ticket_id,
                    "department": dept,
                    "sla_hours": sla,
                    "summary": f"Action '{action}' under {policy_decision.get('clause_id')}: {raw_message[:200]}",
                    "evidence_pack": {
                        "order_id": order_id,
                        "facts_degraded": verified_facts.get("facts_degraded", False),
                        "risk_flags": policy_decision.get("risk_flags", []),
                        "clause_id": policy_decision.get("clause_id"),
                    },
                },
                idempotency_key=idem_key,
                require_t2_token=(action == "open_ownership_review"),
                approval_token=approval_token if action == "open_ownership_review" else None,
                token_amount=0.0,
                policy_action_name=action,
            )
            tool_calls.append({
                "tool_name": "ticketing_open_department_handoff",
                "tier": res["tier"],
                "idempotency_key": idem_key,
                "latency_ms": res["latency_ms"],
                "status": "ok",
            })
            action_result.update(res["data"])

        else:
            # T0 read-only resolution / ineligibility communication
            res = mcp_gateway.invoke(
                db,
                agent="executor",
                case_id=case_id,
                tool_name="ticketing_update_ticket",
                arguments={"ticket_id": ticket_id, "status": "VERIFYING"},
                idempotency_key=f"{case_id}:t0_update:r{replan_count}",
            )
            tool_calls.append({
                "tool_name": "ticketing_update_ticket",
                "tier": "T0",
                "idempotency_key": f"{case_id}:t0_update:r{replan_count}",
                "latency_ms": res["latency_ms"],
                "status": "ok",
            })

    except ServiceUnavailableError:
        pending_recovery = True
        job = PendingWriteJob(
            job_id=f"JOB-{uuid.uuid4().hex[:6].upper()}",
            case_id=case_id,
            tool_name="oms_update_shipping_address" if action == "update_shipping_address" else action,
            arguments_json={"order_id": order_id, "new_shipping_address": new_shipping_address},
            idempotency_key=idem_key,
            approval_token=approval_token,
            status="QUEUED",
        )
        db.add(job)
        db.flush()
        action_result["pending_job_id"] = job.job_id

    return {
        "action_result": action_result,
        "pending_recovery": pending_recovery,
        "tool_calls": tool_calls,
        "handoff": {
            "agent": "executor",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "output": {
                "action": action,
                "pending_recovery": pending_recovery,
                "idempotency_key": idem_key,
                "result_keys": sorted(action_result.keys()),
            },
        },
    }
