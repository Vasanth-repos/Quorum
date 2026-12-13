from __future__ import annotations

import hashlib
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy.orm import Session

from app.agents.classifier import run_classifier_agent
from app.agents.executor import capture_before_snapshot, run_executor_agent
from app.agents.intake import (
    extract_entities,
    find_duplicate_candidate,
    resolve_customer_identity_hint,
)
from app.agents.policy_verifier import run_policy_verifier_agent
from app.agents.retrieval import run_retrieval_agent
from app.agents.state import QuorumState
from app.agents.verifier import run_verifier_agent
from app.agents.communicator import run_communicator_agent
from app.api.websocket import broadcaster
from app.config import settings
from app.db.models import ApprovalRequest, CaseStateRecord, PendingWriteJob, Ticket
from app.db.session import session_scope
from app.guardrails.schemas import InboundMessageRequest
from app.services.audit import append_audit_entry
from app.services.llm import llm_gateway
from app.services.locks import case_locks
from app.services.metrics import CASES_PROCESSED


def _emit_node_event(case_id: str, node: str, status: str, detail: dict[str, Any] | None = None) -> None:
    broadcaster.emit_sync(
        "agent_node",
        {
            "case_id": case_id,
            "node": node,
            "status": status,
            "detail": detail or {},
        },
    )


def _persist_snapshot(db: Session, case_id: str, updates: dict[str, Any]) -> None:
    cs = db.query(CaseStateRecord).filter(CaseStateRecord.case_id == case_id).first()
    if cs:
        snap = dict(cs.state_snapshot or {})
        snap.update(updates)
        cs.state_snapshot = snap
        if "active_node" in updates:
            cs.active_node = updates["active_node"]
        if "status" in updates:
            cs.status = updates["status"]
        if "plan" in updates:
            cs.plan = updates["plan"]
        db.flush()


# --- LangGraph Nodes ---

def node_intake(state: QuorumState) -> dict[str, Any]:
    case_id = state["case_id"]
    _emit_node_event(case_id, "intake", "running")
    normalized = state.get("normalized", {})
    handoff = {
        "agent": "intake",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "output": {
            "channel": state["channel"],
            "order_id": normalized.get("order_id"),
            "missing_fields": state.get("missing_fields", []),
        },
    }
    handoffs = list(state.get("agent_handoffs", [])) + [handoff]
    with session_scope() as db:
        _persist_snapshot(db, case_id, {"active_node": "intake", "normalized": normalized})
    _emit_node_event(case_id, "intake", "completed", handoff["output"])
    return {"agent_handoffs": handoffs}


def node_classifier(state: QuorumState) -> dict[str, Any]:
    case_id = state["case_id"]
    _emit_node_event(case_id, "classifier", "running")
    with session_scope() as db:
        res = run_classifier_agent(
            db,
            case_id=case_id,
            ticket_id=state["ticket_id"],
            subject=state["subject"],
            raw_message=state["raw_message"],
            attachments=state.get("attachments", []),
        )
        cls = res["classification"]
        missing = list(state.get("missing_fields", []))
        needs_order = cls["intent_category"] in (
            "damaged_or_wrong_item",
            "order_tracking",
            "refund_request",
            "profile_or_address_update",
        )
        if needs_order and not state.get("normalized", {}).get("order_id") and "order_id" not in missing:
            missing.append("order_id")
        if not needs_order and "order_id" in missing:
            missing.remove("order_id")

        safety_escalate = bool(res["prompt_injection_detected"] or res["safety_or_legal_flag"])
        if safety_escalate and "order_id" in missing:
            missing.remove("order_id")

        plan = llm_gateway.build_plan(
            intent_category=cls["intent_category"],
            missing_fields=missing,
            safety_escalate=safety_escalate,
        )
        _persist_snapshot(db, case_id, {"active_node": "classifier", "classification": cls, "plan": plan})

    handoffs = list(state.get("agent_handoffs", [])) + [res["handoff"]]
    _emit_node_event(case_id, "classifier", "completed", {"classification": cls, "plan": plan})
    return {
        "classification": cls,
        "prompt_injection_detected": res["prompt_injection_detected"],
        "missing_fields": missing,
        "plan": plan,
        "agent_handoffs": handoffs,
    }


