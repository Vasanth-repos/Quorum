from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import Ticket
from app.services.audit import append_audit_entry, write_resolution_proof_receipt
from app.services.enterprise import ServiceUnavailableError
from app.services.mcp_gateway import mcp_gateway


def run_verifier_agent(
    db: Session,
    *,
    case_id: str,
    ticket_id: str,
    channel: str,
    raw_message: str,
    verified_facts: dict[str, Any],
    policy_decision: dict[str, Any],
    before_snapshot: dict[str, Any],
    expected_post_condition: dict[str, Any],
    action_result: dict[str, Any],
    agent_handoffs: list[dict[str, Any]],
    prior_tool_calls: list[dict[str, Any]],
    approver_1: str | None,
    approver_2: str | None,
) -> dict[str, Any]:
    """
    Agent 6: Independent Verifier.
    Reads back the after-state from the source system (never trusts HTTP 200 alone),
    computes the before -> after diff, checks expected post-condition,
    and writes the tamper-evident Resolution Proof Receipt.
    """
    action = policy_decision.get("proposed_action", "")
    order_id = verified_facts.get("order_id")
    tool_calls: list[dict[str, Any]] = []
    after_snapshot: dict[str, Any] = {}
    matched = False
    mismatch_reason: str | None = None

    if action == "create_replacement_request":
        res = mcp_gateway.invoke(
            db,
            agent="verifier",
            case_id=case_id,
            tool_name="oms_get_replacement_by_ticket",
            arguments={"ticket_id": ticket_id},
        )
        tool_calls.append({"tool_name": "oms_get_replacement_by_ticket", "tier": "T0", "latency_ms": res["latency_ms"], "status": "ok"})
        rep = res["data"]
        after_snapshot = {
            "replacement_exists": rep is not None,
            "replacement_id": rep.get("replacement_id") if rep else None,
            "replacement_status": rep.get("status") if rep else None,
            "order_id": rep.get("order_id") if rep else None,
            "tracking_id": rep.get("tracking_id") if rep else None,
        }
        matched = bool(
            rep
            and rep.get("status") == expected_post_condition.get("replacement_status")
            and rep.get("order_id") == expected_post_condition.get("order_id")
        )
        if not matched:
            mismatch_reason = "Replacement record missing or status mismatch in source OMS."

    elif action == "stage_refund_draft":
        res = mcp_gateway.invoke(
            db,
            agent="verifier",
            case_id=case_id,
            tool_name="payments_get_refund_by_ticket",
            arguments={"ticket_id": ticket_id},
        )
        tool_calls.append({"tool_name": "payments_get_refund_by_ticket", "tier": "T0", "latency_ms": res["latency_ms"], "status": "ok"})
        ref = res["data"]
        after_snapshot = {
            "refund_draft_exists": ref is not None,
            "refund_id": ref.get("refund_id") if ref else None,
            "refund_status": ref.get("status") if ref else None,
            "amount": ref.get("amount") if ref else None,
        }
        matched = bool(
            ref
            and ref.get("status") == expected_post_condition.get("refund_status")
            and ref.get("order_id") == expected_post_condition.get("order_id")
        )
        if not matched:
            mismatch_reason = "Refund draft missing or status mismatch in Payments service."

    elif action == "update_shipping_address":
        try:
            res = mcp_gateway.invoke(
                db,
                agent="verifier",
                case_id=case_id,
                tool_name="oms_get_order",
                arguments={"order_id": order_id or "#0000"},
            )
            tool_calls.append({"tool_name": "oms_get_order", "tier": "T0", "latency_ms": res["latency_ms"], "status": "ok"})
            ord_data = res["data"] or {}
            after_snapshot = {
                "shipping_address": ord_data.get("shipping_address"),
                "order_status": ord_data.get("order_status"),
            }
            matched = bool(
                ord_data.get("shipping_address")
                and ord_data.get("shipping_address") != before_snapshot.get("shipping_address")
            )
            if not matched:
                mismatch_reason = "Shipping address unchanged in source OMS after write."
        except ServiceUnavailableError as exc:
            matched = False
            mismatch_reason = f"Could not verify OMS read-back: {exc}"

    elif action in ("open_department_handoff", "open_ownership_review", "escalate_to_human"):
        res = mcp_gateway.invoke(
            db,
            agent="verifier",
            case_id=case_id,
            tool_name="ticketing_get_handoff_by_ticket",
            arguments={"ticket_id": ticket_id},
        )
        tool_calls.append({"tool_name": "ticketing_get_handoff_by_ticket", "tier": "T0", "latency_ms": res["latency_ms"], "status": "ok"})
        ho = res["data"]
        after_snapshot = {
            "handoff_exists": ho is not None,
            "handoff_id": ho.get("handoff_id") if ho else None,
            "department": ho.get("department") if ho else None,
            "handoff_status": ho.get("status") if ho else None,
        }
        matched = bool(ho and ho.get("status") == "OPEN")
        if not matched:
            mismatch_reason = "Department hand-off sub-ticket not found in Ticketing service."

    else:
        after_snapshot = {
            "ticket_verified": True,
            "policy_outcome": policy_decision.get("outcome"),
        }
        matched = True

    state_diff: dict[str, Any] = {}
    all_keys = sorted(set(before_snapshot.keys()) | set(after_snapshot.keys()))
    for k in all_keys:
        b_val = before_snapshot.get(k)
        a_val = after_snapshot.get(k)
        if b_val != a_val:
            state_diff[k] = {"before": b_val, "after": a_val}

    append_audit_entry(
        db,
        case_id=case_id,
        entry_type="STATE_DIFF",
        payload={
            "matched": matched,
            "mismatch_reason": mismatch_reason,
            "before": before_snapshot,
            "after": after_snapshot,
            "diff": state_diff,
        },
    )

    receipt_id: str | None = None
    audit_head_hash: str | None = None
    if matched:
        t = db.query(Ticket).filter(Ticket.ticket_id == ticket_id).first()
        linked_channels = t.linked_channels if t else [channel]
        all_handoffs = agent_handoffs + [
            {
                "agent": "verifier",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "output": {"matched": True, "diff_keys": list(state_diff.keys())},
            }
        ]
        all_tools = prior_tool_calls + tool_calls
        approval_info = None
        if approver_1 or policy_decision.get("tier") == "T2":
            approval_info = {
                "tier": policy_decision.get("tier"),
                "approver_1": approver_1,
                "approver_2": approver_2,
                "requires_second_approver": policy_decision.get("requires_second_approver", False),
            }
        receipt = write_resolution_proof_receipt(
            db,
            case_id=case_id,
            ticket_id=ticket_id,
            request_summary={
                "ticket_id": ticket_id,
                "linked_channels": linked_channels,
                "initial_message": raw_message[:500],
            },
            verified_facts=verified_facts,
            policy_decision=policy_decision,
            agent_handoffs=all_handoffs,
            approval=approval_info,
            tool_calls=all_tools,
            state_diff=state_diff,
        )
        receipt_id = receipt.receipt_id
        audit_head_hash = receipt.audit_entry_hash

    return {
        "after_snapshot": after_snapshot,
        "state_diff": state_diff,
        "verification_passed": matched,
        "mismatch_reason": mismatch_reason,
        "receipt_id": receipt_id,
        "audit_head_hash": audit_head_hash,
        "tool_calls": tool_calls,
        "handoff": {
            "agent": "verifier",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "output": {
                "verification_passed": matched,
                "receipt_id": receipt_id,
                "state_diff": state_diff,
            },
        },
    }
