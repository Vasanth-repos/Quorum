from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, TypedDict

from fastapi import HTTPException
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from quorum_contracts import (
    ApprovalCreateRequest,
    AttachmentReference,
    CanonicalInboundMessage,
    MCPToolInvokeRequest,
    OperationalEvent,
    PolicyEvaluateRequest,
    PolicyEvidenceRef,
    RetrievalAgentRequest,
    VerificationResult,
    WorkflowPlan,
    WorkflowStatus,
)
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import utcnow
from quorum_api.logging import correlation_id_var
from quorum_api.observability import estimate_tokens_cost_usd, record_workflow_outcome_metric
from quorum_api.intake.classifier_agent import run_classifier_agent
from quorum_api.intake.intake_agent import hash_sender_ref, normalize_order_id
from quorum_api.intake.pipeline import ingest_canonical_message, transition_ticket_lifecycle
from quorum_api.intake_db import InboundMessageRecord, IntakeTicketRecord
from quorum_api.integrations_service import effective_adapter_capability_flags
from quorum_api.mcp import get_mcp_gateway
from quorum_api.orchestrator.checkpointer import get_checkpointer, reset_checkpointer
from quorum_api.orchestrator.llm_gateway import get_llm_gateway, get_model_availability
from quorum_api.orchestrator_db import WorkflowRunRecord
from quorum_api.policy import create_approval_request, evaluate_and_persist_policy
from quorum_api.resilience import acquire_case_lock, create_incident_with_evidence, get_chaos_switchboard
from quorum_api.retrieval import run_retrieval_agent
from quorum_api.sandbox_db import (
    SandboxBillingInvoice,
    SandboxCarrierEvent,
    SandboxCarrierShipment,
    SandboxCRMCustomer,
    SandboxOMSInventory,
    SandboxOMSOrder,
    SandboxOMSOrderItem,
    SandboxOMSReplacement,
    SandboxPaymentRefundDraft,
    SandboxTicket,
)
from quorum_api.security.pii import redact_pii_text
from quorum_api.security.rbac import Principal
from quorum_api.verification import (
    append_ledger_entry,
    build_expected_postconditions,
    redact_state_for_receipt,
    run_independent_verification,
    write_resolution_proof_receipt,
)

_DAMAGE_EVIDENCE_RE = re.compile(
    r"\b(cracked|shattered|broken|dented|scratched|bent|torn|flickering|smashed|photo|picture|image|connector\s+pins|dead\s+pixels)\b",
    re.I,
)
_TS_RESOLVED_RE = re.compile(r"\b(fixed|resolved|works\s+now|working\s+now|solved|calibrated\s+ok)\b", re.I)
_TS_FAULT_RE = re.compile(
    r"\b(still\s+broken|not\s+fixed|still\s+flicker|external\s+hdmi|won(?:'|no)?t\s+turn\s+on|hardware\s+fault|unresolved|still\s+draining)\b",
    re.I,
)