def node_ask_missing_info(state: QuorumState) -> dict[str, Any]:
    case_id = state["case_id"]
    question = "Could you please share your order ID (for example #8841) so I can look up your order and verify policy eligibility?"
    _emit_node_event(case_id, "orchestrator", "awaiting_customer", {"question": question})
    with session_scope() as db:
        run_communicator_agent(
            db,
            case_id=case_id,
            ticket_id=state["ticket_id"],
            channel=state["channel"],
            status="AWAITING_CUSTOMER",
            verified_facts={"order_id": None, "customer_name": ""},
            policy_decision=None,
            action_result=None,
            state_diff=None,
            pending_question=question,
            otp_challenge_sent=None,
            identity_verified=False,
        )
        _persist_snapshot(db, case_id, {"active_node": "orchestrator", "status": "AWAITING_CUSTOMER"})

    resume_payload = interrupt({"type": "missing_info", "case_id": case_id, "question": question})
    new_order_id = (resume_payload or {}).get("order_id")
    normalized = dict(state.get("normalized", {}))
    if new_order_id:
        normalized["order_id"] = new_order_id if str(new_order_id).startswith("#") else f"#{str(new_order_id).lstrip('#')}"
    return {
        "normalized": normalized,
        "missing_fields": [],
        "pending_question": None,
        "status": "INVESTIGATING",
    }


def node_retrieval(state: QuorumState) -> dict[str, Any]:
    case_id = state["case_id"]
    _emit_node_event(case_id, "retrieval", "running")
    normalized = state.get("normalized", {})
    cls = state.get("classification", {})
    with session_scope() as db:
        res = run_retrieval_agent(
            db,
            case_id=case_id,
            order_id=normalized.get("order_id"),
            sender_email=normalized.get("email") or state.get("sender_email"),
            sender_phone=normalized.get("phone") or state.get("sender_phone"),
            intent_category=cls.get("intent_category", "general_inquiry"),
            raw_message=state["raw_message"],
            already_verified=bool(state.get("otp_verified", False)),
        )
        t = db.query(Ticket).filter(Ticket.ticket_id == state["ticket_id"]).first()
        if t and res["verified_facts"].get("customer_id"):
            t.customer_id = res["verified_facts"]["customer_id"]
        _persist_snapshot(db, case_id, {"active_node": "retrieval", "verified_facts": res["verified_facts"]})

    handoffs = list(state.get("agent_handoffs", [])) + [res["handoff"]]
    tools = list(state.get("tool_calls", [])) + res["tool_calls"]
    _emit_node_event(case_id, "retrieval", "completed", res["handoff"]["output"])
    return {
        "verified_facts": res["verified_facts"],
        "identity_verified": res["identity_verified"],
        "otp_required": res["otp_required"],
        "otp_challenge_sent": res["otp_challenge_sent"],
        "agent_handoffs": handoffs,
        "tool_calls": tools,
    }


def node_otp_challenge(state: QuorumState) -> dict[str, Any]:
    case_id = state["case_id"]
    _emit_node_event(case_id, "policy_verifier", "awaiting_otp", {"target": state.get("otp_challenge_sent")})
    with session_scope() as db:
        run_communicator_agent(
            db,
            case_id=case_id,
            ticket_id=state["ticket_id"],
            channel=state["channel"],
            status="AWAITING_CUSTOMER",
            verified_facts=state.get("verified_facts", {}),
            policy_decision=None,
            action_result=None,
            state_diff=None,
            pending_question=None,
            otp_challenge_sent=state.get("otp_challenge_sent") or "registered contact on file",
            identity_verified=False,
        )
        _persist_snapshot(db, case_id, {"active_node": "policy_verifier", "status": "AWAITING_CUSTOMER"})

    resume_payload = interrupt({
        "type": "otp_challenge",
        "case_id": case_id,
        "target": state.get("otp_challenge_sent"),
    })
    if (resume_payload or {}).get("fraud_flagged"):
        return {
            "fraud_flagged": True,
            "otp_verified": False,
            "identity_verified": False,
            "status": "ESCALATED",
        }
    return {
        "otp_verified": True,
        "otp_required": False,
        "identity_verified": True,
        "status": "INVESTIGATING",
    }


def node_fraud_escalate(state: QuorumState) -> dict[str, Any]:
    case_id = state["case_id"]
    _emit_node_event(case_id, "executor", "running")
    with session_scope() as db:
        before, expected = capture_before_snapshot(
            db,
            ticket_id=state["ticket_id"],
            order_id=state.get("verified_facts", {}).get("order_id"),
            action="escalate_to_human",
        )
        fake_decision = {
            "outcome": "needs_human",
            "tier": "T2",
            "rule_id": "identity-otp-3-failures",
            "clause_id": "§6.4",
            "policy_version": "2026.12-demo",
            "proposed_action": "open_department_handoff",
            "handoff_department": "Human Fraud Review",
            "sla_hours": 1,
            "risk_flags": ["identity_unverified", "otp_failed_3x", "fraud_flag"],
        }
        exec_res = run_executor_agent(
            db,
            case_id=case_id,
            ticket_id=state["ticket_id"],
            verified_facts=state.get("verified_facts", {}),
            policy_decision=fake_decision,
            new_shipping_address=None,
            raw_message="3 failed OTP attempts; flagged for human fraud review.",
            replan_count=0,
            approval_token=None,
            approver_1=None,
            approver_2=None,
        )
        ver_res = run_verifier_agent(
            db,
            case_id=case_id,
            ticket_id=state["ticket_id"],
            channel=state["channel"],
            raw_message=state["raw_message"],
            verified_facts=state.get("verified_facts", {}),
            policy_decision=fake_decision,
            before_snapshot=before,
            expected_post_condition=expected,
            action_result=exec_res["action_result"],
            agent_handoffs=list(state.get("agent_handoffs", [])) + [exec_res["handoff"]],
            prior_tool_calls=list(state.get("tool_calls", [])) + exec_res["tool_calls"],
            approver_1=None,
            approver_2=None,
        )
        _persist_snapshot(db, case_id, {"active_node": "verifier", "status": "ESCALATED"})

    return {
        "policy_decision": fake_decision,
        "action_result": exec_res["action_result"],
        "after_snapshot": ver_res["after_snapshot"],
        "state_diff": ver_res["state_diff"],
        "verification_passed": ver_res["verification_passed"],
        "receipt_id": ver_res["receipt_id"],
        "audit_head_hash": ver_res["audit_head_hash"],
        "status": "ESCALATED",
    }


