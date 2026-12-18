from __future__ import annotations

import hashlib
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import utcnow
from quorum_api.intake.intake_agent import hash_sender_ref
from quorum_api.intake_db import InboundMessageRecord, IntakeTicketRecord
from quorum_api.mcp_db import MCPOperationRecord
from quorum_api.orchestrator import (
    build_quorum_graph,
    compute_initial_state,
    default_deadline,
    get_model_availability,
    run_graph_invoke,
)
from quorum_api.orchestrator_db import WorkflowRunRecord
from quorum_api.policy import approve_request
from quorum_api.policy.evaluator import canonical_json_hash
from quorum_api.policy_db import ApprovalRequestRecord, PolicyDecisionRecord
from quorum_api.routes_workflows import _sync_record_from_graph
from quorum_api.sandbox_db import SandboxOMSReplacement
from quorum_api.security.rbac import ROLE_PERMISSIONS, Principal
from quorum_api.verification import append_ledger_entry, write_resolution_proof_receipt


def seed_demo_showcase_cases(db: Session, *, tenant_id: str | None = None) -> dict[str, Any]:
    """
    Seed exactly TWO realistic development/demo showcase cases for Priya Nair (CUST-1001):
      - QRM-1001: Damaged ProBook X15 Laptop (#8841, INR 54,990) -> Resolved with verified proof receipt.
      - QRM-1002: High-value ThunderDock TB4 Pro refund (#8861, INR 14,900) -> Awaiting Dual Approval
        (real LangGraph checkpoint paused at T2 approval_gate with 1st Finance Approver signature recorded).
    """
    tid = tenant_id or settings.quorum_sandbox_default_tenant
    existing = (
        db.query(WorkflowRunRecord)
        .filter(WorkflowRunRecord.tenant_id == tid, WorkflowRunRecord.case_id.in_(["QRM-1001", "QRM-1002"]))
        .count()
    )
    if existing > 0:
        return {"tenant_id": tid, "seeded": False, "reason": "demo_cases_already_present"}

    now = utcnow()
    avail = get_model_availability()
    agent_principal = Principal(
        user_id="USR-AGENT-1",
        subject="sub-agent-1",
        tenant_id=tid,
        role="support_agent",
        email="agent1@quorum.local",
        customer_id=None,
        permissions=ROLE_PERMISSIONS["support_agent"],
        auth_method="oidc_jwt",
    )
    fin1_principal = Principal(
        user_id="USR-FIN-1",
        subject="sub-fin-1",
        tenant_id=tid,
        role="finance_approver",
        email="finance1@quorum.local",
        customer_id=None,
        permissions=ROLE_PERMISSIONS["finance_approver"],
        auth_method="oidc_jwt",
    )

    # ------------------------------------------------------------------
    # CASE 1: QRM-1001 — Damaged Laptop Replacement (#8841, INR 54,990)
    # ------------------------------------------------------------------
    ts_start_1 = now - timedelta(minutes=45)
    ts_verified_1 = now - timedelta(minutes=38)

    tkt1 = IntakeTicketRecord(
        ticket_id="TKT-QRM-1001",
        tenant_id=tid,
        master_ticket_id=None,
        customer_id="CUST-1001",
        identity_verified=True,
        order_id="#8841",
        primary_channel="web_form",
        linked_channels_json=["web_form"],
        linked_ticket_ids_json=[],
        subject="Damaged screen on ProBook X15 Laptop (#8841)",
        status="RESOLVED",
        priority="P2",
        urgency="high",
        primary_intent="damaged_item",
        secondary_intents_json=[],
        is_multi_intent=False,
        confidence=0.96,
        risk_indicators_json=["physical_damage_evidence_verified"],
        prompt_injection_detected=False,
        clarification_needed=False,
        clarification_question=None,
        duplicate_review_status="NONE",
        intake_snapshot_json={"order_id": "#8841", "customer_id": "CUST-1001", "channel": "web_form"},
        classification_snapshot_json={
            "primary_intent": "damaged_item",
            "priority": "P2",
            "confidence": 0.96,
        },
        sla_first_response_due_at=ts_start_1 + timedelta(minutes=30),
        sla_first_responded_at=ts_start_1 + timedelta(minutes=1),
        sla_resolution_due_at=ts_start_1 + timedelta(hours=8),
        resolved_at=ts_verified_1,
        last_customer_activity_at=ts_start_1,
        created_at=ts_start_1,
        updated_at=ts_verified_1,
    )
    db.add(tkt1)
    db.flush()

    msg1_txt = (
        "My ProBook X15 Laptop from order #8841 arrived with a cracked screen. Photo evidence attached."
    )
    db.add(
        InboundMessageRecord(
            message_id="MSG-QRM-1001",
            tenant_id=tid,
            ticket_id="TKT-QRM-1001",
            channel="web_form",
            external_message_id="demo-ext-qrm-1001",
            conversation_ref="conv-qrm-1001",
            sender_ref_hash=hash_sender_ref("priya.nair@example.invalid"),
            sender_ref_redacted="p***@example.invalid",
            sender_type="customer",
            redacted_text=msg1_txt,
            text_sha256=hashlib.sha256(msg1_txt.encode("utf-8")).hexdigest(),
            attachment_refs_json=[],
            received_at=ts_start_1,
            created_at=ts_start_1,
        )
    )

    rep1 = SandboxOMSReplacement(
        replacement_id="REP-QRM-1001",
        tenant_id=tid,
        order_id="#8841",
        ticket_id="TKT-QRM-1001",
        customer_id="CUST-1001",
        sku="SKU-LAP-X15",
        quantity=1,
        reason="Damaged ProBook X15 Laptop screen verified under demo case QRM-1001",
        status="CREATED",
        tracking_id="TRK-REP-QRM1001",
        idempotency_key="demo-qrm-1001-rep",
        version=1,
        created_at=ts_verified_1 - timedelta(seconds=10),
        updated_at=ts_verified_1,
    )
    db.add(rep1)

    pol1_params = {
        "order_id": "#8841",
        "customer_id": "CUST-1001",
        "sku": "SKU-LAP-X15",
        "quantity": 1,
    }
    pol1_snap = {"order_id": "#8841", "order_status": "DELIVERED", "days_since_delivery": 2}
    pol1 = PolicyDecisionRecord(
        decision_id="POL-QRM-1001",
        tenant_id=tid,
        case_id="QRM-1001",
        ticket_id="TKT-QRM-1001",
        intent_category="damaged_item",
        decision="ALLOW",
        policy_pack="quorum-synthetic-tenant",
        policy_version="2026.12-synthetic-v1",
        rule_id="§4.2-damaged-product-replacement",
        clause_ids_json=["§4.2"],
        evaluated_conditions_json=[
            {"expression": "identity_verified == true", "passed": True, "detail": "CRM identity verified."},
            {
                "expression": "days_since_delivery <= damage_replacement_window_days",
                "passed": True,
                "detail": "Delivered 2 days ago (within 7-day replacement window).",
            },
            {
                "expression": "order_status in ['delivered', 'partially_delivered']",
                "passed": True,
                "detail": "OMS order #8841 status is DELIVERED.",
            },
        ],
        evidence_refs_json=[
            {
                "source": "oms",
                "record_id": "#8841",
                "provenance": "authoritative_oms",
                "summary": "Order DELIVERED",
            },
            {
                "source": "knowledge_base",
                "record_id": "KBDOC-QRM",
                "provenance": "tenant_kb",
                "summary": "Clause §4.2",
            },
        ],
        risk_tier="T1",
        proposed_action="create_replacement_request",
        parameters_json=pol1_params,
        parameters_hash=canonical_json_hash(pol1_params),
        source_state_snapshot_json=pol1_snap,
        source_state_hash=canonical_json_hash(pol1_snap),
        required_roles_json=[],
        requires_dual_approval=False,
        is_synthetic_policy=True,
        untrusted_llm_proposal_ignored=False,
        reasons_json=[
            "Replacement permitted under synthetic policy clause §4.2 with verified source evidence."
        ],
        evaluated_at=ts_start_1 + timedelta(seconds=3),
        expires_at=now + timedelta(days=30),
    )
    db.add(pol1)
    db.flush()

    op1 = MCPOperationRecord(
        operation_id="MCPOP-QRM-1001",
        tenant_id=tid,
        case_id="QRM-1001",
        workflow_id="WF-QRM-1001",
        agent_id="executor",
        actor_user_id="USR-AGENT-1",
        actor_role="support_agent",
        tool_name="oms_create_replacement_request",
        risk_tier="T1",
        policy_decision_id="POL-QRM-1001",
        approval_id=None,
        idempotency_key="demo-qrm-1001-rep",
        request_hash=canonical_json_hash({"tool": "oms_create_replacement_request", "args": pol1_params}),
        redacted_input_json={"order_id": "#8841", "sku": "SKU-LAP-X15", "quantity": 1},
        redacted_output_json={
            "replacement_id": "REP-QRM-1001",
            "tracking_id": "TRK-REP-QRM1001",
            "status": "CREATED",
        },
        status="SUCCEEDED",
        verification_strategy="bounded_poll_source_read_back",
        latency_ms=42,
        created_at=ts_verified_1 - timedelta(seconds=8),
        updated_at=ts_verified_1 - timedelta(seconds=8),
    )
    db.add(op1)
    db.flush()

    before_1 = {"order_id": "#8841", "order_status": "DELIVERED", "replacement_count": 0}
    after_1 = {
        "order_id": "#8841",
        "customer_id": "CUST-1001",
        "order_status": "DELIVERED",
        "total_minor": 5499000,
        "currency": "INR",
        "sku": "SKU-LAP-X15",
        "replacement_count": 1,
        "replacement_id": "REP-QRM-1001",
        "replacement_status": "CREATED",
        "tracking_id": "TRK-REP-QRM1001",
    }
    expected_1 = {
        "replacement_status": "CREATED",
        "min_replacement_count": 1,
        "order_id": "#8841",
        "sku": "SKU-LAP-X15",
    }
    diff_1 = {"replacement_count": "0 -> 1", "replacement_id": "REP-QRM-1001"}
    rcpt1 = write_resolution_proof_receipt(
        db,
        principal=agent_principal,
        case_id="QRM-1001",
        workflow_id="WF-QRM-1001",
        ticket_id="TKT-QRM-1001",
        action_id="MCPOP-QRM-1001",
        proposed_action="create_replacement_request",
        verification_outcome="VERIFIED_SUCCESS",
        policy_pack="quorum-synthetic-tenant",
        policy_version="2026.12-synthetic-v1",
        clause_ids=["§4.2"],
        approval_references={"decision_id": "POL-QRM-1001"},
        source_identifiers={
            "order_id": "#8841",
            "customer_id": "CUST-1001",
            "replacement_id": "REP-QRM-1001",
            "tracking_id": "TRK-REP-QRM1001",
        },
        before_state=before_1,
        after_state=after_1,
        expected_postconditions=expected_1,
        state_diff=diff_1,
        compensation={"status": "NONE_REQUIRED"},
        unresolved_dependencies=[],
        poll_attempts=1,
        verified_at=ts_verified_1,
    )

    events_1 = [
        {
            "event_id": "EVT-QRM-1001-1",
            "agent": "intake",
            "event_type": "INTAKE_NORMALIZED",
            "status": "OK",
            "timestamp": (ts_start_1 + timedelta(seconds=1)).isoformat(),
            "details": {"ticket_id": "TKT-QRM-1001", "order_id": "#8841", "identity_verified": True},
        },
        {
            "event_id": "EVT-QRM-1001-2",
            "agent": "classifier",
            "event_type": "PLAN_GENERATED",
            "status": "OK",
            "timestamp": (ts_start_1 + timedelta(seconds=2)).isoformat(),
            "details": {"intent": "damaged_item", "priority": "P2"},
        },
        {
            "event_id": "EVT-QRM-1001-3",
            "agent": "retrieval",
            "event_type": "EVIDENCE_COLLECTED",
            "status": "COMPLETE",
            "timestamp": (ts_start_1 + timedelta(seconds=3)).isoformat(),
            "details": {"order_id": "#8841", "clauses": ["§4.2"]},
        },
        {
            "event_id": "EVT-QRM-1001-4",
            "agent": "policy_verifier",
            "event_type": "POLICY_EVALUATED",
            "status": "ALLOW",
            "timestamp": (ts_start_1 + timedelta(seconds=4)).isoformat(),
            "details": {"risk_tier": "T1", "decision": "ALLOW", "clauses": ["§4.2"]},
        },
        {
            "event_id": "EVT-QRM-1001-5",
            "agent": "executor",
            "event_type": "MCP_ACTION_EXECUTED",
            "status": "SUCCEEDED",
            "timestamp": (ts_verified_1 - timedelta(seconds=8)).isoformat(),
            "details": {"tool_name": "oms_create_replacement_request", "replacement_id": "REP-QRM-1001"},
        },
        {
            "event_id": "EVT-QRM-1001-6",
            "agent": "verifier",
            "event_type": "PROOF_VERIFIED",
            "status": "VERIFIED_SUCCESS",
            "timestamp": (ts_verified_1 - timedelta(seconds=2)).isoformat(),
            "details": {"receipt_id": rcpt1.receipt_id, "replacement_id": "REP-QRM-1001"},
        },
        {
            "event_id": "EVT-QRM-1001-7",
            "agent": "communicator",
            "event_type": "RESPONSE_SENT",
            "status": "COMPLETED",
            "timestamp": ts_verified_1.isoformat(),
            "details": {"outcome_type": "VERIFIED_RESOLUTION"},
        },
    ]

    wf1 = WorkflowRunRecord(
        workflow_id="WF-QRM-1001",
        case_id="QRM-1001",
        tenant_id=tid,
        thread_id="thr-WF-QRM-1001",
        status="COMPLETED",
        outcome_type="VERIFIED_RESOLUTION",
        active_agent="communicator",
        intent="damaged_item",
        priority="P2",
        order_id="#8841",
        model_status=avail.status,
        planner_model=avail.planner_model,
        worker_model=avail.worker_model,
        replan_count=0,
        retry_count=0,
        tokens_used=420,
        token_budget=settings.quorum_workflow_token_budget,
        tool_calls_used=3,
        tool_call_budget=settings.quorum_workflow_tool_call_budget,
        deadline_at=ts_start_1 + timedelta(hours=4),
        cancelled=False,
        customer_reply=(
            "Replacement initiated successfully. Replacement REP-QRM-1001 (tracking TRK-REP-QRM1001) "
            "for your ProBook X15 Laptop on Order #8841 (₹54,990) has been executed via MCP and "
            f"independently verified ({rcpt1.receipt_id})."
        ),
        operational_events_json=events_1,
        state_snapshot_json={
            "ticket_id": "TKT-QRM-1001",
            "customer_id": "CUST-1001",
            "identity_verified": True,
            "secondary_intents": [],
            "sub_issues": [],
            "evidence_refs": pol1.evidence_refs_json,
            "proposed_plan": {
                "plan_id": "PLN-QRM-1001",
                "intent": "damaged_item",
                "priority": "P2",
                "steps": [
                    {
                        "step_id": "s1",
                        "agent": "retrieval",
                        "action": "collect_oms_kb_evidence",
                        "rationale": "Fetch #8841",
                    },
                    {
                        "step_id": "s2",
                        "agent": "policy_verifier",
                        "action": "evaluate_replacement",
                        "rationale": "Verify §4.2",
                    },
                    {
                        "step_id": "s3",
                        "agent": "executor",
                        "action": "create_replacement_request",
                        "rationale": "Create replacement",
                    },
                ],
                "rationale": "Standard verified replacement workflow for damaged laptop order #8841.",
            },
            "policy_decision": {
                "decision_id": "POL-QRM-1001",
                "tenant_id": tid,
                "case_id": "QRM-1001",
                "ticket_id": "TKT-QRM-1001",
                "decision": "ALLOW",
                "policy_pack": "quorum-synthetic-tenant",
                "policy_version": "2026.12-synthetic-v1",
                "rule_id": "§4.2-damaged-product-replacement",
                "clause_ids": ["§4.2"],
                "evaluated_conditions": pol1.evaluated_conditions_json,
                "evidence_refs": pol1.evidence_refs_json,
                "risk_tier": "T1",
                "proposed_action": "create_replacement_request",
                "parameters_hash": pol1.parameters_hash,
                "required_approval_roles": [],
                "requires_dual_approval": False,
                "is_synthetic_policy": True,
                "untrusted_llm_proposal_ignored": False,
                "reasons": pol1.reasons_json,
                "evaluated_at": pol1.evaluated_at.isoformat(),
                "expires_at": pol1.expires_at.isoformat(),
            },
            "approvals": {},
            "operation_results": [
                {
                    "operation_id": "MCPOP-QRM-1001",
                    "tool_name": "oms_create_replacement_request",
                    "status": "SUCCEEDED",
                    "data": op1.redacted_output_json,
                }
            ],
            "verification_results": {
                "verified": True,
                "matched": True,
                "verification_outcome": "VERIFIED_SUCCESS",
                "verification_strategy": "bounded_poll_source_read_back",
                "expected_postconditions": expected_1,
                "before_snapshot": before_1,
                "after_snapshot": after_1,
                "state_diff": diff_1,
                "compensation": {"status": "NONE_REQUIRED"},
                "poll_attempts": 1,
                "mismatch_reason": None,
                "verified_at": ts_verified_1.isoformat(),
            },
            "verification_outcome": "VERIFIED_SUCCESS",
            "receipt_id": rcpt1.receipt_id,
            "facts_degraded": False,
            "degraded_sources": [],
            "unknown_fields": [],
            "evidence_status": "COMPLETE",
            "prompt_injection_detected": False,
            "pending_interrupt": None,
            "state_history": [
                {
                    "agent": "intake",
                    "status": "OK",
                    "note": "Normalized QRM-1001 (#8841)",
                    "timestamp": ts_start_1.isoformat(),
                },
                {
                    "agent": "classifier",
                    "status": "OK",
                    "note": "Intent=damaged_item",
                    "timestamp": ts_start_1.isoformat(),
                },
                {
                    "agent": "retrieval",
                    "status": "COMPLETE",
                    "note": "Retrieved OMS #8841 and Clause §4.2",
                    "timestamp": ts_start_1.isoformat(),
                },
                {
                    "agent": "policy_verifier",
                    "status": "ALLOW",
                    "note": "Permitted T1 replacement (§4.2)",
                    "timestamp": ts_start_1.isoformat(),
                },
                {
                    "agent": "executor",
                    "status": "SUCCEEDED",
                    "note": "Created REP-QRM-1001 via MCP",
                    "timestamp": ts_verified_1.isoformat(),
                },
                {
                    "agent": "verifier",
                    "status": "VERIFIED_RESOLUTION",
                    "note": f"Read-back verified ({rcpt1.receipt_id})",
                    "timestamp": ts_verified_1.isoformat(),
                },
                {
                    "agent": "communicator",
                    "status": "COMPLETED",
                    "note": "Replacement initiated successfully.",
                    "timestamp": ts_verified_1.isoformat(),
                },
            ],
            "escalation_reason": None,
        },
        created_at=ts_start_1,
        updated_at=ts_verified_1,
    )
    db.add(wf1)
    db.flush()

    # ------------------------------------------------------------------
    # CASE 2: QRM-1002 — High-Value Refund (#8861, ThunderDock TB4 Pro, INR 14,900)
    # ------------------------------------------------------------------
    wf2_id = "WF-QRM-1002"
    thread2_id = f"thr-{wf2_id}"
    deadline2 = default_deadline()
    wf2 = WorkflowRunRecord(
        workflow_id=wf2_id,
        case_id="QRM-1002",
        tenant_id=tid,
        thread_id=thread2_id,
        status="RUNNING",
        active_agent="intake",
        model_status=avail.status,
        planner_model=avail.planner_model,
        worker_model=avail.worker_model,
        replan_count=0,
        retry_count=0,
        tokens_used=0,
        token_budget=settings.quorum_workflow_token_budget,
        tool_calls_used=0,
        tool_call_budget=settings.quorum_workflow_tool_call_budget,
        deadline_at=deadline2,
        cancelled=False,
    )
    db.add(wf2)
    db.flush()

    initial2 = compute_initial_state(
        workflow_id=wf2_id,
        case_id="QRM-1002",
        tenant_id=tid,
        thread_id=thread2_id,
        channel="web_form",
        sender_ref="priya.nair@example.invalid",
        subject="High-value refund request for ThunderDock TB4 Pro (#8861)",
        message="Please stage a full refund of ₹14,900 for my ThunderDock TB4 Pro on order #8861.",
        ticket_id=None,
        order_id="#8861",
        new_shipping_address=None,
        identity_verified_override=True,
        proposed_plan_override=None,
        force_verification_mismatch=False,
        adapter_supports_reversal=True,
        require_damage_evidence=False,
        deadline_at=deadline2,
    )
    graph = build_quorum_graph()
    values2, pending2 = run_graph_invoke(
        graph,
        db=db,
        principal=agent_principal,
        thread_id=thread2_id,
        payload=initial2,
    )
    _sync_record_from_graph(wf2, values2, pending2)
    wf2.customer_reply = "Your refund request is undergoing the required approval process."
    db.flush()

    app2_id = (wf2.state_snapshot_json or {}).get("approvals", {}).get("approval_id")
    if app2_id:
        approve_request(
            db,
            approval_id=str(app2_id),
            principal=fin1_principal,
            note="First Finance Approver verification complete for Order #8861 (INR 14,900); second distinct approver required before staging draft.",
        )
        # Keep WF-QRM-1002 timestamps slightly older than any newly created user/test cases
        app2_rec = (
            db.query(ApprovalRequestRecord).filter(ApprovalRequestRecord.approval_id == str(app2_id)).first()
        )
        ts_2 = now - timedelta(minutes=20)
        if app2_rec is not None:
            app2_rec.created_at = ts_2
            app2_rec.updated_at = ts_2 + timedelta(minutes=5)
        wf2.created_at = ts_2
        wf2.updated_at = ts_2 + timedelta(minutes=5)

    append_ledger_entry(
        db,
        tenant_id=tid,
        case_id="QRM-1002",
        workflow_id=wf2_id,
        event_type="DUAL_APPROVAL_FIRST_SIGNATURE_RECORDED",
        actor_user_id=fin1_principal.user_id,
        actor_role=fin1_principal.role,
        payload={"order_id": "#8861", "amount_minor": 1490000, "status": "PARTIALLY_APPROVED"},
    )
    db.commit()
    return {
        "tenant_id": tid,
        "seeded": True,
        "demo_cases": ["QRM-1001", "QRM-1002"],
        "receipt_1": rcpt1.receipt_id,
        "approval_2": app2_id,
    }