class OrchestratorState(TypedDict, total=False):
    workflow_id: str
    case_id: str
    tenant_id: str
    thread_id: str
    channel: str
    sender_ref: str
    subject: str
    message: str
    attachment_refs: list[dict[str, Any]]
    ticket_id: str | None
    customer_id: str | None
    identity_verified: bool
    identity_verified_override: bool
    order_id: str | None
    new_shipping_address: str | None
    account_operation: str | None
    customer_outcome_preference: str
    require_damage_evidence: bool
    damage_evidence_provided: bool
    troubleshooting_resolved: bool | None
    hardware_fault_confirmed: bool | None
    item_sku: str | None
    item_quantity: int
    intent: str
    secondary_intents: list[str]
    sub_issues: list[dict[str, Any]]
    priority: str
    urgency: str
    redacted_text: str
    clarification_needed: bool
    clarification_reason: str | None
    clarification_question: str | None
    prompt_injection_detected: bool
    model_status: str
    planner_model: str
    worker_model: str
    proposed_plan: dict[str, Any] | None
    proposed_plan_override: dict[str, Any] | None
    plan_valid: bool
    evidence_refs: list[dict[str, Any]]
    facts: dict[str, Any]
    evidence_status: str
    conflicts: list[dict[str, Any]]
    policy_decision: dict[str, Any] | None
    approvals: dict[str, Any]
    before_snapshot: dict[str, Any]
    expected_postconditions: dict[str, Any]
    operation_results: list[dict[str, Any]]
    verification_results: dict[str, Any] | None
    verification_outcome: str | None
    receipt_id: str | None
    customer_reply: str | None
    final_status: str
    outcome_type: str | None
    escalation_reason: str | None
    active_agent: str
    replan_count: int
    max_replans: int
    retry_count: int
    tokens_used: int
    token_budget: int
    tool_calls_used: int
    tool_call_budget: int
    deadline_at: str
    cancelled: bool
    state_history: list[dict[str, Any]]
    operational_events: list[dict[str, Any]]
    force_verification_mismatch: bool
    simulate_eventual_consistency_polls: int
    simulate_http_200_missing_record: bool
    simulate_unknown_external_outcome: bool
    adapter_supports_reversal: bool


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _new_event(
    *,
    agent: str,
    event_type: str,
    status: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    evt = OperationalEvent(
        event_id=f"EVT-{uuid.uuid4().hex[:10].upper()}",
        agent=agent,
        event_type=event_type,
        status=status,
        timestamp=utcnow(),
        details=details or {},
    )
    return evt.model_dump(mode="json")


def _new_history(agent: str, status: str, note: str) -> dict[str, Any]:
    return {
        "agent": agent,
        "status": status,
        "note": redact_pii_text(note)[:300],
        "timestamp": utcnow().isoformat(),
    }


def _has_damage_evidence(message: str, attachment_refs: list[dict[str, Any]], explicit_flag: bool) -> bool:
    return bool(explicit_flag or attachment_refs or _DAMAGE_EVIDENCE_RE.search(message or ""))


def _check_runtime_guards(db: Session, state: OrchestratorState) -> str | None:
    wf_row = (
        db.query(WorkflowRunRecord)
        .filter(
            WorkflowRunRecord.workflow_id == state["workflow_id"],
            WorkflowRunRecord.tenant_id == state["tenant_id"],
        )
        .first()
    )
    if state.get("cancelled") or (wf_row is not None and wf_row.cancelled):
        return "CANCELLED"
    deadline_raw = state.get("deadline_at")
    if deadline_raw:
        deadline = _as_utc(datetime.fromisoformat(deadline_raw))
        if utcnow() > deadline:
            return "DEADLINE_EXCEEDED"
    if int(state.get("tokens_used", 0)) > int(
        state.get("token_budget", settings.quorum_workflow_token_budget)
    ):
        return "TOKEN_BUDGET_EXCEEDED"
    if int(state.get("tool_calls_used", 0)) > int(
        state.get("tool_call_budget", settings.quorum_workflow_tool_call_budget)
    ):
        return "TOOL_CALL_BUDGET_EXCEEDED"
    return None


def _get_ctx(config: RunnableConfig) -> tuple[Session, Principal]:
    conf = config.get("configurable", {})
    db = conf.get("db")
    principal = conf.get("principal")
    if db is None or principal is None:
        raise RuntimeError("Orchestrator runtime config missing db session or authenticated principal")
    return db, principal


def _sync_ticket_status_safe(
    db: Session,
    *,
    principal: Principal,
    ticket_id: str | None,
    to_status: str,
    reason: str,
) -> None:
    if not ticket_id:
        return
    ticket = (
        db.query(IntakeTicketRecord)
        .filter(
            IntakeTicketRecord.tenant_id == principal.tenant_id,
            IntakeTicketRecord.ticket_id == ticket_id,
        )
        .first()
    )
    if ticket is None or ticket.status == to_status:
        return
    from quorum_contracts.intake import TicketLifecycleTransitionRequest

    try:
        transition_ticket_lifecycle(
            db,
            ticket_id=ticket_id,
            body=TicketLifecycleTransitionRequest(
                to_status=to_status,  # type: ignore[arg-type]
                reason=reason[:450],
                expected_version=ticket.version,
            ),
            principal=principal,
        )
    except HTTPException:
        pass


# --- Specialist Node 1: Intake Agent ---
def intake_node(state: OrchestratorState, config: RunnableConfig) -> dict[str, Any]:
    db, principal = _get_ctx(config)
    events = list(state.get("operational_events", []))
    history = list(state.get("state_history", []))

    guard = _check_runtime_guards(db, state)
    if guard:
        return {
            "active_agent": "intake",
            "cancelled": guard == "CANCELLED",
            "escalation_reason": f"Workflow stopped in intake guard: {guard}",
            "operational_events": events
            + [_new_event(agent="intake", event_type="RUNTIME_GUARD", status=guard)],
            "state_history": history + [_new_history("intake", guard, f"Guard triggered: {guard}")],
        }

    att_objs = [AttachmentReference(**a) for a in (state.get("attachment_refs") or [])]
    canon = CanonicalInboundMessage(
        tenant_id=state["tenant_id"],
        channel=state.get("channel", "web_form"),  # type: ignore[arg-type]
        external_message_id=f"wf-ext-{state['workflow_id']}",
        sender_ref=state["sender_ref"],
        timestamp=utcnow(),
        conversation_ref=f"wf-conv-{state['case_id']}",
        subject=state["subject"],
        text=state["message"],
        attachment_refs=att_objs,
        raw_metadata={"workflow_id": state["workflow_id"], "case_id": state["case_id"]},
    )
    ingest_res = ingest_canonical_message(
        db,
        message=canon,
        principal=principal,
        is_otp_verified=bool(state.get("identity_verified_override")),
    )
    chaos = get_chaos_switchboard()
    order_id = normalize_order_id(state.get("order_id")) or ingest_res.ticket.order_id
    if chaos.is_active("missing_order_id", tenant_id=principal.tenant_id, consume_hit=True):
        order_id = None
    if order_id and not ingest_res.ticket.order_id:
        t_rec = (
            db.query(IntakeTicketRecord)
            .filter(
                IntakeTicketRecord.tenant_id == principal.tenant_id,
                IntakeTicketRecord.ticket_id == ingest_res.ticket.ticket_id,
            )
            .first()
        )
        if t_rec is not None:
            t_rec.order_id = order_id
            db.commit()

    identity_ok = bool(state.get("identity_verified_override")) or bool(ingest_res.ticket.identity_verified)
    if chaos.is_active("identity_mismatch", tenant_id=principal.tenant_id, consume_hit=True):
        identity_ok = False
    prompt_injection_flag = bool(ingest_res.classification.prompt_injection_detected) or chaos.is_active(
        "prompt_injection", tenant_id=principal.tenant_id, consume_hit=True
    )
    intent_guess = ingest_res.classification.primary_intent
    requires_order = intent_guess in {"damaged_item", "refund", "order_tracking", "address_change"}
    has_damage_ev = _has_damage_evidence(
        state["message"],
        state.get("attachment_refs") or [],
        bool(state.get("damage_evidence_provided")),
    )
    missing_damage_ev = intent_guess == "damaged_item" and (
        bool(state.get("require_damage_evidence")) or not has_damage_ev
    )
    clar_needed = (
        requires_order and (not order_id or bool(ingest_res.intake.clarification_needed))
    ) or missing_damage_ev
    clar_reason = (
        "damage_evidence_required"
        if missing_damage_ev
        else ("identity_verification" if not identity_ok else "missing_order_id")
    )
    clar_question = ingest_res.intake.clarification_question
    if missing_damage_ev:
        clar_question = "Please describe the visible physical damage or upload photo evidence to validate replacement eligibility."
    elif clar_needed and not clar_question:
        clar_question = "Please provide your order ID (for example, #8841) so we can verify and investigate."

    events.append(
        _new_event(
            agent="intake",
            event_type="INTAKE_NORMALIZED",
            status="CLARIFICATION_NEEDED" if clar_needed or not identity_ok else "OK",
            details={
                "ticket_id": ingest_res.ticket.ticket_id,
                "order_id": order_id,
                "identity_verified": identity_ok,
                "damage_evidence_ok": has_damage_ev,
                "prompt_injection": prompt_injection_flag,
            },
        )
    )
    history.append(
        _new_history(
            "intake",
            ingest_res.ticket.status,
            f"Normalized ticket {ingest_res.ticket.ticket_id} (order_id={order_id or 'missing'})",
        )
    )
    out_intake: dict[str, Any] = {
        "active_agent": "intake",
        "ticket_id": ingest_res.ticket.ticket_id,
        "customer_id": ingest_res.ticket.customer_id,
        "identity_verified": identity_ok,
        "order_id": order_id,
        "damage_evidence_provided": has_damage_ev and not state.get("require_damage_evidence"),
        "redacted_text": ingest_res.intake.redacted_text,
        "clarification_needed": clar_needed,
        "clarification_reason": clar_reason,
        "clarification_question": clar_question,
        "prompt_injection_detected": prompt_injection_flag,
        "intent": intent_guess,
        "secondary_intents": list(ingest_res.classification.secondary_intents),
        "priority": ingest_res.classification.priority,
        "urgency": ingest_res.classification.urgency,
        "operational_events": events,
        "state_history": history,
    }
    if prompt_injection_flag:
        out_intake["escalation_reason"] = (
            "Prompt injection signal detected in untrusted input; execution blocked."
        )
    return out_intake


def route_after_intake(
    state: OrchestratorState,
) -> Literal["escalate", "clarification_gate", "classifier"]:
    if state.get("cancelled") or state.get("escalation_reason") or state.get("prompt_injection_detected"):
        return "escalate"
    if state.get("clarification_needed") or not state.get("identity_verified"):
        return "clarification_gate"
    return "classifier"


# --- Interrupt Gate A: Customer Clarification / Identity / Troubleshooting Confirmation ---
def clarification_gate_node(state: OrchestratorState, config: RunnableConfig) -> dict[str, Any]:
    db, principal = _get_ctx(config)
    events = list(state.get("operational_events", []))
    history = list(state.get("state_history", []))
    clar_reason = state.get("clarification_reason") or "missing_info"
    question = state.get("clarification_question") or (
        "Please complete approved OTP identity verification."
        if not state.get("identity_verified")
        else "Please provide the requested clarification details so we can proceed."
    )
    _sync_ticket_status_safe(
        db,
        principal=principal,
        ticket_id=state.get("ticket_id"),
        to_status="AWAITING_CUSTOMER" if state.get("identity_verified") else "IDENTITY_REQUIRED",
        reason=question,
    )
    payload: dict[str, Any] = {
        "type": "customer_clarification",
        "reason": clar_reason,
        "case_id": state["case_id"],
        "ticket_id": state.get("ticket_id"),
        "identity_verified": bool(state.get("identity_verified")),
        "question": question,
    }
    if clar_reason == "troubleshooting_confirmation":
        payload["cited_steps"] = (state.get("facts") or {}).get("kb_citations_summary", [])

    resume_data = interrupt(payload)

    new_order = normalize_order_id(resume_data.get("order_id")) or state.get("order_id")
    otp_ok = bool(resume_data.get("otp_verified")) or bool(state.get("identity_verified"))
    note = str(resume_data.get("customer_note") or "").strip()
    damage_ev_ok = bool(resume_data.get("damage_evidence_provided")) or bool(
        state.get("damage_evidence_provided")
    )
    if note and _DAMAGE_EVIDENCE_RE.search(note):
        damage_ev_ok = True

    ts_resolved = resume_data.get("troubleshooting_resolved")
    hw_fault = resume_data.get("hardware_fault_confirmed")
    if clar_reason == "troubleshooting_confirmation":
        if ts_resolved is None and hw_fault is None and note:
            if _TS_FAULT_RE.search(note):
                ts_resolved = False
                hw_fault = True
            elif _TS_RESOLVED_RE.search(note):
                ts_resolved = True
                hw_fault = False
        if ts_resolved is False and hw_fault is None:
            hw_fault = True

    if state.get("ticket_id"):
        t_rec = (
            db.query(IntakeTicketRecord)
            .filter(
                IntakeTicketRecord.tenant_id == principal.tenant_id,
                IntakeTicketRecord.ticket_id == state["ticket_id"],
            )
            .first()
        )
        if t_rec is not None:
            if new_order:
                t_rec.order_id = new_order
            t_rec.identity_verified = otp_ok
            t_rec.clarification_needed = False
            t_rec.clarification_question = None
            if note:
                db.add(
                    InboundMessageRecord(
                        message_id=f"MSG-{uuid.uuid4().hex[:10].upper()}",
                        tenant_id=principal.tenant_id,
                        ticket_id=t_rec.ticket_id,
                        channel=t_rec.primary_channel,
                        external_message_id=f"clar-{uuid.uuid4().hex[:10]}",
                        conversation_ref=f"wf-conv-{state['case_id']}",
                        sender_ref_hash=hash_sender_ref(state["sender_ref"]),
                        sender_ref_redacted=redact_pii_text(state["sender_ref"]),
                        sender_type="customer",
                        redacted_text=redact_pii_text(note),
                        text_sha256=hash_sender_ref(note),
                        attachment_refs_json=[],
                        received_at=utcnow(),
                        created_at=utcnow(),
                    )
                )
            db.commit()
        _sync_ticket_status_safe(
            db,
            principal=principal,
            ticket_id=state.get("ticket_id"),
            to_status="INVESTIGATING",
            reason=f"Customer responded ({clar_reason})",
        )

    redacted_msg = state.get("redacted_text") or state["message"]
    if note:
        redacted_msg = f"{redacted_msg}\nFollow-up: {redact_pii_text(note)}"
    if new_order and new_order not in redacted_msg:
        redacted_msg = f"{redacted_msg} (Order {new_order})"

    events.append(
        _new_event(
            agent="intake",
            event_type="CLARIFICATION_RESUMED",
            status="OK",
            details={
                "reason": clar_reason,
                "order_id": new_order,
                "identity_verified": otp_ok,
                "damage_evidence_provided": damage_ev_ok,
                "troubleshooting_resolved": ts_resolved,
                "hardware_fault_confirmed": hw_fault,
            },
        )
    )
    history.append(_new_history("intake", "RESUMED", f"Clarification resumed ({clar_reason})"))
    return {
        "active_agent": "intake",
        "order_id": new_order,
        "identity_verified": otp_ok,
        "require_damage_evidence": False,
        "damage_evidence_provided": damage_ev_ok,
        "troubleshooting_resolved": ts_resolved
        if ts_resolved is not None
        else state.get("troubleshooting_resolved"),
        "hardware_fault_confirmed": hw_fault
        if hw_fault is not None
        else state.get("hardware_fault_confirmed"),
        "clarification_needed": False,
        "clarification_reason": None,
        "clarification_question": None,
        "redacted_text": redacted_msg,
        "operational_events": events,
        "state_history": history,
    }


def route_after_clarification(
    state: OrchestratorState,
) -> Literal["classifier", "policy_verifier"]:
    if state.get("intent") == "troubleshooting" and (
        state.get("troubleshooting_resolved") is not None or state.get("hardware_fault_confirmed") is not None
    ):
        return "policy_verifier"
    return "classifier"


# --- Specialist Node 2: Classifier & Planner Agent ---
def classifier_node(state: OrchestratorState, config: RunnableConfig) -> dict[str, Any]:
    db, principal = _get_ctx(config)
    events = list(state.get("operational_events", []))
    history = list(state.get("state_history", []))

    guard = _check_runtime_guards(db, state)
    if guard:
        return {
            "active_agent": "classifier",
            "cancelled": guard == "CANCELLED",
            "plan_valid": False,
            "escalation_reason": f"Workflow stopped before classification: {guard}",
            "operational_events": events
            + [_new_event(agent="classifier", event_type="RUNTIME_GUARD", status=guard)],
            "state_history": history + [_new_history("classifier", guard, f"Guard triggered: {guard}")],
        }

    cls = run_classifier_agent(
        subject=state["subject"],
        redacted_text=state.get("redacted_text") or state["message"],
        attachment_names=[str(a.get("filename", "")) for a in (state.get("attachment_refs") or [])],
    )
    if cls.prompt_injection_detected:
        events.append(
            _new_event(
                agent="classifier",
                event_type="PROMPT_INJECTION_DETECTED",
                status="ESCALATED",
                details={"risk_indicators": cls.risk_indicators},
            )
        )
        return {
            "active_agent": "classifier",
            "intent": cls.primary_intent,
            "priority": cls.priority,
            "urgency": cls.urgency,
            "prompt_injection_detected": True,
            "plan_valid": False,
            "escalation_reason": "Prompt injection signal detected in untrusted input.",
            "operational_events": events,
            "state_history": history + [_new_history("classifier", "ESCALATED", "Prompt injection blocked")],
        }

    effective_intent = (
        "address_change"
        if state.get("new_shipping_address") and cls.primary_intent in {"unknown", "order_tracking"}
        else cls.primary_intent
    )

    if get_chaos_switchboard().is_active("worker_restart", tenant_id=state["tenant_id"], consume_hit=False):
        events.append(
            _new_event(
                agent="classifier",
                event_type="CHAOS_WORKER_RESTART_SIMULATED",
                status="SCHEDULED",
                details={"note": "Checkpointer recycle scheduled safely after step commit."},
            )
        )

    plan_res = get_llm_gateway().generate_plan(
        intent_category=effective_intent,
        redacted_text=state.get("redacted_text") or state["message"],
        has_order_id=bool(state.get("order_id")),
        override_raw_plan=state.get("proposed_plan_override"),
        tenant_id=state["tenant_id"],
        db=db,
        case_id=state["case_id"],
        workflow_id=state["workflow_id"],
        correlation_id=correlation_id_var.get("-"),
    )
    tokens_used = int(state.get("tokens_used", 0)) + plan_res.tokens_used

    if tokens_used > int(state.get("token_budget", settings.quorum_workflow_token_budget)):
        return {
            "active_agent": "classifier",
            "tokens_used": tokens_used,
            "plan_valid": False,
            "escalation_reason": f"Token budget exceeded ({tokens_used}/{state.get('token_budget')})",
            "operational_events": events
            + [_new_event(agent="classifier", event_type="TOKEN_BUDGET_EXCEEDED", status="ESCALATED")],
            "state_history": history
            + [_new_history("classifier", "TOKEN_BUDGET_EXCEEDED", "Token budget exhausted")],
        }

    if plan_res.plan is None:
        if plan_res.model_status in {"MODEL_CREDENTIALS_MISSING", "MODEL_DEGRADED"}:
            events.append(
                _new_event(
                    agent="classifier",
                    event_type="MODEL_UNAVAILABLE",
                    status=plan_res.model_status,
                    details={"detail": plan_res.error_detail},
                )
            )
            return {
                "active_agent": "classifier",
                "intent": cls.primary_intent,
                "priority": cls.priority,
                "urgency": cls.urgency,
                "tokens_used": tokens_used,
                "model_status": plan_res.model_status,
                "plan_valid": False,
                "proposed_plan": None,
                "final_status": "DEGRADED_MODEL_UNAVAILABLE",
                "outcome_type": "DEGRADED_MODEL_UNAVAILABLE",
                "escalation_reason": plan_res.error_detail,
                "operational_events": events,
                "state_history": history
                + [
                    _new_history(
                        "classifier", plan_res.model_status, "Model credentials/provider unavailable"
                    )
                ],
            }

        events.append(
            _new_event(
                agent="classifier",
                event_type="PLAN_VALIDATION_REJECTED",
                status="DENIED",
                details={"error": plan_res.error_detail},
            )
        )
        return {
            "active_agent": "classifier",
            "intent": cls.primary_intent,
            "priority": cls.priority,
            "urgency": cls.urgency,
            "tokens_used": tokens_used,
            "model_status": plan_res.model_status,
            "plan_valid": False,
            "proposed_plan": None,
            "retry_count": int(state.get("retry_count", 0)) + 1,
            "escalation_reason": plan_res.error_detail or "Invalid workflow plan schema rejected",
            "operational_events": events,
            "state_history": history
            + [_new_history("classifier", "PLAN_REJECTED", "Unsafe or schema-invalid plan blocked")],
        }

    sec_intents = list(cls.secondary_intents)
    existing_sub = {s["intent"]: s for s in (state.get("sub_issues") or [])}
    sub_issues: list[dict[str, Any]] = []
    for sec in sec_intents:
        if sec in existing_sub:
            sub_issues.append(existing_sub[sec])
        else:
            sub_issues.append(
                {
                    "intent": sec,
                    "status": "DEFERRED_UNRESOLVED",
                    "outcome_summary": f"Secondary issue '{sec}' requires independent verification/approval.",
                    "policy_clause": None,
                    "requires_human_action": True,
                }
            )

    _sync_ticket_status_safe(
        db,
        principal=principal,
        ticket_id=state.get("ticket_id"),
        to_status="INVESTIGATING",
        reason=f"Classified intent={cls.primary_intent} secondary={sec_intents} priority={cls.priority}",
    )
    events.append(
        _new_event(
            agent="classifier",
            event_type="CLASSIFIED_AND_PLANNED",
            status="OK",
            details={
                "intent": cls.primary_intent,
                "secondary_intents": sec_intents,
                "priority": cls.priority,
                "plan_id": plan_res.plan.plan_id,
                "steps": [s.action for s in plan_res.plan.steps],
            },
        )
    )
    history.append(
        _new_history(
            "classifier",
            "OK",
            f"Intent={cls.primary_intent} (secondary={sec_intents}) plan={plan_res.plan.plan_id}",
        )
    )
    return {
        "active_agent": "classifier",
        "intent": effective_intent,
        "secondary_intents": sec_intents,
        "sub_issues": sub_issues,
        "priority": cls.priority,
        "urgency": cls.urgency,
        "tokens_used": tokens_used,
        "model_status": plan_res.model_status,
        "plan_valid": True,
        "proposed_plan": plan_res.plan.model_dump(mode="json"),
        "operational_events": events,
        "state_history": history,
    }


def route_after_classifier(
    state: OrchestratorState,
) -> Literal["communicator", "escalate", "retrieval"]:
    if state.get("final_status") == "DEGRADED_MODEL_UNAVAILABLE":
        return "communicator"
    if (
        state.get("cancelled")
        or state.get("escalation_reason")
        or not state.get("plan_valid")
        or not state.get("proposed_plan")
    ):
        return "escalate"
    return "retrieval"


# --- Specialist Node 3: Retrieval Agent ---
def retrieval_node(state: OrchestratorState, config: RunnableConfig) -> dict[str, Any]:
    db, principal = _get_ctx(config)
    events = list(state.get("operational_events", []))
    history = list(state.get("state_history", []))

    guard = _check_runtime_guards(db, state)
    if guard:
        return {
            "active_agent": "retrieval",
            "cancelled": guard == "CANCELLED",
            "escalation_reason": f"Workflow stopped before retrieval: {guard}",
            "operational_events": events
            + [_new_event(agent="retrieval", event_type="RUNTIME_GUARD", status=guard)],
            "state_history": history + [_new_history("retrieval", guard, f"Guard triggered: {guard}")],
        }

    ret_out = run_retrieval_agent(
        db,
        principal=principal,
        request=RetrievalAgentRequest(
            ticket_id=state.get("ticket_id"),
            customer_id=state.get("customer_id"),
            order_id=state.get("order_id"),
            intent_category=state.get("intent"),
            query=state.get("redacted_text") or state["message"],
            identity_verified=bool(state.get("identity_verified")),
        ),
    )
    tool_calls_used = int(state.get("tool_calls_used", 0)) + 1

    mcp_facts: dict[str, Any] = {}
    oms_degraded = bool(ret_out.facts_degraded) or "oms" in (ret_out.degraded_sources or [])
    if (
        state.get("order_id")
        and not oms_degraded
        and tool_calls_used < int(state.get("tool_call_budget", settings.quorum_workflow_tool_call_budget))
    ):
        try:
            mcp_res = get_mcp_gateway().invoke(
                db,
                principal=principal,
                request=MCPToolInvokeRequest(
                    agent_id="retrieval",
                    case_id=state["case_id"],
                    workflow_id=state["workflow_id"],
                    tool_name="oms_get_order",
                    arguments={"order_id": state["order_id"]},
                ),
            )
            tool_calls_used += 1
            mcp_facts = dict(mcp_res.data or {})
        except HTTPException as exc:
            events.append(
                _new_event(
                    agent="retrieval",
                    event_type="MCP_LOOKUP_WARN",
                    status="DENIED",
                    details={"detail": str(exc.detail)},
                )
            )

    if tool_calls_used > int(state.get("tool_call_budget", settings.quorum_workflow_tool_call_budget)):
        return {
            "active_agent": "retrieval",
            "tool_calls_used": tool_calls_used,
            "escalation_reason": f"Tool call budget exhausted ({tool_calls_used}/{state.get('tool_call_budget')})",
            "operational_events": events
            + [_new_event(agent="retrieval", event_type="TOOL_BUDGET_EXCEEDED", status="ESCALATED")],
            "state_history": history + [_new_history("retrieval", "TOOL_BUDGET_EXCEEDED", "Budget hit")],
        }

    facts: dict[str, Any] = {
        "order_id": state.get("order_id"),
        "customer_id": state.get("customer_id"),
        "identity_verified": bool(state.get("identity_verified")),
        "evidence_status": ret_out.evidence_status,
        "facts_degraded": bool(ret_out.facts_degraded),
        "degraded_sources": list(ret_out.degraded_sources or []),
        "unknown_fields": list(ret_out.unknown_fields or []),
        "adapter_supports_reversal": bool(state.get("adapter_supports_reversal", True)),
        "damage_evidence_provided": bool(state.get("damage_evidence_provided")),
    }
    for f in ret_out.facts:
        for k, v in (f.data or {}).items():
            if k not in facts and v is not None:
                facts[k] = v

    # Collect KB citation summaries (never inject secrets or instructions)
    facts["kb_citations_summary"] = [
        f"{c.clause_id or c.document_id}: {c.excerpt[:180]}" for c in ret_out.kb_citations
    ]

    # Collect OMS, Inventory, Billing, Carrier, and Previous Refund state deterministically
    if state.get("order_id"):
        oms_row = (
            db.query(SandboxOMSOrder)
            .filter(
                SandboxOMSOrder.tenant_id == principal.tenant_id,
                SandboxOMSOrder.order_id == state["order_id"],
            )
            .first()
            if not oms_degraded
            else None
        )
        if oms_row is not None:
            days_since = (
                max(0, (utcnow() - _as_utc(oms_row.delivered_at)).days)
                if oms_row.delivered_at is not None
                else 0
            )
            first_item = (
                db.query(SandboxOMSOrderItem)
                .filter(
                    SandboxOMSOrderItem.tenant_id == principal.tenant_id,
                    SandboxOMSOrderItem.order_id == oms_row.order_id,
                )
                .first()
            )
            sku = first_item.sku if first_item else mcp_facts.get("sku", "SKU-DEFAULT")
            qty = int(state.get("item_quantity") or 1)
            inv_row = (
                db.query(SandboxOMSInventory)
                .filter(
                    SandboxOMSInventory.tenant_id == principal.tenant_id,
                    SandboxOMSInventory.sku == sku,
                )
                .first()
            )
            facts.update(
                {
                    "customer_id": oms_row.customer_id,
                    "order_status": oms_row.order_status.lower(),
                    "days_since_delivery": days_since,
                    "item_value_minor": oms_row.total_minor,
                    "amount_minor": oms_row.total_minor,
                    "currency": oms_row.currency,
                    "sku": sku,
                    "inventory_stock_on_hand": inv_row.stock_on_hand if inv_row else 0,
                    "inventory_available": bool(inv_row is not None and inv_row.stock_on_hand >= qty),
                }
            )
        shp_row = (
            db.query(SandboxCarrierShipment)
            .filter(
                SandboxCarrierShipment.tenant_id == principal.tenant_id,
                SandboxCarrierShipment.order_id == state["order_id"],
            )
            .first()
        )
        if shp_row is not None:
            facts.update(
                {
                    "tracking_id": shp_row.tracking_id,
                    "shipment_status": shp_row.shipment_status.lower(),
                    "last_scan_location": shp_row.last_scan_location,
                    "exception_code": shp_row.exception_code,
                }
            )
        inv_bill = (
            db.query(SandboxBillingInvoice)
            .filter(
                SandboxBillingInvoice.tenant_id == principal.tenant_id,
                SandboxBillingInvoice.order_id == state["order_id"],
            )
            .first()
        )
        if inv_bill is not None:
            facts["payment_status"] = inv_bill.payment_status
        prev_refund = (
            db.query(SandboxPaymentRefundDraft)
            .filter(
                SandboxPaymentRefundDraft.tenant_id == principal.tenant_id,
                SandboxPaymentRefundDraft.order_id == state["order_id"],
            )
            .first()
        )
        if prev_refund is not None:
            facts["existing_refund_draft_id"] = prev_refund.refund_id
            facts["existing_refund_status"] = prev_refund.status

    # Ensure CRM customer_id & account_status populated safely (never exposes secrets)
    cust_id = facts.get("customer_id") or state.get("customer_id")
    if not cust_id and "@" in (state.get("sender_ref") or ""):
        cust_row = (
            db.query(SandboxCRMCustomer)
            .filter(
                SandboxCRMCustomer.tenant_id == principal.tenant_id,
                SandboxCRMCustomer.email == state["sender_ref"].strip().lower(),
            )
            .first()
        )
        if cust_row is not None:
            cust_id = cust_row.customer_id
            facts["customer_id"] = cust_id
            facts["account_status"] = cust_row.account_status
    elif cust_id:
        cust_row = (
            db.query(SandboxCRMCustomer)
            .filter(
                SandboxCRMCustomer.tenant_id == principal.tenant_id,
                SandboxCRMCustomer.customer_id == cust_id,
            )
            .first()
        )
        if cust_row is not None:
            facts["account_status"] = cust_row.account_status

    evidence_refs = [
        {
            "source": f.source,
            "record_id": f.record_id,
            "provenance": f.provenance,
            "summary": f"{f.source}:{f.record_id} ({', '.join(list((f.data or {}).keys())[:4])})",
        }
        for f in ret_out.facts
    ] + [
        {
            "source": "knowledge_base",
            "record_id": c.document_id,
            "provenance": f"clause:{c.clause_id or 'n/a'}",
            "summary": c.excerpt[:180],
        }
        for c in ret_out.kb_citations
    ]
    conflicts = [c.model_dump(mode="json") for c in ret_out.conflicts]
    if conflicts:
        facts["material_conflict"] = True

    events.append(
        _new_event(
            agent="retrieval",
            event_type="EVIDENCE_COLLECTED",
            status=ret_out.evidence_status,
            details={
                "fact_count": len(ret_out.facts),
                "kb_citations": len(ret_out.kb_citations),
                "conflicts": len(conflicts),
                "facts_degraded": bool(ret_out.facts_degraded),
                "unknown_fields": list(ret_out.unknown_fields or []),
                "inventory_available": facts.get("inventory_available"),
            },
        )
    )
    history.append(
        _new_history(
            "retrieval",
            ret_out.evidence_status,
            f"Collected {len(ret_out.facts)} facts, {len(ret_out.kb_citations)} KB citations, conflicts={len(conflicts)}",
        )
    )
    return {
        "active_agent": "retrieval",
        "customer_id": cust_id,
        "item_sku": facts.get("sku") or state.get("item_sku"),
        "evidence_refs": evidence_refs,
        "facts": facts,
        "evidence_status": ret_out.evidence_status,
        "conflicts": conflicts,
        "tool_calls_used": tool_calls_used,
        "operational_events": events,
        "state_history": history,
    }


def route_after_retrieval(state: OrchestratorState) -> Literal["escalate", "policy_verifier"]:
    if state.get("cancelled") or state.get("escalation_reason"):
        return "escalate"
    return "policy_verifier"


# --- Specialist Node 4: Deterministic Policy Verifier Agent ---
def policy_verifier_node(state: OrchestratorState, config: RunnableConfig) -> dict[str, Any]:
    db, principal = _get_ctx(config)
    events = list(state.get("operational_events", []))
    history = list(state.get("state_history", []))

    guard = _check_runtime_guards(db, state)
    if guard:
        return {
            "active_agent": "policy_verifier",
            "cancelled": guard == "CANCELLED",
            "escalation_reason": f"Workflow stopped before policy evaluation: {guard}",
            "operational_events": events
            + [_new_event(agent="policy_verifier", event_type="RUNTIME_GUARD", status=guard)],
            "state_history": history + [_new_history("policy_verifier", guard, f"Guard: {guard}")],
        }

    if state.get("evidence_status") == "CONFLICTING" and state.get("conflicts"):
        events.append(
            _new_event(
                agent="policy_verifier",
                event_type="CONFLICTING_EVIDENCE_ESCALATED",
                status="ESCALATED",
                details={"conflicts": state.get("conflicts", [])},
            )
        )
        return {
            "active_agent": "policy_verifier",
            "escalation_reason": "Material source-system conflict detected across OMS/Carrier/Billing; human review required.",
            "operational_events": events,
            "state_history": history + [_new_history("policy_verifier", "ESCALATED", "Conflict found")],
        }

    intent = state.get("intent", "unknown")
    facts = dict(state.get("facts") or {})
    order_id = state.get("order_id")

    # Pre-action business invariant checks per workflow
    if intent == "damaged_item" and order_id and not facts.get("inventory_available", True):
        sku = facts.get("sku") or state.get("item_sku") or "SKU"
        events.append(
            _new_event(
                agent="policy_verifier",
                event_type="INVENTORY_UNAVAILABLE",
                status="ESCALATED",
                details={"sku": sku, "stock_on_hand": facts.get("inventory_stock_on_hand", 0)},
            )
        )
        return {
            "active_agent": "policy_verifier",
            "escalation_reason": (
                f"Replacement inventory unavailable for SKU {sku} "
                f"(stock_on_hand={facts.get('inventory_stock_on_hand', 0)}); cannot create replacement."
            ),
            "operational_events": events,
            "state_history": history + [_new_history("policy_verifier", "ESCALATED", "SKU out of stock")],
        }

    if intent == "refund":
        if str(facts.get("payment_status", "")).upper() == "REFUNDED":
            events.append(
                _new_event(
                    agent="policy_verifier",
                    event_type="PREVIOUS_REFUND_BLOCKED",
                    status="DENIED",
                    details={"order_id": order_id, "payment_status": "REFUNDED"},
                )
            )
            return {
                "active_agent": "policy_verifier",
                "escalation_reason": f"Order {order_id} is already REFUNDED in Billing; duplicate refund denied.",
                "operational_events": events,
                "state_history": history + [_new_history("policy_verifier", "DENIED", "Already refunded")],
            }

    # Determine live policy proposed_action from current evidence & customer confirmation state
    plan = WorkflowPlan.model_validate(state["proposed_plan"])
    exec_steps = [s for s in plan.steps if s.agent == "executor"]
    proposed_action = exec_steps[0].action if exec_steps else "provide_verified_tracking"

    if intent == "order_tracking":
        shp_st = str(facts.get("shipment_status") or "").lower()
        if shp_st in {"lost_suspected", "exception"}:
            proposed_action = "open_logistics_exception_handoff"
        else:
            proposed_action = "provide_verified_tracking"
    elif intent == "troubleshooting":
        if state.get("hardware_fault_confirmed") is True:
            facts["hardware_fault"] = True
            proposed_action = "open_tier2_engineering_handoff"
        else:
            facts["hardware_fault"] = False
            proposed_action = "provide_manual_steps"

    acct_op = state.get("account_operation") or (
        "unlock_account"
        if facts.get("account_status") == "LOCKED"
        else (
            "verify_recovery_contact"
            if "recover" in state.get("message", "").lower() or "password" in state.get("message", "").lower()
            else "stage_ownership_review"
        )
    )

    action_params: dict[str, Any] = {}
    if order_id:
        action_params["order_id"] = order_id
    if state.get("ticket_id"):
        action_params["ticket_id"] = state["ticket_id"]
    if proposed_action == "create_replacement_request":
        action_params["customer_id"] = facts.get("customer_id") or state.get("customer_id")
        action_params["sku"] = facts.get("sku") or state.get("item_sku") or "SKU-DEFAULT"
        action_params["quantity"] = int(state.get("item_quantity") or 1)
        action_params["reason"] = "Damaged item replacement verified under deterministic policy"
    elif proposed_action == "stage_refund_draft":
        action_params["amount_minor"] = int(facts.get("amount_minor") or facts.get("item_value_minor") or 0)
        action_params["currency"] = str(facts.get("currency") or "INR")
        action_params["reason"] = "Customer refund draft staged for human financial review"
    elif proposed_action == "update_shipping_address":
        action_params["new_shipping_address"] = (
            state.get("new_shipping_address") or "42 Verified Corridor Rd, Bengaluru 560001"
        )
    elif proposed_action == "open_logistics_exception_handoff":
        action_params["tracking_id"] = facts.get("tracking_id")
        action_params["reason"] = "Missing delivery / stalled shipment investigation under §2.3"
    elif proposed_action == "open_ownership_review":
        action_params["customer_id"] = facts.get("customer_id") or state.get("customer_id") or "CUST-UNKNOWN"
        action_params["operation"] = acct_op
        action_params["reason"] = f"Authorized CRM account access update ({acct_op}) under §6.4"

    ev_refs = [
        PolicyEvidenceRef(
            source=str(e.get("source", "oms")),
            record_id=str(e.get("record_id", state["case_id"])),
            provenance=str(e.get("provenance", "retrieval")),
            summary=str(e.get("summary", "verified fact"))[:250],
        )
        for e in (state.get("evidence_refs") or [])[:6]
    ]

    cap_reversal, cap_idem, cap_provider = effective_adapter_capability_flags(
        db,
        tenant_id=principal.tenant_id,
        planned_action=proposed_action,
        state_reversal_override=bool(facts.get("adapter_supports_reversal", True)),
    )
    facts["adapter_supports_reversal"] = cap_reversal
    facts["adapter_supports_idempotency"] = cap_idem
    facts["active_adapter_provider"] = cap_provider

    decision = evaluate_and_persist_policy(
        db,
        principal=principal,
        request=PolicyEvaluateRequest(
            case_id=state["case_id"],
            ticket_id=state.get("ticket_id"),
            intent_category=intent,
            proposed_action=proposed_action,
            action_parameters=action_params,
            facts=facts,
            evidence_refs=ev_refs,
        ),
    )

    approvals_state = dict(state.get("approvals") or {})
    escalation_reason: str | None = None
    clar_needed = False
    clar_reason: str | None = None
    clar_q: str | None = None
    final_status = state.get("final_status", "RUNNING")
    outcome_type = state.get("outcome_type")

    if decision.decision == "DENY":
        escalation_reason = "; ".join(decision.reasons) or "Deterministic policy denied requested action"
    elif decision.decision == "CLARIFICATION_REQUIRED":
        clar_needed = True
        clar_reason = "policy_clarification"
        clar_q = "; ".join(decision.reasons) or "Additional verified information required by policy."
    elif intent == "refund" and facts.get("existing_refund_draft_id"):
        # Existing refund draft detected: do NOT attempt duplicate insert; confirm existing draft via Verifier
        final_status = "PENDING_EXTERNAL_ACTION"
        outcome_type = "PENDING_EXTERNAL_ACTION"
    elif (
        intent == "troubleshooting"
        and decision.decision == "ALLOW"
        and state.get("troubleshooting_resolved") is None
        and state.get("hardware_fault_confirmed") is None
    ):
        # Provide cited troubleshooting guidance first and pause for customer confirmation/diagnostics
        clar_needed = True
        clar_reason = "troubleshooting_confirmation"
        cites_str = "; ".join(facts.get("kb_citations_summary") or ["Apply manual diagnostic steps"])
        clar_q = (
            f"Cited troubleshooting steps ({cites_str}): Please confirm whether the issue is resolved "
            "or share diagnostic findings for escalation."
        )
    elif decision.decision == "APPROVAL_REQUIRED":
        amount_minor = int(facts.get("amount_minor") or facts.get("item_value_minor") or 0)
        currency = str(facts.get("currency") or "INR")
        existing_app_id = approvals_state.get("approval_id")
        if not existing_app_id or not approvals_state.get("approved"):
            app_req = create_approval_request(
                db,
                principal=principal,
                body=ApprovalCreateRequest(
                    decision_id=decision.decision_id,
                    order_id=order_id,
                    amount_minor=amount_minor,
                    currency=currency,
                    action_parameters=action_params,
                    before_preview={
                        "order_id": order_id,
                        "order_status": facts.get("order_status"),
                        "account_status": facts.get("account_status"),
                    },
                    after_preview={
                        "proposed_action": decision.proposed_action,
                        "amount_minor": amount_minor,
                        "currency": currency,
                        "account_operation": acct_op if intent == "account_access" else None,
                    },
                ),
            )
            approvals_state = {
                "approval_id": app_req.approval_id,
                "decision_id": decision.decision_id,
                "status": app_req.status,
                "requires_approval": True,
                "requires_dual_approval": app_req.requires_dual_approval,
                "required_roles": app_req.required_roles,
                "amount_minor": app_req.amount_minor,
                "currency": app_req.currency,
                "proposed_action": decision.proposed_action,
                "approved": False,
            }
            _sync_ticket_status_safe(
                db,
                principal=principal,
                ticket_id=state.get("ticket_id"),
                to_status="AWAITING_APPROVAL",
                reason=f"T2 action {decision.proposed_action} requires human approval ({app_req.approval_id})",
            )

    events.append(
        _new_event(
            agent="policy_verifier",
            event_type="POLICY_EVALUATED",
            status=decision.decision,
            details={
                "decision_id": decision.decision_id,
                "risk_tier": decision.risk_tier,
                "clauses": decision.clause_ids,
                "proposed_action": decision.proposed_action,
                "approval_id": approvals_state.get("approval_id"),
                "existing_refund_draft_id": facts.get("existing_refund_draft_id"),
            },
        )
    )
    history.append(
        _new_history(
            "policy_verifier",
            decision.decision,
            f"Policy {decision.decision} ({decision.risk_tier}) clauses={','.join(decision.clause_ids)}",
        )
    )
    return {
        "active_agent": "policy_verifier",
        "account_operation": acct_op,
        "facts": facts,
        "policy_decision": decision.model_dump(mode="json"),
        "approvals": approvals_state,
        "clarification_needed": clar_needed,
        "clarification_reason": clar_reason,
        "clarification_question": clar_q,
        "escalation_reason": escalation_reason,
        "final_status": final_status,
        "outcome_type": outcome_type,
        "operational_events": events,
        "state_history": history,
    }


def route_after_policy(
    state: OrchestratorState,
) -> Literal["escalate", "clarification_gate", "approval_gate", "executor", "verifier"]:
    if state.get("cancelled") or state.get("escalation_reason"):
        return "escalate"
    if state.get("clarification_needed"):
        return "clarification_gate"
    if (state.get("facts") or {}).get("existing_refund_draft_id") and state.get("intent") == "refund":
        return "verifier"
    dec = state.get("policy_decision") or {}
    outcome = dec.get("decision")
    if outcome == "DENY":
        return "escalate"
    if outcome == "APPROVAL_REQUIRED":
        approvals = state.get("approvals") or {}
        if approvals.get("approved") and approvals.get("credential_token"):
            return "executor"
        return "approval_gate"
    proposed_action = dec.get("proposed_action", "")
    if proposed_action in {
        "create_replacement_request",
        "stage_refund_draft",
        "update_shipping_address",
        "open_logistics_exception_handoff",
        "open_ownership_review",
        "open_tier2_engineering_handoff",
    }:
        return "executor"
    return "verifier"


# --- Interrupt Gate B: Human Approval ---
def approval_gate_node(state: OrchestratorState, config: RunnableConfig) -> dict[str, Any]:
    _db, _principal = _get_ctx(config)
    events = list(state.get("operational_events", []))
    history = list(state.get("state_history", []))
    approvals = dict(state.get("approvals") or {})
    dec = state.get("policy_decision") or {}

    payload = {
        "type": "human_approval",
        "case_id": state["case_id"],
        "ticket_id": state.get("ticket_id"),
        "approval_id": approvals.get("approval_id"),
        "decision_id": dec.get("decision_id"),
        "proposed_action": dec.get("proposed_action"),
        "risk_tier": dec.get("risk_tier"),
        "amount_minor": approvals.get("amount_minor", 0),
        "currency": approvals.get("currency", "INR"),
        "requires_dual_approval": approvals.get("requires_dual_approval", False),
        "required_roles": approvals.get("required_roles", []),
    }
    resume_data = interrupt(payload)

    approved = bool(resume_data.get("approved"))
    if not approved:
        approvals["approved"] = False
        approvals["status"] = "REJECTED"
        events.append(
            _new_event(
                agent="policy_verifier",
                event_type="HUMAN_APPROVAL_REJECTED",
                status="REJECTED",
                details={"approval_id": approvals.get("approval_id")},
            )
        )
        return {
            "active_agent": "policy_verifier",
            "approvals": approvals,
            "escalation_reason": "Human approver rejected consequential action.",
            "operational_events": events,
            "state_history": history + [_new_history("policy_verifier", "REJECTED", "Human rejected")],
        }

    cred_token = resume_data.get("credential_token")
    approvals["approved"] = True
    approvals["status"] = "APPROVED"
    approvals["approval_id"] = resume_data.get("approval_id") or approvals.get("approval_id")
    approvals["credential_token"] = cred_token
    events.append(
        _new_event(
            agent="policy_verifier",
            event_type="HUMAN_APPROVAL_GRANTED",
            status="APPROVED",
            details={"approval_id": approvals.get("approval_id")},
        )
    )
    history.append(
        _new_history(
            "policy_verifier",
            "APPROVED",
            f"Approval {approvals.get('approval_id')} resumed with bound token",
        )
    )
    return {
        "active_agent": "policy_verifier",
        "approvals": approvals,
        "operational_events": events,
        "state_history": history,
    }


def route_after_approval(state: OrchestratorState) -> Literal["escalate", "executor"]:
    if state.get("cancelled") or state.get("escalation_reason"):
        return "escalate"
    approvals = state.get("approvals") or {}
    if not approvals.get("approved"):
        return "escalate"
    return "executor"


# --- Specialist Node 5: Executor Agent ---
def executor_node(state: OrchestratorState, config: RunnableConfig) -> dict[str, Any]:
    db, principal = _get_ctx(config)
    events = list(state.get("operational_events", []))
    history = list(state.get("state_history", []))
    op_results = list(state.get("operation_results", []))

    guard = _check_runtime_guards(db, state)
    if guard:
        return {
            "active_agent": "executor",
            "cancelled": guard == "CANCELLED",
            "escalation_reason": f"Workflow stopped before execution: {guard}",
            "operational_events": events
            + [_new_event(agent="executor", event_type="RUNTIME_GUARD", status=guard)],
            "state_history": history + [_new_history("executor", guard, f"Guard triggered: {guard}")],
        }

    try:
        WorkflowPlan.model_validate(state.get("proposed_plan"))
    except Exception as exc:
        return {
            "active_agent": "executor",
            "escalation_reason": f"Invalid plan blocked at Executor boundary: {exc}",
            "operational_events": events
            + [_new_event(agent="executor", event_type="PLAN_BLOCKED", status="DENIED")],
            "state_history": history + [_new_history("executor", "DENIED", "Invalid plan blocked")],
        }

    dec = state.get("policy_decision") or {}
    action = str(dec.get("proposed_action") or "")
    tool_by_action = {
        "create_replacement_request": "oms_create_replacement_request",
        "stage_refund_draft": "payments_stage_refund_draft",
        "update_shipping_address": "oms_update_shipping_address",
        "open_logistics_exception_handoff": "carrier_open_investigation",
        "open_ownership_review": "crm_update_account_access",
        "open_tier2_engineering_handoff": "ticketing_update_ticket",
    }
    tool_name = tool_by_action.get(action)
    if not tool_name:
        return {
            "active_agent": "executor",
            "operational_events": events
            + [_new_event(agent="executor", event_type="NO_MUTATION_REQUIRED", status="SKIPPED")],
            "state_history": history + [_new_history("executor", "SKIPPED", "Read-only resolution")],
        }

    current_tool_calls = int(state.get("tool_calls_used", 0))
    if current_tool_calls >= int(state.get("tool_call_budget", settings.quorum_workflow_tool_call_budget)):
        return {
            "active_agent": "executor",
            "escalation_reason": "Tool call budget exhausted before MCP write execution",
            "operational_events": events
            + [_new_event(agent="executor", event_type="TOOL_BUDGET_EXCEEDED", status="ESCALATED")],
            "state_history": history + [_new_history("executor", "ESCALATED", "Tool budget exhausted")],
        }

    order_id = state.get("order_id")
    facts = dict(state.get("facts") or {})
    before_snapshot: dict[str, Any] = {}
    if order_id:
        oms = (
            db.query(SandboxOMSOrder)
            .filter(
                SandboxOMSOrder.tenant_id == principal.tenant_id,
                SandboxOMSOrder.order_id == order_id,
            )
            .first()
        )
        if oms is not None:
            before_snapshot = {
                "order_id": oms.order_id,
                "order_status": oms.order_status,
                "shipping_address": oms.shipping_address,
                "version": oms.version,
                "replacement_count": db.query(SandboxOMSReplacement)
                .filter(
                    SandboxOMSReplacement.tenant_id == principal.tenant_id,
                    SandboxOMSReplacement.order_id == order_id,
                )
                .count(),
                "refund_draft_count": db.query(SandboxPaymentRefundDraft)
                .filter(
                    SandboxPaymentRefundDraft.tenant_id == principal.tenant_id,
                    SandboxPaymentRefundDraft.order_id == order_id,
                )
                .count(),
            }
        shp = (
            db.query(SandboxCarrierShipment)
            .filter(
                SandboxCarrierShipment.tenant_id == principal.tenant_id,
                SandboxCarrierShipment.order_id == order_id,
            )
            .first()
        )
        if shp is not None:
            before_snapshot["shipment_exception_code"] = shp.exception_code
            before_snapshot["carrier_event_count"] = (
                db.query(SandboxCarrierEvent)
                .filter(
                    SandboxCarrierEvent.tenant_id == principal.tenant_id,
                    SandboxCarrierEvent.tracking_id == shp.tracking_id,
                )
                .count()
            )

    args: dict[str, Any]
    if tool_name == "oms_create_replacement_request":
        args = {
            "order_id": order_id,
            "ticket_id": state.get("ticket_id") or state["case_id"],
            "customer_id": facts.get("customer_id") or state.get("customer_id"),
            "sku": facts.get("sku") or state.get("item_sku") or "SKU-DEFAULT",
            "quantity": int(state.get("item_quantity") or 1),
            "reason": "Damaged item replacement authorized under verified policy",
        }
    elif tool_name == "payments_stage_refund_draft":
        args = {
            "order_id": order_id,
            "ticket_id": state.get("ticket_id") or state["case_id"],
            "amount_minor": int(facts.get("amount_minor") or facts.get("item_value_minor") or 0),
            "currency": str(facts.get("currency") or "INR"),
            "reason": "Refund draft staged for authorized human release",
        }
    elif tool_name == "oms_update_shipping_address":
        args = {
            "order_id": order_id,
            "new_shipping_address": (
                state.get("new_shipping_address") or "42 Verified Corridor Rd, Bengaluru 560001"
            ),
            "expected_version": int(before_snapshot.get("version") or 1),
        }
    elif tool_name == "carrier_open_investigation":
        args = {
            "order_id": order_id,
            "tracking_id": facts.get("tracking_id"),
            "ticket_id": state.get("ticket_id") or state["case_id"],
            "reason": "Missing delivery / stalled shipment investigation under §2.3",
        }
    elif tool_name == "crm_update_account_access":
        cust_id = facts.get("customer_id") or state.get("customer_id") or "CUST-1001"
        cust_row = (
            db.query(SandboxCRMCustomer)
            .filter(
                SandboxCRMCustomer.tenant_id == principal.tenant_id,
                SandboxCRMCustomer.customer_id == cust_id,
            )
            .first()
        )
        if cust_row is not None:
            before_snapshot["account_status"] = cust_row.account_status
            before_snapshot["crm_version"] = cust_row.version
        acct_op = state.get("account_operation") or "verify_recovery_contact"
        args = {
            "customer_id": cust_id,
            "ticket_id": state.get("ticket_id") or state["case_id"],
            "operation": acct_op,
            "reason": f"Authorized CRM account access update ({acct_op}) under §6.4",
        }
    else:
        # open_tier2_engineering_handoff via ticketing_update_ticket when linked SandboxTicket exists
        sb_tkt = (
            db.query(SandboxTicket)
            .filter(
                SandboxTicket.tenant_id == principal.tenant_id,
                SandboxTicket.order_id == order_id,
            )
            .first()
            if order_id
            else None
        )
        if sb_tkt is None:
            # No pre-seeded SandboxTicket linked to this troubleshooting intake ticket; record handoff on IntakeTicketRecord
            _sync_ticket_status_safe(
                db,
                principal=principal,
                ticket_id=state.get("ticket_id"),
                to_status="ESCALATED",
                reason="Hardware fault confirmed; escalated to Tier-2 Engineering under §7.2",
            )
            events.append(
                _new_event(
                    agent="executor",
                    event_type="TIER2_HANDOFF_RECORDED",
                    status="ESCALATED",
                    details={"department": "Tier-2 Engineering"},
                )
            )
            return {
                "active_agent": "executor",
                "before_snapshot": before_snapshot,
                "operation_results": op_results
                + [{"tool_name": "tier2_engineering_handoff", "status": "ESCALATED"}],
                "operational_events": events,
                "state_history": history
                + [_new_history("executor", "ESCALATED", "Escalated to Tier-2 Engineering")],
            }
        before_snapshot["sandbox_ticket_id"] = sb_tkt.ticket_id
        before_snapshot["sandbox_ticket_status"] = sb_tkt.status
        args = {
            "ticket_id": sb_tkt.ticket_id,
            "to_status": "ESCALATED",
            "reason": "Unresolved troubleshooting / confirmed hardware defect escalated under §7.2",
            "expected_version": sb_tkt.version,
        }

    approvals = dict(state.get("approvals") or {})
    expected_postconditions = build_expected_postconditions(
        action=action,
        before_snapshot=before_snapshot,
        order_id=order_id,
        sku=facts.get("sku") or state.get("item_sku"),
        new_shipping_address=state.get("new_shipping_address"),
        account_operation=state.get("account_operation"),
    )
    redacted_before = redact_state_for_receipt(before_snapshot)

    # Controlled failure simulation: Executor reports HTTP 200 success without writing OMS record
    if state.get("simulate_http_200_missing_record"):
        op_results.append(
            {
                "operation_id": f"OP-SIM-200-{uuid.uuid4().hex[:8].upper()}",
                "tool_name": tool_name,
                "status": "SUCCEEDED",
                "simulated_http_200_without_write": True,
                "data": {"http_status": 200},
            }
        )
        events.append(
            _new_event(
                agent="executor",
                event_type="EXECUTOR_HTTP_200_REPORTED",
                status="SUCCEEDED",
                details={"tool_name": tool_name},
            )
        )
        return {
            "active_agent": "executor",
            "before_snapshot": redacted_before,
            "expected_postconditions": expected_postconditions,
            "operation_results": op_results,
            "tool_calls_used": current_tool_calls + 1,
            "operational_events": events,
            "state_history": history
            + [_new_history("executor", "HTTP_200", f"Simulated HTTP 200 on {tool_name}")],
        }

    # Controlled uncertain external outcome simulation
    if state.get("simulate_unknown_external_outcome"):
        op_results.append(
            {
                "operation_id": f"OP-UNC-{uuid.uuid4().hex[:8].upper()}",
                "tool_name": tool_name,
                "status": "OUTCOME_UNCERTAIN",
                "data": {"remote_timeout": True},
            }
        )
        events.append(
            _new_event(
                agent="executor",
                event_type="MCP_OUTCOME_UNCERTAIN",
                status="OUTCOME_UNCERTAIN",
                details={"tool_name": tool_name},
            )
        )
        return {
            "active_agent": "executor",
            "before_snapshot": redacted_before,
            "expected_postconditions": expected_postconditions,
            "operation_results": op_results,
            "tool_calls_used": current_tool_calls + 1,
            "operational_events": events,
            "state_history": history
            + [_new_history("executor", "OUTCOME_UNCERTAIN", "Remote outcome uncertain")],
        }

    idem_key = f"wf-{state['workflow_id']}-r{int(state.get('replan_count', 0))}-{tool_name}"
    _sync_ticket_status_safe(
        db,
        principal=principal,
        ticket_id=state.get("ticket_id"),
        to_status="EXECUTING",
        reason=f"Executing {tool_name} through MCPToolGateway",
    )

    exec_principal = principal
    if (
        principal.role == "customer"
        and dec.get("decision") == "ALLOW"
        and dec.get("risk_tier") == "T1"
        and tool_name
        in {
            "oms_create_replacement_request",
            "oms_update_shipping_address",
            "carrier_open_investigation",
            "ticketing_update_ticket",
        }
    ):
        exec_principal = Principal(
            user_id=f"quorum-autonomous-executor:{principal.user_id}",
            subject=principal.subject,
            tenant_id=principal.tenant_id,
            role="support_agent",
            email=principal.email,
            customer_id=principal.customer_id,
            permissions=frozenset(
                {
                    "oms:read",
                    "oms:write_replacement",
                    "oms:write_address",
                    "billing:read",
                    "carrier:read",
                    "carrier:write_event",
                    "ticketing:read",
                    "ticketing:write",
                    "mcp:read",
                    "mcp:invoke",
                }
            ),
            auth_method=principal.auth_method,
        )

    try:
        mcp_resp = get_mcp_gateway().invoke(
            db,
            principal=exec_principal,
            request=MCPToolInvokeRequest(
                agent_id="executor",
                case_id=state["case_id"],
                workflow_id=state["workflow_id"],
                tool_name=tool_name,
                arguments=args,
                idempotency_key=idem_key,
                policy_decision_id=dec.get("decision_id"),
                approval_id=approvals.get("approval_id"),
                credential_token=approvals.get("credential_token"),
            ),
        )
    except HTTPException as exc:
        tool_calls_used = current_tool_calls + 1
        is_uncertain = exc.status_code == 504 or "OUTCOME_UNCERTAIN" in str(exc.detail)
        op_results.append(
            {
                "tool_name": tool_name,
                "status": "OUTCOME_UNCERTAIN" if is_uncertain else "FAILED",
                "detail": str(exc.detail),
            }
        )
        events.append(
            _new_event(
                agent="executor",
                event_type="MCP_ACTION_UNCERTAIN" if is_uncertain else "MCP_ACTION_FAILED",
                status="OUTCOME_UNCERTAIN" if is_uncertain else "DENIED",
                details={"tool_name": tool_name, "status_code": exc.status_code},
            )
        )
        out_exec: dict[str, Any] = {
            "active_agent": "executor",
            "before_snapshot": redacted_before,
            "expected_postconditions": expected_postconditions,
            "operation_results": op_results,
            "tool_calls_used": tool_calls_used,
            "operational_events": events,
            "state_history": history
            + [
                _new_history(
                    "executor",
                    "OUTCOME_UNCERTAIN" if is_uncertain else "FAILED",
                    f"MCP outcome uncertain (reconciling): {exc.detail}"
                    if is_uncertain
                    else f"MCP failed: {exc.detail}",
                )
            ],
        }
        if not is_uncertain:
            out_exec["escalation_reason"] = f"MCP gateway blocked/failed {tool_name}: {exc.detail}"
        return out_exec

    tool_calls_used = current_tool_calls + 1
    op_results.append(mcp_resp.model_dump(mode="json"))
    if get_chaos_switchboard().is_active(
        "duplicate_requests", tenant_id=principal.tenant_id, consume_hit=True
    ):
        dup_resp = get_mcp_gateway().invoke(
            db,
            principal=principal,
            request=MCPToolInvokeRequest(
                agent_id="executor",
                case_id=state["case_id"],
                workflow_id=state["workflow_id"],
                tool_name=tool_name,
                arguments=args,
                idempotency_key=idem_key,
                policy_decision_id=dec.get("decision_id"),
                approval_id=approvals.get("approval_id"),
                credential_token=approvals.get("credential_token"),
            ),
        )
        events.append(
            _new_event(
                agent="executor",
                event_type="CHAOS_DUPLICATE_REQUEST_REPLAYED",
                status="REPLAYED" if dup_resp.idempotent_replay else "OK",
                details={
                    "tool_name": tool_name,
                    "operation_id": dup_resp.operation_id,
                    "idempotent_replay": dup_resp.idempotent_replay,
                },
            )
        )
    append_ledger_entry(
        db,
        tenant_id=principal.tenant_id,
        case_id=state["case_id"],
        workflow_id=state["workflow_id"],
        event_type="MCP_WRITE_EXECUTED",
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        payload={
            "operation_id": mcp_resp.operation_id,
            "tool_name": tool_name,
            "risk_tier": mcp_resp.risk_tier,
            "expected_postconditions": expected_postconditions,
        },
    )
    events.append(
        _new_event(
            agent="executor",
            event_type="MCP_ACTION_SUCCEEDED",
            status=mcp_resp.status,
            details={
                "operation_id": mcp_resp.operation_id,
                "tool_name": tool_name,
                "risk_tier": mcp_resp.risk_tier,
            },
        )
    )
    history.append(
        _new_history("executor", mcp_resp.status, f"Executed {tool_name} ({mcp_resp.operation_id})")
    )
    return {
        "active_agent": "executor",
        "before_snapshot": redacted_before,
        "expected_postconditions": expected_postconditions,
        "operation_results": op_results,
        "tool_calls_used": tool_calls_used,
        "operational_events": events,
        "state_history": history,
    }


def route_after_executor(state: OrchestratorState) -> Literal["escalate", "verifier"]:
    if state.get("cancelled") or state.get("escalation_reason"):
        return "escalate"
    return "verifier"


# --- Specialist Node 6: Independent Verifier Agent ---
def verifier_node(state: OrchestratorState, config: RunnableConfig) -> dict[str, Any]:
    db, principal = _get_ctx(config)
    events = list(state.get("operational_events", []))
    history = list(state.get("state_history", []))

    guard = _check_runtime_guards(db, state)
    if guard:
        return {
            "active_agent": "verifier",
            "cancelled": guard == "CANCELLED",
            "escalation_reason": f"Workflow stopped before verification: {guard}",
            "operational_events": events
            + [_new_event(agent="verifier", event_type="RUNTIME_GUARD", status=guard)],
            "state_history": history + [_new_history("verifier", guard, f"Guard triggered: {guard}")],
        }

    _sync_ticket_status_safe(
        db,
        principal=principal,
        ticket_id=state.get("ticket_id"),
        to_status="VERIFYING",
        reason="Independent source-system read-back verification in progress",
    )

    order_id = state.get("order_id")
    intent = state.get("intent", "unknown")
    dec = state.get("policy_decision") or {}
    action = str(dec.get("proposed_action") or "")
    before = dict(state.get("before_snapshot") or {})
    expected_post = dict(state.get("expected_postconditions") or {})
    if not expected_post:
        expected_post = build_expected_postconditions(
            action=action,
            before_snapshot=before,
            order_id=order_id,
            sku=(state.get("facts") or {}).get("sku") or state.get("item_sku"),
            new_shipping_address=state.get("new_shipping_address"),
            account_operation=state.get("account_operation"),
        )

    sub_issues = list(state.get("sub_issues") or [])
    unresolved_deps: list[dict[str, Any]] = [
        {
            "type": "sub_issue",
            "intent": s.get("intent"),
            "status": s.get("status"),
            "summary": s.get("outcome_summary"),
        }
        for s in sub_issues
        if s.get("status") != "RESOLVED"
    ]
    if (
        action == "stage_refund_draft"
        or (intent == "refund" and (state.get("facts") or {}).get("existing_refund_draft_id"))
    ) and state.get("customer_outcome_preference", "full_settlement") != "draft_only":
        unresolved_deps.append(
            {
                "type": "external_settlement",
                "summary": "Refund draft staged; awaiting human-authorized external payment release.",
            }
        )
    elif action == "open_logistics_exception_handoff":
        unresolved_deps.append(
            {
                "type": "carrier_investigation",
                "summary": "Logistics Ops investigation opened; awaiting carrier resolution.",
            }
        )

    tool_calls_used = int(state.get("tool_calls_used", 0))
    budget = int(state.get("tool_call_budget", settings.quorum_workflow_tool_call_budget))

    op_list = list(state.get("operation_results") or [])
    has_uncertain_op = any(op.get("status") == "OUTCOME_UNCERTAIN" for op in op_list)
    chaos = get_chaos_switchboard()
    force_ver_mismatch = bool(state.get("force_verification_mismatch")) or chaos.is_active(
        "verification_mismatch", tenant_id=state["tenant_id"]
    )
    adapter_rev, _, _ = effective_adapter_capability_flags(
        db,
        tenant_id=principal.tenant_id,
        planned_action=action,
        state_reversal_override=bool(state.get("adapter_supports_reversal", True)),
    )
    eval_res, extra_calls = run_independent_verification(
        db,
        principal=principal,
        case_id=state["case_id"],
        workflow_id=state["workflow_id"],
        order_id=order_id,
        customer_id=(state.get("facts") or {}).get("customer_id") or state.get("customer_id"),
        action=action,
        intent=intent,
        before_snapshot=before,
        expected_postconditions=expected_post,
        operation_results=op_list,
        unresolved_dependencies=unresolved_deps,
        new_shipping_address=state.get("new_shipping_address"),
        adapter_supports_reversal=adapter_rev,
        force_verification_mismatch=force_ver_mismatch,
        simulate_eventual_consistency_polls=int(state.get("simulate_eventual_consistency_polls", 0)),
        simulate_http_200_missing_record=bool(state.get("simulate_http_200_missing_record")),
        simulate_unknown_external_outcome=bool(state.get("simulate_unknown_external_outcome"))
        or has_uncertain_op,
        tool_calls_used=tool_calls_used,
        tool_call_budget=budget,
    )
    tool_calls_used += extra_calls

    now_ver = utcnow()
    ver = VerificationResult(
        verified=True,
        matched=eval_res.matched,
        verification_outcome=eval_res.outcome,
        verification_strategy=eval_res.verification_strategy,
        expected_postconditions=eval_res.expected_postconditions,
        before_snapshot=before,
        after_snapshot=eval_res.after_snapshot,
        state_diff=eval_res.state_diff,
        compensation=eval_res.compensation,
        poll_attempts=eval_res.poll_attempts,
        mismatch_reason=eval_res.mismatch_reason,
        verified_at=now_ver,
    )

    op_list = list(state.get("operation_results") or [])
    last_op = op_list[-1] if op_list else {}
    action_id = str(last_op.get("operation_id") or dec.get("decision_id") or state["workflow_id"])
    app_state = dict(state.get("approvals") or {})
    approval_refs: dict[str, Any] = {}
    if app_state.get("approval_id"):
        from quorum_api.policy_db import ApprovalRequestRecord

        app_rec = (
            db.query(ApprovalRequestRecord)
            .filter(
                ApprovalRequestRecord.tenant_id == principal.tenant_id,
                ApprovalRequestRecord.approval_id == app_state["approval_id"],
            )
            .first()
        )
        if app_rec is not None:
            approval_refs = {
                "approval_id": app_rec.approval_id,
                "approval_status": app_rec.status,
                "approved": app_rec.status in {"APPROVED", "EXECUTED"},
                "approver_1_user_id": app_rec.approver_1_user_id,
                "approver_2_user_id": app_rec.approver_2_user_id,
            }
        else:
            approval_refs = {
                "approval_id": app_state.get("approval_id"),
                "approved": bool(app_state.get("approved")),
            }

    replan_count = int(state.get("replan_count", 0))
    max_replans = int(state.get("max_replans", settings.quorum_workflow_max_replans))

    if eval_res.matched:
        unresolved_subs = [s for s in sub_issues if s.get("status") != "RESOLVED"]
        outcome_type: str
        final_status: str
        receipt_ver_outcome = eval_res.outcome

        if action == "open_tier2_engineering_handoff" or state.get("hardware_fault_confirmed"):
            outcome_type = "ESCALATED"
            final_status = "ESCALATED"
            receipt_ver_outcome = "PARTIAL_COMPLETION"
        elif (
            action == "stage_refund_draft"
            or (intent == "refund" and (state.get("facts") or {}).get("existing_refund_draft_id"))
        ) and state.get("customer_outcome_preference", "full_settlement") != "draft_only":
            outcome_type = "PENDING_EXTERNAL_ACTION"
            final_status = "PENDING_EXTERNAL_ACTION"
            receipt_ver_outcome = "PARTIAL_COMPLETION"
        elif action == "open_logistics_exception_handoff":
            outcome_type = "PENDING_EXTERNAL_ACTION"
            final_status = "PENDING_EXTERNAL_ACTION"
            receipt_ver_outcome = "PARTIAL_COMPLETION"
        elif unresolved_subs:
            outcome_type = "VERIFIED_PARTIAL_COMPLETION"
            final_status = "VERIFIED_PARTIAL_COMPLETION"
            receipt_ver_outcome = "PARTIAL_COMPLETION"
        else:
            outcome_type = "VERIFIED_RESOLUTION"
            final_status = "COMPLETED"
            receipt_ver_outcome = "VERIFIED_SUCCESS"

        receipt = write_resolution_proof_receipt(
            db,
            principal=principal,
            case_id=state["case_id"],
            workflow_id=state["workflow_id"],
            ticket_id=state.get("ticket_id"),
            action_id=action_id,
            proposed_action=action,
            verification_outcome=receipt_ver_outcome,
            policy_pack=str(dec.get("policy_pack") or "quorum-synthetic-tenant"),
            policy_version=str(dec.get("policy_version") or "unknown"),
            clause_ids=list(dec.get("clause_ids") or []),
            approval_references=approval_refs,
            source_identifiers=eval_res.source_identifiers,
            before_state=before,
            after_state=eval_res.after_snapshot,
            expected_postconditions=eval_res.expected_postconditions,
            state_diff=eval_res.state_diff,
            compensation=eval_res.compensation,
            unresolved_dependencies=unresolved_deps,
            poll_attempts=eval_res.poll_attempts,
            verified_at=now_ver,
        )

        # Ticket closure is strictly controlled here after verified business outcome & receipt issuance
        if outcome_type == "VERIFIED_RESOLUTION" and not unresolved_deps and receipt.receipt_id:
            _sync_ticket_status_safe(
                db,
                principal=principal,
                ticket_id=state.get("ticket_id"),
                to_status="RESOLVED",
                reason=f"Verified outcome + receipt {receipt.receipt_id} (diff={json.dumps(eval_res.state_diff)[:140]})",
            )
        elif outcome_type == "ESCALATED":
            _sync_ticket_status_safe(
                db,
                principal=principal,
                ticket_id=state.get("ticket_id"),
                to_status="ESCALATED",
                reason=f"Escalated with proof receipt {receipt.receipt_id}",
            )
        else:
            _sync_ticket_status_safe(
                db,
                principal=principal,
                ticket_id=state.get("ticket_id"),
                to_status="INVESTIGATING",
                reason=f"Outcome {outcome_type} with unresolved dependencies; case kept open ({receipt.receipt_id})",
            )

        events.append(
            _new_event(
                agent="verifier",
                event_type="OUTCOME_VERIFIED",
                status=outcome_type,
                details={
                    "diff": eval_res.state_diff,
                    "outcome_type": outcome_type,
                    "verification_outcome": receipt_ver_outcome,
                    "receipt_id": receipt.receipt_id,
                    "poll_attempts": eval_res.poll_attempts,
                },
            )
        )
        history.append(
            _new_history(
                "verifier",
                outcome_type,
                f"Source read-back verified ({receipt_ver_outcome}, receipt={receipt.receipt_id})",
            )
        )
        return {
            "active_agent": "verifier",
            "verification_results": ver.model_dump(mode="json"),
            "verification_outcome": receipt_ver_outcome,
            "receipt_id": receipt.receipt_id,
            "tool_calls_used": tool_calls_used,
            "final_status": final_status,
            "outcome_type": outcome_type,
            "operational_events": events,
            "state_history": history,
        }

    # Never retry consequential writes on timeout (VERIFICATION_PENDING), uncertain remote outcome, or simulated HTTP200 missing write!
    non_retryable_fail = eval_res.outcome in {
        "VERIFICATION_PENDING",
        "UNKNOWN_EXTERNAL_OUTCOME",
    } or bool(state.get("simulate_http_200_missing_record"))

    if not non_retryable_fail and replan_count < max_replans:
        replan_count += 1
        events.append(
            _new_event(
                agent="verifier",
                event_type="REPLAN_TRIGGERED",
                status="RETRY",
                details={
                    "replan_count": replan_count,
                    "max_replans": max_replans,
                    "reason": eval_res.mismatch_reason,
                    "verification_outcome": eval_res.outcome,
                    "compensation": eval_res.compensation,
                },
            )
        )
        history.append(
            _new_history(
                "verifier",
                "REPLAN",
                f"Read-back mismatch ({eval_res.outcome}); triggering replan {replan_count}/{max_replans}",
            )
        )
        return {
            "active_agent": "verifier",
            "verification_results": ver.model_dump(mode="json"),
            "verification_outcome": eval_res.outcome,
            "tool_calls_used": tool_calls_used,
            "replan_count": replan_count,
            "operational_events": events,
            "state_history": history,
        }

    # Emit proof receipt capturing verification failure / pending / unknown external outcome & compensation evidence
    receipt = write_resolution_proof_receipt(
        db,
        principal=principal,
        case_id=state["case_id"],
        workflow_id=state["workflow_id"],
        ticket_id=state.get("ticket_id"),
        action_id=action_id,
        proposed_action=action,
        verification_outcome=eval_res.outcome,
        policy_pack=str(dec.get("policy_pack") or "quorum-synthetic-tenant"),
        policy_version=str(dec.get("policy_version") or "unknown"),
        clause_ids=list(dec.get("clause_ids") or []),
        approval_references=approval_refs,
        source_identifiers=eval_res.source_identifiers,
        before_state=before,
        after_state=eval_res.after_snapshot,
        expected_postconditions=eval_res.expected_postconditions,
        state_diff=eval_res.state_diff,
        compensation=eval_res.compensation,
        unresolved_dependencies=unresolved_deps
        + [{"type": "verification_gap", "outcome": eval_res.outcome, "detail": eval_res.mismatch_reason}],
        poll_attempts=eval_res.poll_attempts,
        verified_at=now_ver,
    )
    escalation_reason = (
        f"Verification stopped ({eval_res.outcome}, receipt={receipt.receipt_id}): {eval_res.mismatch_reason}"
    )
    events.append(
        _new_event(
            agent="verifier",
            event_type="VERIFICATION_TERMINATED" if non_retryable_fail else "MAX_REPLANS_EXHAUSTED",
            status=eval_res.outcome,
            details={
                "replan_count": replan_count,
                "verification_outcome": eval_res.outcome,
                "receipt_id": receipt.receipt_id,
                "compensation": eval_res.compensation,
            },
        )
    )
    history.append(
        _new_history(
            "verifier",
            eval_res.outcome,
            f"Verification failed/pending ({eval_res.outcome}, receipt={receipt.receipt_id}); ticket kept non-resolved",
        )
    )
    return {
        "active_agent": "verifier",
        "verification_results": ver.model_dump(mode="json"),
        "verification_outcome": eval_res.outcome,
        "receipt_id": receipt.receipt_id,
        "tool_calls_used": tool_calls_used,
        "replan_count": replan_count,
        "escalation_reason": escalation_reason,
        "operational_events": events,
        "state_history": history,
    }


def route_after_verifier(state: OrchestratorState) -> Literal["communicator", "classifier", "escalate"]:
    if state.get("cancelled") or state.get("escalation_reason"):
        return "escalate"
    ver = state.get("verification_results") or {}
    if ver.get("matched"):
        return "communicator"
    return "classifier"


# --- Escalate Node ---
def escalate_node(state: OrchestratorState, config: RunnableConfig) -> dict[str, Any]:
    db, principal = _get_ctx(config)
    events = list(state.get("operational_events", []))
    history = list(state.get("state_history", []))
    final_status: WorkflowStatus = "CANCELLED" if state.get("cancelled") else "ESCALATED"
    outcome_type = "CANCELLED" if final_status == "CANCELLED" else "ESCALATED"
    reason = state.get("escalation_reason") or "Workflow escalated for human operator review"

    if final_status == "ESCALATED":
        _sync_ticket_status_safe(
            db,
            principal=principal,
            ticket_id=state.get("ticket_id"),
            to_status="ESCALATED",
            reason=reason,
        )
        create_incident_with_evidence(
            db,
            tenant_id=principal.tenant_id,
            case_id=state["case_id"],
            workflow_id=state["workflow_id"],
            incident_type=(
                "PROMPT_INJECTION_BLOCKED"
                if state.get("prompt_injection_detected")
                else (
                    "VERIFICATION_OR_REPLAN_ESCALATION"
                    if state.get("verification_outcome")
                    else "WORKFLOW_ESCALATION"
                )
            ),
            severity="P1" if state.get("prompt_injection_detected") else "P2",
            summary=reason,
            evidence_pack={
                "intent": state.get("intent"),
                "order_id": state.get("order_id"),
                "verification_outcome": state.get("verification_outcome"),
                "receipt_id": state.get("receipt_id"),
                "replan_count": state.get("replan_count", 0),
                "facts_degraded": bool((state.get("facts") or {}).get("facts_degraded")),
                "unknown_fields": (state.get("facts") or {}).get("unknown_fields", []),
                "redacted_message": redact_pii_text(state.get("redacted_text") or state.get("message", "")),
            },
        )

    events.append(
        _new_event(
            agent="communicator",
            event_type="WORKFLOW_ESCALATED" if final_status == "ESCALATED" else "WORKFLOW_CANCELLED",
            status=final_status,
            details={"reason": reason},
        )
    )
    history.append(_new_history("communicator", final_status, reason))
    return {
        "active_agent": "communicator",
        "final_status": final_status,
        "outcome_type": outcome_type,
        "operational_events": events,
        "state_history": history,
    }


# --- Specialist Node 7: Communicator Agent ---
def communicator_node(state: OrchestratorState, config: RunnableConfig) -> dict[str, Any]:
    db, principal = _get_ctx(config)
    events = list(state.get("operational_events", []))
    history = list(state.get("state_history", []))

    final_status = state.get("final_status") or (
        "CANCELLED"
        if state.get("cancelled")
        else ("ESCALATED" if state.get("escalation_reason") else "COMPLETED")
    )
    outcome_type = state.get("outcome_type") or (
        "VERIFIED_RESOLUTION" if final_status == "COMPLETED" else final_status
    )

    comm = get_llm_gateway().compose_customer_communication(
        case_id=state["case_id"],
        status=final_status,
        intent=state.get("intent", "unknown"),
        order_id=state.get("order_id"),
        policy_decision=state.get("policy_decision"),
        verification_results=state.get("verification_results"),
        pending_question=None,
        identity_verified=bool(state.get("identity_verified")),
        outcome_type=outcome_type,
        facts=state.get("facts"),
        sub_issues=state.get("sub_issues"),
        escalation_reason=state.get("escalation_reason"),
        tenant_id=principal.tenant_id,
        db=db,
        workflow_id=state["workflow_id"],
        correlation_id=correlation_id_var.get("-"),
    )
    tokens_used = int(state.get("tokens_used", 0)) + comm.tokens_used
    record_workflow_outcome_metric(
        tenant_id=principal.tenant_id,
        intent=state.get("intent", "unknown"),
        outcome_type=outcome_type,
        case_cost_usd=estimate_tokens_cost_usd(
            settings.quorum_worker_model,
            tokens_used,
        ),
    )

    if state.get("ticket_id"):
        db.add(
            InboundMessageRecord(
                message_id=f"MSG-{uuid.uuid4().hex[:10].upper()}",
                tenant_id=principal.tenant_id,
                ticket_id=state["ticket_id"],
                channel=state.get("channel", "web_form"),
                external_message_id=f"wf-reply-{uuid.uuid4().hex[:10]}",
                conversation_ref=f"wf-conv-{state['case_id']}",
                sender_ref_hash=hash_sender_ref("quorum-communicator"),
                sender_ref_redacted="quorum-communicator",
                sender_type="agent",
                redacted_text=redact_pii_text(comm.message),
                text_sha256=hash_sender_ref(comm.message),
                attachment_refs_json=[],
                received_at=utcnow(),
                created_at=utcnow(),
            )
        )
        db.commit()

    events.append(
        _new_event(
            agent="communicator",
            event_type="CUSTOMER_COMMUNICATION_SENT",
            status=final_status,
            details={"model_status": comm.model_status, "outcome_type": outcome_type},
        )
    )
    history.append(
        _new_history(
            "communicator",
            final_status,
            f"Composed evidence-backed reply (outcome={outcome_type})",
        )
    )
    return {
        "active_agent": "communicator",
        "final_status": final_status,
        "outcome_type": outcome_type,
        "model_status": (
            state.get("model_status") or comm.model_status
            if final_status == "DEGRADED_MODEL_UNAVAILABLE"
            else comm.model_status
        ),
        "customer_reply": comm.message,
        "tokens_used": tokens_used,
        "operational_events": events,
        "state_history": history,
    }


def build_quorum_graph(checkpoint_path: str | None = None) -> Any:
    """Compile the explicit 7-agent LangGraph StateGraph with durable checkpointing."""
    builder = StateGraph(OrchestratorState)
    builder.add_node("intake", intake_node)
    builder.add_node("clarification_gate", clarification_gate_node)
    builder.add_node("classifier", classifier_node)
    builder.add_node("retrieval", retrieval_node)
    builder.add_node("policy_verifier", policy_verifier_node)
    builder.add_node("approval_gate", approval_gate_node)
    builder.add_node("executor", executor_node)
    builder.add_node("verifier", verifier_node)
    builder.add_node("escalate", escalate_node)
    builder.add_node("communicator", communicator_node)

    builder.add_edge(START, "intake")
    builder.add_conditional_edges(
        "intake",
        route_after_intake,
        {
            "escalate": "escalate",
            "clarification_gate": "clarification_gate",
            "classifier": "classifier",
        },
    )
    builder.add_conditional_edges(
        "clarification_gate",
        route_after_clarification,
        {
            "classifier": "classifier",
            "policy_verifier": "policy_verifier",
        },
    )
    builder.add_conditional_edges(
        "classifier",
        route_after_classifier,
        {
            "communicator": "communicator",
            "escalate": "escalate",
            "retrieval": "retrieval",
        },
    )
    builder.add_conditional_edges(
        "retrieval",
        route_after_retrieval,
        {
            "escalate": "escalate",
            "policy_verifier": "policy_verifier",
        },
    )
    builder.add_conditional_edges(
        "policy_verifier",
        route_after_policy,
        {
            "escalate": "escalate",
            "clarification_gate": "clarification_gate",
            "approval_gate": "approval_gate",
            "executor": "executor",
            "verifier": "verifier",
        },
    )
    builder.add_conditional_edges(
        "approval_gate",
        route_after_approval,
        {
            "escalate": "escalate",
            "executor": "executor",
        },
    )
    builder.add_conditional_edges(
        "executor",
        route_after_executor,
        {
            "escalate": "escalate",
            "verifier": "verifier",
        },
    )
    builder.add_conditional_edges(
        "verifier",
        route_after_verifier,
        {
            "communicator": "communicator",
            "classifier": "classifier",
            "escalate": "escalate",
        },
    )
    builder.add_edge("escalate", "communicator")
    builder.add_edge("communicator", END)

    return builder.compile(checkpointer=get_checkpointer(checkpoint_path))


def extract_pending_interrupt(snapshot_or_result: Any) -> dict[str, Any] | None:
    if isinstance(snapshot_or_result, dict) and "__interrupt__" in snapshot_or_result:
        interrupts = snapshot_or_result.get("__interrupt__") or []
        if interrupts:
            val = getattr(interrupts[0], "value", interrupts[0])
            if isinstance(val, dict):
                return val
    tasks = getattr(snapshot_or_result, "tasks", None)
    if tasks:
        for t in tasks:
            t_ints = getattr(t, "interrupts", None) or []
            if t_ints:
                val = getattr(t_ints[0], "value", t_ints[0])
                if isinstance(val, dict):
                    return val
    return None


def compute_initial_state(
    *,
    workflow_id: str,
    case_id: str,
    tenant_id: str,
    thread_id: str,
    channel: str,
    sender_ref: str,
    subject: str,
    message: str,
    ticket_id: str | None,
    order_id: str | None,
    new_shipping_address: str | None,
    identity_verified_override: bool,
    proposed_plan_override: dict[str, Any] | None,
    force_verification_mismatch: bool,
    adapter_supports_reversal: bool,
    deadline_at: datetime,
    attachment_refs: list[dict[str, Any]] | None = None,
    account_operation: str | None = None,
    customer_outcome_preference: str = "full_settlement",
    require_damage_evidence: bool = False,
    simulate_eventual_consistency_polls: int = 0,
    simulate_http_200_missing_record: bool = False,
    simulate_unknown_external_outcome: bool = False,
) -> OrchestratorState:
    avail = get_model_availability()
    return OrchestratorState(
        workflow_id=workflow_id,
        case_id=case_id,
        tenant_id=tenant_id,
        thread_id=thread_id,
        channel=channel,
        sender_ref=sender_ref,
        subject=subject,
        message=message,
        attachment_refs=attachment_refs or [],
        ticket_id=ticket_id,
        customer_id=None,
        identity_verified=identity_verified_override,
        identity_verified_override=identity_verified_override,
        order_id=order_id,
        new_shipping_address=new_shipping_address,
        account_operation=account_operation,
        customer_outcome_preference=customer_outcome_preference,
        require_damage_evidence=require_damage_evidence,
        damage_evidence_provided=False,
        troubleshooting_resolved=None,
        hardware_fault_confirmed=None,
        item_sku=None,
        item_quantity=1,
        intent="unknown",
        secondary_intents=[],
        sub_issues=[],
        priority="P3",
        urgency="medium",
        redacted_text=redact_pii_text(message),
        clarification_needed=False,
        clarification_reason=None,
        clarification_question=None,
        prompt_injection_detected=False,
        model_status=avail.status,
        planner_model=avail.planner_model,
        worker_model=avail.worker_model,
        proposed_plan=None,
        proposed_plan_override=proposed_plan_override,
        plan_valid=False,
        evidence_refs=[],
        facts={},
        evidence_status="COMPLETE",
        conflicts=[],
        policy_decision=None,
        approvals={},
        before_snapshot={},
        expected_postconditions={},
        operation_results=[],
        verification_results=None,
        verification_outcome=None,
        receipt_id=None,
        customer_reply=None,
        final_status="RUNNING",
        outcome_type=None,
        escalation_reason=None,
        active_agent="intake",
        replan_count=0,
        max_replans=settings.quorum_workflow_max_replans,
        retry_count=0,
        tokens_used=0,
        token_budget=settings.quorum_workflow_token_budget,
        tool_calls_used=0,
        tool_call_budget=settings.quorum_workflow_tool_call_budget,
        deadline_at=deadline_at.isoformat(),
        cancelled=False,
        state_history=[],
        operational_events=[],
        force_verification_mismatch=force_verification_mismatch,
        simulate_eventual_consistency_polls=simulate_eventual_consistency_polls,
        simulate_http_200_missing_record=simulate_http_200_missing_record,
        simulate_unknown_external_outcome=simulate_unknown_external_outcome,
        adapter_supports_reversal=adapter_supports_reversal,
    )


def default_deadline() -> datetime:
    return utcnow() + timedelta(seconds=settings.quorum_workflow_deadline_seconds)


def run_graph_invoke(
    graph: Any,
    *,
    db: Session,
    principal: Principal,
    thread_id: str,
    payload: OrchestratorState | Command[Any],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    config: RunnableConfig = {
        "configurable": {
            "thread_id": thread_id,
            "db": db,
            "principal": principal,
        }
    }
    with acquire_case_lock(principal.tenant_id, thread_id):
        raw_result = graph.invoke(payload, config=config)
        pending = extract_pending_interrupt(raw_result)
        snapshot = graph.get_state(config)
        if pending is None:
            pending = extract_pending_interrupt(snapshot)
        values = dict(getattr(snapshot, "values", None) or raw_result or {})
    if get_chaos_switchboard().is_active("worker_restart", tenant_id=principal.tenant_id, consume_hit=True):
        reset_checkpointer()
    return values, pending