def node_policy_verifier(state: QuorumState) -> dict[str, Any]:
    case_id = state["case_id"]
    _emit_node_event(case_id, "policy_verifier", "running")
    cls = state.get("classification", {})
    facts = dict(state.get("verified_facts", {}))
    if state.get("otp_verified"):
        facts["identity_verified"] = True

    with session_scope() as db:
        res = run_policy_verifier_agent(
            db,
            case_id=case_id,
            intent_category=cls.get("intent_category", "general_inquiry"),
            verified_facts=facts,
            prompt_injection_detected=bool(state.get("prompt_injection_detected", False)),
            safety_or_legal_flag=bool(cls.get("safety_or_legal_flag", False)),
            hardware_fault=bool(cls.get("hardware_fault", False)),
        )
        _persist_snapshot(db, case_id, {"active_node": "policy_verifier", "policy_decision": res["policy_decision"]})

    handoffs = list(state.get("agent_handoffs", [])) + [res["handoff"]]
    _emit_node_event(case_id, "policy_verifier", "completed", res["handoff"]["output"])
    return {
        "policy_decision": res["policy_decision"],
        "agent_handoffs": handoffs,
    }


def node_await_t2_approval(state: QuorumState) -> dict[str, Any]:
    case_id = state["case_id"]
    pd = state["policy_decision"]
    facts = state.get("verified_facts", {})
    action = pd["proposed_action"]
    amount = float(facts.get("item_value") or 0.0)
    approval_id = f"APR-{uuid.uuid4().hex[:6].upper()}"

    with session_scope() as db:
        before, expected = capture_before_snapshot(
            db,
            ticket_id=state["ticket_id"],
            order_id=facts.get("order_id"),
            action=action,
        )
        req_row = ApprovalRequest(
            approval_id=approval_id,
            case_id=case_id,
            ticket_id=state["ticket_id"],
            action=action,
            tier="T2",
            amount=amount,
            clause_id=pd["clause_id"],
            policy_version=pd["policy_version"],
            risk_flags=pd.get("risk_flags", []),
            before_state=before,
            expected_after_state=expected,
            proposed_payload={
                "order_id": facts.get("order_id"),
                "product_name": facts.get("product_name"),
                "sku": facts.get("sku"),
                "amount": amount,
                "facts_degraded": facts.get("facts_degraded", False),
            },
            requires_second_approver=bool(pd.get("requires_second_approver", False)),
            status="PENDING",
        )
        db.add(req_row)
        t = db.query(Ticket).filter(Ticket.ticket_id == state["ticket_id"]).first()
        if t:
            t.status = "AWAITING_APPROVAL"
        _persist_snapshot(
            db,
            case_id,
            {
                "active_node": "human_approval",
                "status": "AWAITING_APPROVAL",
                "approval_id": approval_id,
                "before_snapshot": before,
                "expected_post_condition": expected,
            },
        )

    _emit_node_event(case_id, "human_approval", "waiting", {"approval_id": approval_id, "action": action, "amount": amount})

    resume_payload = interrupt({
        "type": "t2_approval",
        "case_id": case_id,
        "approval_id": approval_id,
        "action": action,
        "amount": amount,
        "requires_second_approver": bool(pd.get("requires_second_approver", False)),
    })

    decision = (resume_payload or {}).get("decision", "reject")
    _emit_node_event(case_id, "human_approval", "completed", {"decision": decision, "approval_id": approval_id})
    return {
        "approval_id": approval_id,
        "approval_decision": decision,
        "approval_token": (resume_payload or {}).get("approval_token"),
        "approver_1": (resume_payload or {}).get("approver_1"),
        "approver_2": (resume_payload or {}).get("approver_2"),
        "before_snapshot": before,
        "expected_post_condition": expected,
        "status": "EXECUTING" if decision == "approve" else "ESCALATED",
    }


def node_executor(state: QuorumState) -> dict[str, Any]:
    case_id = state["case_id"]
    _emit_node_event(case_id, "executor", "running")
    pd = state["policy_decision"]
    facts = state.get("verified_facts", {})
    replan_count = int(state.get("replan_count", 0))

    with session_scope() as db:
        before = state.get("before_snapshot")
        expected = state.get("expected_post_condition")
        if not before or not expected:
            before, expected = capture_before_snapshot(
                db,
                ticket_id=state["ticket_id"],
                order_id=facts.get("order_id"),
                action=pd["proposed_action"],
            )
        res = run_executor_agent(
            db,
            case_id=case_id,
            ticket_id=state["ticket_id"],
            verified_facts=facts,
            policy_decision=pd,
            new_shipping_address=state.get("new_shipping_address"),
            raw_message=state["raw_message"],
            replan_count=replan_count,
            approval_token=state.get("approval_token"),
            approver_1=state.get("approver_1"),
            approver_2=state.get("approver_2"),
        )
        _persist_snapshot(
            db,
            case_id,
            {
                "active_node": "executor",
                "before_snapshot": before,
                "expected_post_condition": expected,
                "action_result": res["action_result"],
            },
        )

    handoffs = list(state.get("agent_handoffs", [])) + [res["handoff"]]
    tools = list(state.get("tool_calls", [])) + res["tool_calls"]
    next_status = "PENDING_SYSTEM_RECOVERY" if res["pending_recovery"] else "VERIFYING"
    _emit_node_event(case_id, "executor", "completed", res["handoff"]["output"])
    return {
        "before_snapshot": before,
        "expected_post_condition": expected,
        "action_result": res["action_result"],
        "agent_handoffs": handoffs,
        "tool_calls": tools,
        "status": next_status,
    }


def node_verifier(state: QuorumState) -> dict[str, Any]:
    case_id = state["case_id"]
    _emit_node_event(case_id, "verifier", "running")
    pd = state["policy_decision"]

    with session_scope() as db:
        res = run_verifier_agent(
            db,
            case_id=case_id,
            ticket_id=state["ticket_id"],
            channel=state["channel"],
            raw_message=state["raw_message"],
            verified_facts=state.get("verified_facts", {}),
            policy_decision=pd,
            before_snapshot=state.get("before_snapshot", {}),
            expected_post_condition=state.get("expected_post_condition", {}),
            action_result=state.get("action_result", {}),
            agent_handoffs=list(state.get("agent_handoffs", [])),
            prior_tool_calls=list(state.get("tool_calls", [])),
            approver_1=state.get("approver_1"),
            approver_2=state.get("approver_2"),
        )
        is_escalation = pd.get("outcome") == "needs_human" or pd.get("proposed_action") in (
            "escalate_to_human",
            "open_ownership_review",
        )
        final_status = "ESCALATED" if is_escalation else "RESOLVED"
        if not res["verification_passed"]:
            final_status = "REPLANNING"
        _persist_snapshot(
            db,
            case_id,
            {
                "active_node": "verifier",
                "status": final_status,
                "state_diff": res["state_diff"],
                "receipt_id": res["receipt_id"],
            },
        )

    handoffs = list(state.get("agent_handoffs", [])) + [res["handoff"]]
    tools = list(state.get("tool_calls", [])) + res["tool_calls"]
    _emit_node_event(case_id, "verifier", "completed", res["handoff"]["output"])
    return {
        "after_snapshot": res["after_snapshot"],
        "state_diff": res["state_diff"],
        "verification_passed": res["verification_passed"],
        "receipt_id": res["receipt_id"],
        "audit_head_hash": res["audit_head_hash"],
        "agent_handoffs": handoffs,
        "tool_calls": tools,
        "status": final_status,
    }


def node_replan(state: QuorumState) -> dict[str, Any]:
    case_id = state["case_id"]
    count = int(state.get("replan_count", 0)) + 1
    _emit_node_event(case_id, "orchestrator", "replanning", {"attempt": count})
    return {"replan_count": count, "status": "INVESTIGATING"}


def node_replan_escalate(state: QuorumState) -> dict[str, Any]:
    case_id = state["case_id"]
    _emit_node_event(case_id, "orchestrator", "replan_exhausted")
    return {"status": "ESCALATED"}


def node_communicator(state: QuorumState) -> dict[str, Any]:
    case_id = state["case_id"]
    _emit_node_event(case_id, "communicator", "running")
    final_status = state.get("status", "RESOLVED")
    if final_status not in ("RESOLVED", "ESCALATED", "PENDING_SYSTEM_RECOVERY"):
        final_status = "RESOLVED"

    with session_scope() as db:
        res = run_communicator_agent(
            db,
            case_id=case_id,
            ticket_id=state["ticket_id"],
            channel=state["channel"],
            status=final_status,
            verified_facts=state.get("verified_facts", {}),
            policy_decision=state.get("policy_decision"),
            action_result=state.get("action_result"),
            state_diff=state.get("state_diff"),
            pending_question=None,
            otp_challenge_sent=None,
            identity_verified=bool(state.get("identity_verified", False)),
        )
        _persist_snapshot(
            db,
            case_id,
            {
                "active_node": "communicator",
                "status": final_status,
                "customer_reply": res["customer_reply"],
                "agent_handoffs": list(state.get("agent_handoffs", [])) + [res["handoff"]],
                "tool_calls": list(state.get("tool_calls", [])),
            },
        )
        CASES_PROCESSED.labels(outcome=final_status).inc()

    handoffs = list(state.get("agent_handoffs", [])) + [res["handoff"]]
    _emit_node_event(case_id, "communicator", "completed", {"status": final_status, "receipt_id": state.get("receipt_id")})
    broadcaster.emit_sync("case_updated", {"case_id": case_id, "status": final_status, "receipt_id": state.get("receipt_id")})
    return {
        "customer_reply": res["customer_reply"],
        "status": final_status,
        "agent_handoffs": handoffs,
    }


# --- Conditional Edges ---

def route_after_classifier(state: QuorumState) -> str:
    cls = state.get("classification", {})
    if state.get("prompt_injection_detected") or cls.get("safety_or_legal_flag"):
        return "policy_verifier"
    if state.get("missing_fields"):
        return "ask_missing_info"
    return "retrieval"


def route_after_retrieval(state: QuorumState) -> str:
    if state.get("otp_required") and not state.get("otp_verified"):
        return "otp_challenge"
    return "policy_verifier"


def route_after_otp(state: QuorumState) -> str:
    if state.get("fraud_flagged"):
        return "fraud_escalate"
    return "retrieval"


def route_after_policy(state: QuorumState) -> str:
    pd = state.get("policy_decision", {})
    if pd.get("outcome") == "eligible" and pd.get("tier") == "T2":
        return "await_t2_approval"
    return "executor"


def route_after_approval(state: QuorumState) -> str:
    if state.get("approval_decision") == "approve":
        return "executor"
    return "communicator"


def route_after_executor(state: QuorumState) -> str:
    if state.get("status") == "PENDING_SYSTEM_RECOVERY":
        return "communicator"
    return "verifier"


def route_after_verifier(state: QuorumState) -> str:
    if state.get("verification_passed"):
        return "communicator"
    if int(state.get("replan_count", 0)) < 2:
        return "replan"
    return "replan_escalate"


def build_quorum_graph(checkpointer: Any):
    builder = StateGraph(QuorumState)
    builder.add_node("intake", node_intake)
    builder.add_node("classifier", node_classifier)
    builder.add_node("ask_missing_info", node_ask_missing_info)
    builder.add_node("retrieval", node_retrieval)
    builder.add_node("otp_challenge", node_otp_challenge)
    builder.add_node("fraud_escalate", node_fraud_escalate)
    builder.add_node("policy_verifier", node_policy_verifier)
    builder.add_node("await_t2_approval", node_await_t2_approval)
    builder.add_node("executor", node_executor)
    builder.add_node("verifier", node_verifier)
    builder.add_node("replan", node_replan)
    builder.add_node("replan_escalate", node_replan_escalate)
    builder.add_node("communicator", node_communicator)

    builder.set_entry_point("intake")
    builder.add_edge("intake", "classifier")
    builder.add_conditional_edges(
        "classifier",
        route_after_classifier,
        {
            "policy_verifier": "policy_verifier",
            "ask_missing_info": "ask_missing_info",
            "retrieval": "retrieval",
        },
    )
    builder.add_edge("ask_missing_info", "retrieval")
    builder.add_conditional_edges(
        "retrieval",
        route_after_retrieval,
        {
            "otp_challenge": "otp_challenge",
            "policy_verifier": "policy_verifier",
        },
    )
    builder.add_conditional_edges(
        "otp_challenge",
        route_after_otp,
        {
            "fraud_escalate": "fraud_escalate",
            "retrieval": "retrieval",
        },
    )
    builder.add_edge("fraud_escalate", "communicator")
    builder.add_conditional_edges(
        "policy_verifier",
        route_after_policy,
        {
            "await_t2_approval": "await_t2_approval",
            "executor": "executor",
        },
    )
    builder.add_conditional_edges(
        "await_t2_approval",
        route_after_approval,
        {
            "executor": "executor",
            "communicator": "communicator",
        },
    )
    builder.add_conditional_edges(
        "executor",
        route_after_executor,
        {
            "communicator": "communicator",
            "verifier": "verifier",
        },
    )
    builder.add_conditional_edges(
        "verifier",
        route_after_verifier,
        {
            "communicator": "communicator",
            "replan": "replan",
            "replan_escalate": "replan_escalate",
        },
    )
    builder.add_edge("replan", "executor")
    builder.add_edge("replan_escalate", "communicator")
    builder.add_edge("communicator", END)

    return builder.compile(checkpointer=checkpointer)


class QuorumOrchestrator:
    """Manages graph lifecycle, checkpointing (Postgres or SQLite), duplicate linking, and resume calls."""

    def __init__(self) -> None:
        self._pg_pool: Any = None
        self._conn: sqlite3.Connection | None = None
        self._checkpointer = self._init_checkpointer()
        self.graph = build_quorum_graph(self._checkpointer)

    def _init_checkpointer(self) -> Any:
        db_url = settings.quorum_database_url
        if db_url.startswith("postgresql"):
            try:
                from langgraph.checkpoint.postgres import PostgresSaver
                from psycopg.rows import dict_row
                from psycopg_pool import ConnectionPool

                pg_conninfo = db_url.replace("postgresql+psycopg://", "postgresql://", 1)
                self._pg_pool = ConnectionPool(
                    conninfo=pg_conninfo,
                    min_size=1,
                    max_size=5,
                    kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
                    open=True,
                )
                saver = PostgresSaver(self._pg_pool)
                saver.setup()
                return saver
            except Exception:
                if self._pg_pool is not None:
                    try:
                        self._pg_pool.close()
                    except Exception:
                        pass
                    self._pg_pool = None

        self._conn = sqlite3.connect(settings.quorum_checkpoint_db, check_same_thread=False)
        return SqliteSaver(self._conn)

    def submit_inbound_message(self, req: InboundMessageRequest) -> dict[str, Any]:
        entities = extract_entities(
            message=req.message,
            subject=req.subject,
            explicit_order_id=req.order_id,
            sender_email=req.sender_email,
            sender_phone=req.sender_phone,
        )
        preview_cls = llm_gateway.classify_ticket(
            subject=req.subject,
            raw_text=req.message,
            attachments=req.attachments,
        )

        with session_scope() as db:
            customer_id = resolve_customer_identity_hint(
                db,
                email=entities.get("email"),
                phone=entities.get("phone"),
            )
            # Reserve unique ticket ID
            existing_count = db.query(Ticket).count()
            if entities.get("order_id") == "#8841" and not db.query(Ticket).filter(Ticket.ticket_id == "T-104").first():
                new_ticket_id = "T-104"
            else:
                new_ticket_id = f"T-{105 + existing_count}"

            dup = find_duplicate_candidate(
                db,
                current_ticket_id=new_ticket_id,
                customer_id=customer_id,
                sender_email=entities.get("email"),
                sender_phone=entities.get("phone"),
                order_id=entities.get("order_id"),
                intent_category=preview_cls.intent_category,
                raw_text=req.message,
            )

            now_iso = datetime.now(timezone.utc).isoformat()

            if dup["action"] == "merge" and dup["master_ticket_id"]:
                master_id = dup["master_ticket_id"]
                with case_locks.acquire(master_id):
                    master = db.query(Ticket).filter(Ticket.ticket_id == master_id).first()
                    if master:
                        channels = list(master.linked_channels or [])
                        if req.channel not in channels:
                            channels.append(req.channel)
                        master.linked_channels = channels
                        msgs = list(master.messages or [])
                        msgs.append({
                            "sender": "customer",
                            "channel": req.channel,
                            "text": req.message,
                            "attachments": req.attachments,
                            "timestamp": now_iso,
                        })
                        ack = (
                            f"[{master_id}] Linked your {req.channel} message to open Master Ticket {master_id} "
                            f"(match: {dup['match_type']}). Your case lock prevents duplicate workflows; "
                            f"current status: {master.status}."
                        )
                        msgs.append({
                            "sender": "quorum-ai",
                            "channel": req.channel,
                            "text": ack,
                            "timestamp": now_iso,
                        })
                        master.messages = msgs

                    linked_child = Ticket(
                        ticket_id=new_ticket_id,
                        master_ticket_id=master_id,
                        customer_id=customer_id,
                        sender_email=entities.get("email"),
                        sender_phone=entities.get("phone"),
                        order_id=entities.get("order_id"),
                        channel=req.channel,
                        subject=req.subject,
                        intent_category=preview_cls.intent_category,
                        priority=preview_cls.priority,
                        status="LINKED_TO_MASTER",
                        linked_channels=[req.channel],
                        messages=[{"sender": "customer", "channel": req.channel, "text": req.message, "timestamp": now_iso}],
                    )
                    db.add(linked_child)
                    append_audit_entry(
                        db,
                        case_id=master_id,
                        entry_type="DUPLICATE_MERGED",
                        payload={
                            "child_ticket_id": new_ticket_id,
                            "master_ticket_id": master_id,
                            "channel": req.channel,
                            "match_type": dup["match_type"],
                            "similarity": dup["similarity"],
                        },
                    )
                broadcaster.emit_sync("duplicate_merged", {
                    "master_ticket_id": master_id,
                    "child_ticket_id": new_ticket_id,
                    "channel": req.channel,
                    "match_type": dup["match_type"],
                })
                return {
                    "case_id": master_id,
                    "ticket_id": master_id,
                    "child_ticket_id": new_ticket_id,
                    "duplicate_merged": True,
                    "match_type": dup["match_type"],
                    "status": master.status if master else "INVESTIGATING",
                    "customer_reply": ack,
                }

            # Create new master ticket & case state
            ticket = Ticket(
                ticket_id=new_ticket_id,
                master_ticket_id=None,
                customer_id=customer_id,
                sender_email=entities.get("email"),
                sender_phone=entities.get("phone"),
                order_id=entities.get("order_id"),
                channel=req.channel,
                subject=req.subject,
                intent_category=preview_cls.intent_category,
                priority=preview_cls.priority,
                status="INVESTIGATING",
                linked_channels=[req.channel],
                related_ticket_ids=dup.get("related_ticket_ids", []),
                messages=[{
                    "sender": "customer",
                    "channel": req.channel,
                    "text": req.message,
                    "attachments": req.attachments,
                    "timestamp": now_iso,
                }],
            )
            db.add(ticket)
            thread_id = f"thr-{new_ticket_id}-{uuid.uuid4().hex[:6]}"
            cs = CaseStateRecord(
                case_id=new_ticket_id,
                thread_id=thread_id,
                status="INVESTIGATING",
                workflow_stage="intake",
                active_node="intake",
                state_snapshot={"related_ticket_ids": dup.get("related_ticket_ids", [])},
            )
            db.add(cs)
            db.flush()

        # Run LangGraph under per-case lock
        with case_locks.acquire(new_ticket_id):
            initial_state: QuorumState = {
                "case_id": new_ticket_id,
                "ticket_id": new_ticket_id,
                "thread_id": thread_id,
                "channel": req.channel,
                "sender_email": entities.get("email"),
                "sender_phone": entities.get("phone"),
                "customer_name": req.customer_name,
                "subject": req.subject,
                "raw_message": req.message,
                "attachments": req.attachments,
                "new_shipping_address": req.new_shipping_address,
                "normalized": {
                    "channel": req.channel,
                    "order_id": entities.get("order_id"),
                    "email": entities.get("email"),
                    "phone": entities.get("phone"),
                    "sku": entities.get("sku"),
                },
                "is_duplicate_merged": False,
                "missing_fields": [],
                "replan_count": 0,
                "agent_handoffs": [],
                "tool_calls": [],
                "status": "INVESTIGATING",
            }
            self.graph.invoke(initial_state, config={"configurable": {"thread_id": thread_id}})

        return self.get_case_summary(new_ticket_id)

    def resume_with_customer_info(self, case_id: str, *, order_id: str | None, message: str, channel: str) -> dict[str, Any]:
        with case_locks.acquire(case_id):
            with session_scope() as db:
                cs = db.query(CaseStateRecord).filter(CaseStateRecord.case_id == case_id).first()
                t = db.query(Ticket).filter(Ticket.ticket_id == case_id).first()
                if not cs or not t:
                    raise ValueError(f"Case {case_id} not found")
                thread_id = cs.thread_id
                extracted = extract_entities(message=message, subject=t.subject, explicit_order_id=order_id)
                resolved_oid = extracted.get("order_id")
                t.order_id = resolved_oid
                msgs = list(t.messages or [])
                msgs.append({
                    "sender": "customer",
                    "channel": channel,
                    "text": message,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                })
                t.messages = msgs
                t.status = "INVESTIGATING"
                cs.pending_question = None

            self.graph.invoke(
                Command(resume={"order_id": resolved_oid, "message": message}),
                config={"configurable": {"thread_id": thread_id}},
            )
        return self.get_case_summary(case_id)

    def submit_otp(self, case_id: str, *, otp_code: str) -> dict[str, Any]:
        with case_locks.acquire(case_id):
            with session_scope() as db:
                cs = db.query(CaseStateRecord).filter(CaseStateRecord.case_id == case_id).first()
                if not cs:
                    raise ValueError(f"Case {case_id} not found")
                thread_id = cs.thread_id
                candidate_hash = hashlib.sha256(otp_code.strip().encode("utf-8")).hexdigest()
                if cs.otp_code_hash and candidate_hash == cs.otp_code_hash:
                    cs.identity_verified = True
                    cs.otp_attempts = 0
                    resume_payload = {"otp_verified": True}
                    verified = True
                else:
                    cs.otp_attempts += 1
                    verified = False
                    if cs.otp_attempts >= 3:
                        cs.fraud_flagged = True
                        resume_payload = {"fraud_flagged": True}
                    else:
                        append_audit_entry(
                            db,
                            case_id=case_id,
                            entry_type="SECURITY_EVENT",
                            payload={"event": "otp_failed", "attempts": cs.otp_attempts},
                        )
                        return {
                            "verified": False,
                            "attempts": cs.otp_attempts,
                            "remaining_attempts": 3 - cs.otp_attempts,
                            "fraud_flagged": False,
                        }

            self.graph.invoke(Command(resume=resume_payload), config={"configurable": {"thread_id": thread_id}})
        summary = self.get_case_summary(case_id)
        summary["verified"] = verified
        return summary

    def resume_with_approval(
        self,
        case_id: str,
        *,
        decision: str,
        approval_token: str | None,
        approver_1: str | None,
        approver_2: str | None,
        note: str = "",
    ) -> dict[str, Any]:
        with case_locks.acquire(case_id):
            with session_scope() as db:
                cs = db.query(CaseStateRecord).filter(CaseStateRecord.case_id == case_id).first()
                if not cs:
                    raise ValueError(f"Case {case_id} not found")
                thread_id = cs.thread_id
            self.graph.invoke(
                Command(
                    resume={
                        "decision": decision,
                        "approval_token": approval_token,
                        "approver_1": approver_1,
                        "approver_2": approver_2,
                        "note": note,
                    }
                ),
                config={"configurable": {"thread_id": thread_id}},
            )
        return self.get_case_summary(case_id)

    def recover_pending_jobs(self, case_id: str) -> dict[str, Any]:
        """Replay queued idempotent write jobs once a down write target recovers."""
        from app.services.mcp_gateway import mcp_gateway

        with session_scope() as db:
            jobs = (
                db.query(PendingWriteJob)
                .filter(PendingWriteJob.case_id == case_id, PendingWriteJob.status == "QUEUED")
                .all()
            )
            recovered = 0
            for job in jobs:
                job.attempts += 1
                if job.tool_name == "oms_update_shipping_address":
                    mcp_gateway.invoke(
                        db,
                        agent="executor",
                        case_id=case_id,
                        tool_name="oms_update_shipping_address",
                        arguments={
                            "order_id": job.arguments_json["order_id"],
                            "new_address": job.arguments_json.get("new_shipping_address") or "Updated Address",
                        },
                        idempotency_key=job.idempotency_key,
                    )
                    job.status = "COMPLETED"
                    recovered += 1
            if recovered > 0:
                t = db.query(Ticket).filter(Ticket.ticket_id == case_id).first()
                cs = db.query(CaseStateRecord).filter(CaseStateRecord.case_id == case_id).first()
                if t:
                    t.status = "RESOLVED"
                if cs:
                    cs.status = "RESOLVED"
        return {"case_id": case_id, "recovered_jobs": recovered}

    def get_case_summary(self, case_id: str) -> dict[str, Any]:
        with session_scope() as db:
            t = db.query(Ticket).filter(Ticket.ticket_id == case_id).first()
            cs = db.query(CaseStateRecord).filter(CaseStateRecord.case_id == case_id).first()
            if not t:
                raise ValueError(f"Case {case_id} not found")
            snap = (cs.state_snapshot if cs else {}) or {}
            return {
                "case_id": t.ticket_id,
                "ticket_id": t.ticket_id,
                "status": t.status,
                "channel": t.channel,
                "linked_channels": t.linked_channels,
                "related_ticket_ids": t.related_ticket_ids,
                "order_id": t.order_id,
                "intent_category": t.intent_category,
                "priority": t.priority,
                "assigned_team": t.assigned_team,
                "messages": t.messages,
                "identity_verified": cs.identity_verified if cs else False,
                "fraud_flagged": cs.fraud_flagged if cs else False,
                "pending_question": cs.pending_question if cs else None,
                "otp_target_masked": cs.otp_target_masked if cs else None,
                "active_node": cs.active_node if cs else "intake",
                "plan": cs.plan if cs else [],
                "classification": snap.get("classification"),
                "verified_facts": snap.get("verified_facts"),
                "policy_decision": snap.get("policy_decision"),
                "state_diff": snap.get("state_diff"),
                "receipt_id": snap.get("receipt_id"),
                "customer_reply": snap.get("customer_reply"),
                "agent_handoffs": snap.get("agent_handoffs", []),
                "tool_calls": snap.get("tool_calls", []),
            }


_orchestrator_singleton: QuorumOrchestrator | None = None


def get_orchestrator() -> QuorumOrchestrator:
    global _orchestrator_singleton
    if _orchestrator_singleton is None:
        _orchestrator_singleton = QuorumOrchestrator()
    return _orchestrator_singleton
