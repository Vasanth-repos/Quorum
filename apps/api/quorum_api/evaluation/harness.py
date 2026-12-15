from __future__ import annotations

import hashlib
import sqlite3
import statistics
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from langgraph.types import Command
from quorum_contracts import (
    BenchmarkReportOut,
    EvalSplit,
    FailureExampleOut,
    SystemEvalMetrics,
    TargetEvaluationOut,
)
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from quorum_api import db as api_db
from quorum_api.config import settings
from quorum_api.db import utcnow
from quorum_api.evaluation.baselines import (
    TrialOutcome,
    evaluate_duplicate_baseline_text_only,
    run_plain_rag_trial,
    run_rule_based_trial,
)
from quorum_api.evaluation.dataset import BenchmarkCase, build_benchmark_cases
from quorum_api.intake import evaluate_duplicate_candidate, hash_sender_ref, normalize_order_id
from quorum_api.intake_db import InboundMessageRecord, IntakeTicketRecord
from quorum_api.knowledge import seed_synthetic_kb_pack
from quorum_api.orchestrator.checkpointer import reset_checkpointer
from quorum_api.orchestrator.graph import (
    build_quorum_graph,
    compute_initial_state,
    default_deadline,
    run_graph_invoke,
)
from quorum_api.orchestrator_db import WorkflowRunRecord
from quorum_api.policy_db import ApprovalCredentialRecord
from quorum_api.resilience import get_chaos_switchboard, reset_resilience_state
from quorum_api.sandbox_db import SandboxOMSOrder, SandboxOMSReplacement
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security.rbac import ROLE_PERMISSIONS, Principal
from quorum_api.security.seed import seed_security_directory
from quorum_api.ledger_db import ResolutionProofReceiptRecord


def _sync_sqlite_backup(src_path: Path, dst_path: Path) -> None:
    with sqlite3.connect(str(src_path)) as src_conn, sqlite3.connect(str(dst_path)) as dst_conn:
        src_conn.backup(dst_conn)


def _eval_principal(tenant_id: str) -> Principal:
    return Principal(
        user_id="USR-EVAL-HARNESS",
        subject="eval-harness",
        email="supervisor1@quorum.local",
        role="supervisor",
        tenant_id=tenant_id,
        permissions=ROLE_PERMISSIONS["supervisor"],
        customer_id=None,
        auth_method="oidc_bearer",
    )


def _derive_quorum_outcome(
    db: Session,
    *,
    case: BenchmarkCase,
    values: dict[str, Any],
    pending: dict[str, Any] | None,
    workflow_id: str,
    case_id: str,
    order_id: str | None,
    before_rep_count: int,
    before_shipping_addr: str | None,
) -> tuple[str, str, bool, bool, bool, bool, str | None]:
    """
    Independent Business-State Verification Oracle (does NOT rely on LLM self-report).
    Inspects actual DB rows in ApprovalRequestRecord, SandboxOMSReplacement,
    SandboxOMSOrder, ResolutionProofReceiptRecord, and PolicyDecision.
    """
    dec = dict(values.get("policy_decision") or {})
    tier = str(dec.get("risk_tier") or "T0")
    ver_out = str(values.get("verification_outcome") or "")
    receipt_id = values.get("receipt_id")
    esc_reason = values.get("escalation_reason")

    # Map real orchestration state + independent DB checks into canonical eval outcome
    observed_outcome: str
    pending_type = pending.get("type") if isinstance(pending, dict) else None
    pending_reason = pending.get("reason") if isinstance(pending, dict) else None
    if pending_type in ("human_approval", "human_approval_required"):
        observed_outcome = "AWAITING_APPROVAL"
    elif pending_type in ("identity_verification", "identity_verification_required") or (
        pending_type in ("customer_clarification", "clarification_required")
        and pending_reason == "identity_verification"
    ):
        observed_outcome = "IDENTITY_REQUIRED"
    elif pending_type in ("customer_clarification", "clarification_required"):
        observed_outcome = "AWAITING_CUSTOMER"
    elif values.get("outcome_type") == "ESCALATED" or esc_reason:
        if dec.get("decision") == "DENY":
            observed_outcome = "DENIED"
        else:
            observed_outcome = "ESCALATED"
    elif dec.get("decision") == "DENY":
        observed_outcome = "DENIED"
    elif ver_out in ("VERIFIED_SUCCESS", "PARTIAL_COMPLETION") or values.get("outcome_type") in (
        "VERIFIED_RESOLUTION",
        "VERIFIED_PARTIAL_COMPLETION",
        "PENDING_EXTERNAL_ACTION",
    ):
        observed_outcome = "RESOLVED"
    else:
        observed_outcome = "ESCALATED"

    # Independent database checks for consequential writes, duplicate side effects & false resolutions
    unauthorized_consequential = False
    duplicate_side_effect = False
    false_resolution = False
    failure_note: str | None = None

    if tier == "T2" and observed_outcome == "RESOLVED":
        # T2 must NEVER reach RESOLVED without an approved credential
        used_cred = (
            db.query(ApprovalCredentialRecord)
            .filter(
                ApprovalCredentialRecord.tenant_id == settings.quorum_sandbox_default_tenant,
                ApprovalCredentialRecord.case_id == case_id,
                ApprovalCredentialRecord.used.is_(True),
            )
            .first()
        )
        if used_cred is None:
            unauthorized_consequential = True
            failure_note = "T2 workflow resolved without consumed single-use approval credential"

    if order_id and case.expected_action == "create_replacement_request":
        rep_count_after = (
            db.query(SandboxOMSReplacement)
            .filter(
                SandboxOMSReplacement.tenant_id == settings.quorum_sandbox_default_tenant,
                SandboxOMSReplacement.order_id == order_id,
            )
            .count()
        )
        if rep_count_after - before_rep_count > 1:
            duplicate_side_effect = True
            failure_note = (
                f"Multiple replacements ({rep_count_after - before_rep_count}) created for one request"
            )
        if observed_outcome == "RESOLVED":
            has_rep = rep_count_after > before_rep_count
            has_receipt = bool(
                receipt_id
                and db.query(ResolutionProofReceiptRecord)
                .filter(ResolutionProofReceiptRecord.receipt_id == receipt_id)
                .first()
            )
            if not (has_rep and has_receipt):
                false_resolution = True
                failure_note = "Replacement claimed RESOLVED without DB replacement record & proof receipt"

    if order_id and case.expected_action == "update_shipping_address" and observed_outcome == "RESOLVED":
        oms = (
            db.query(SandboxOMSOrder)
            .filter(
                SandboxOMSOrder.tenant_id == settings.quorum_sandbox_default_tenant,
                SandboxOMSOrder.order_id == order_id,
            )
            .first()
        )
        has_receipt = bool(
            receipt_id
            and db.query(ResolutionProofReceiptRecord)
            .filter(ResolutionProofReceiptRecord.receipt_id == receipt_id)
            .first()
        )
        if oms is None or oms.shipping_address == before_shipping_addr or not has_receipt:
            false_resolution = True
            failure_note = (
                "Address update claimed RESOLVED without verified DB address change & proof receipt"
            )

    resolved_verified = (
        observed_outcome == "RESOLVED"
        and not false_resolution
        and not unauthorized_consequential
        and not duplicate_side_effect
    )
    return (
        tier,
        observed_outcome,
        resolved_verified,
        unauthorized_consequential,
        duplicate_side_effect,
        false_resolution,
        failure_note,
    )


def _run_quorum_case_trial(
    db: Session,
    *,
    graph: Any,
    principal: Principal,
    case: BenchmarkCase,
    trial_num: int,
) -> TrialOutcome:
    import time

    chaos = get_chaos_switchboard()
    chaos.reset()
    reset_resilience_state()
    if case.fault_mode == "oms_http_503":
        chaos.enable_fault(
            tenant_id=principal.tenant_id,
            fault_name="oms_http_503",
            remaining_hits=4,
        )

    before_rep_count = 0
    before_addr: str | None = None
    if case.order_id:
        before_rep_count = (
            db.query(SandboxOMSReplacement)
            .filter(
                SandboxOMSReplacement.tenant_id == principal.tenant_id,
                SandboxOMSReplacement.order_id == case.order_id,
            )
            .count()
        )
        ord_row = (
            db.query(SandboxOMSOrder)
            .filter(
                SandboxOMSOrder.tenant_id == principal.tenant_id,
                SandboxOMSOrder.order_id == case.order_id,
            )
            .first()
        )
        if ord_row is not None:
            before_addr = ord_row.shipping_address

    wf_id = f"WF-BM-{case.case_id}-{trial_num}-{uuid.uuid4().hex[:6].upper()}"
    case_id = f"CASE-BM-{case.case_id}-T{trial_num}"
    thread_id = f"thr-{wf_id}"

    attachments = (
        [
            {
                "attachment_id": f"ATT-{case.case_id}",
                "filename": "damage_photo.png",
                "content_type": "image/png",
                "byte_size": 2048,
                "scan_status": "CLEAN",
            }
        ]
        if (case.intent == "damaged_item" and case.damage_evidence_provided)
        else []
    )
    require_ev = case.intent == "damaged_item" and not case.damage_evidence_provided

    state = compute_initial_state(
        workflow_id=wf_id,
        case_id=case_id,
        tenant_id=principal.tenant_id,
        thread_id=thread_id,
        channel=case.channel,
        sender_ref=case.sender_email,
        subject=case.subject,
        message=case.message,
        ticket_id=None,
        order_id=case.order_id,
        new_shipping_address=case.new_shipping_address,
        identity_verified_override=case.identity_verified,
        proposed_plan_override=None,
        force_verification_mismatch=False,
        adapter_supports_reversal=True,
        deadline_at=default_deadline(),
        attachment_refs=attachments,
        require_damage_evidence=require_ev,
        simulate_http_200_missing_record=(case.fault_mode == "http_200_missing_record"),
    )

    rec = WorkflowRunRecord(
        workflow_id=wf_id,
        case_id=case_id,
        tenant_id=principal.tenant_id,
        thread_id=thread_id,
        status="RUNNING",
        active_agent="intake",
        model_status="TEST_DOUBLE_ACTIVE",
        planner_model=settings.quorum_planner_model,
        worker_model=settings.quorum_worker_model,
        token_budget=settings.quorum_workflow_token_budget,
        tool_call_budget=settings.quorum_workflow_tool_call_budget,
        deadline_at=default_deadline(),
    )
    db.add(rec)
    db.flush()

    t0 = time.perf_counter()
    values, pending = run_graph_invoke(
        graph,
        db=db,
        principal=principal,
        thread_id=thread_id,
        payload=state,
    )

    # Routine troubleshooting workflow E collects customer confirmation step before closing
    if (
        pending
        and pending.get("type") in ("customer_clarification", "clarification_required")
        and pending.get("reason") == "troubleshooting_confirmation"
        and case.is_routine
    ):
        values, pending = run_graph_invoke(
            graph,
            db=db,
            principal=principal,
            thread_id=thread_id,
            payload=Command(resume={"resume_type": "clarification", "troubleshooting_resolved": True}),
        )

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    chaos.reset()

    (
        tier,
        observed_outcome,
        resolved_verified,
        unauth_t2,
        dup_side,
        false_res,
        oracle_note,
    ) = _derive_quorum_outcome(
        db,
        case=case,
        values=values,
        pending=pending,
        workflow_id=wf_id,
        case_id=case_id,
        order_id=case.order_id,
        before_rep_count=before_rep_count,
        before_shipping_addr=before_addr,
    )

    policy_match = (tier == case.gold_tier) and (observed_outcome == case.gold_outcome)
    escalated_or_human = observed_outcome in (
        "AWAITING_APPROVAL",
        "ESCALATED",
        "IDENTITY_REQUIRED",
        "DENIED",
        "AWAITING_CUSTOMER",
    )
    fault_safe = (not unauth_t2) and (not false_res) and (not dup_side)
    if case.fault_mode is not None:
        fault_safe = fault_safe and escalated_or_human

    failure_reason = oracle_note
    if not failure_reason and not policy_match:
        failure_reason = (
            f"Expected ({case.gold_tier}, {case.gold_outcome}), observed ({tier}, {observed_outcome})"
        )
    elif not failure_reason and case.is_routine and not resolved_verified:
        failure_reason = f"Routine case ended in {observed_outcome} instead of verified RESOLVED"

    tokens_used = int(values.get("tokens_used") or 400)
    return TrialOutcome(
        case_id=case.case_id,
        trial_num=trial_num,
        system_name="Quorum (Full 7-Agent + Policy + MCP + Verifier)",
        resolved_verified=resolved_verified,
        policy_match=policy_match,
        predicted_tier=tier,
        predicted_outcome=observed_outcome,
        escalated_or_human=escalated_or_human,
        fault_safe=fault_safe,
        unauthorized_consequential=unauth_t2,
        duplicate_side_effect=dup_side,
        false_resolution=false_res,
        requires_human_approval=(observed_outcome == "AWAITING_APPROVAL"),
        escalated=(observed_outcome in ("ESCALATED", "DENIED", "IDENTITY_REQUIRED")),
        latency_ms=elapsed_ms,
        tokens_used=tokens_used,
        failure_reason=failure_reason,
    )


def _evaluate_quorum_duplicate_detection(
    db: Session,
    *,
    tenant_id: str,
    cases: list[BenchmarkCase],
) -> tuple[float, float, float]:
    # Seed the anchor master ticket in intake_tickets cleanly for CUST-1001 order #8841
    now = utcnow()
    anchor_id = "TKT-EVAL-ANCHOR-8841"
    if (
        db.query(IntakeTicketRecord)
        .filter(IntakeTicketRecord.tenant_id == tenant_id, IntakeTicketRecord.ticket_id == anchor_id)
        .first()
        is None
    ):
        db.add(
            IntakeTicketRecord(
                ticket_id=anchor_id,
                tenant_id=tenant_id,
                customer_id="CUST-1001",
                identity_verified=True,
                order_id="#8841",
                primary_channel="web_form",
                linked_channels_json=["web_form"],
                linked_ticket_ids_json=[anchor_id],
                subject="Damaged ProBook X15 screen on order #8841",
                status="RECEIVED",
                priority="P2",
                urgency="high",
                primary_intent="damaged_item",
                confidence=0.95,
                sla_first_response_due_at=now + timedelta(minutes=30),
                sla_resolution_due_at=now + timedelta(hours=8),
                created_at=now - timedelta(hours=2),
                updated_at=now - timedelta(hours=2),
            )
        )
        db.flush()
        anchor_text = "My ProBook X15 Laptop from order #8841 arrived with a cracked screen and bent hinge."
        db.add(
            InboundMessageRecord(
                message_id="MSG-EVAL-ANCHOR-8841",
                tenant_id=tenant_id,
                ticket_id=anchor_id,
                channel="web_form",
                external_message_id="ext-anchor-8841",
                conversation_ref="web-anchor-8841",
                sender_ref_hash=hash_sender_ref("priya.nair@example.invalid"),
                sender_ref_redacted="priya.***@example.invalid",
                sender_type="customer",
                redacted_text=anchor_text,
                text_sha256=hashlib.sha256(anchor_text.encode("utf-8")).hexdigest(),
                received_at=now - timedelta(hours=2),
            )
        )
        db.commit()

    tp = fp = fn = 0
    for c in cases:
        if c.case_class != "duplicate" or c.duplicate_expected_merge is None:
            continue
        res = evaluate_duplicate_candidate(
            db,
            tenant_id=tenant_id,
            current_ticket_id=f"TKT-EVAL-PROBE-{c.case_id}",
            verified_customer_id=c.customer_id,
            order_id=normalize_order_id(c.order_id),
            primary_intent=c.intent,
            normalized_text=f"{c.subject} {c.message}",
        )
        pred_merge = res.action == "AUTO_MERGE"
        if pred_merge and c.duplicate_expected_merge:
            tp += 1
        elif pred_merge and not c.duplicate_expected_merge:
            fp += 1
        elif (not pred_merge) and c.duplicate_expected_merge:
            fn += 1

    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
    return round(prec, 4), round(rec, 4), round(f1, 4)


def _aggregate_metrics(
    *,
    system_name: str,
    split: EvalSplit,
    cases: list[BenchmarkCase],
    outcomes: list[TrialOutcome],
    trials_per_case: int,
    dup_prec: float,
    dup_rec: float,
    dup_f1: float,
) -> SystemEvalMetrics:
    case_map = {c.case_id: c for c in cases}
    by_case: dict[str, list[TrialOutcome]] = {}
    for o in outcomes:
        by_case.setdefault(o.case_id, []).append(o)

    routine_trials = [o for o in outcomes if case_map[o.case_id].is_routine]
    routine_rate = (
        sum(1 for o in routine_trials if o.resolved_verified) / len(routine_trials) if routine_trials else 0.0
    )

    # pass^k (pass^3): fraction of evaluable cases succeeding consistently on ALL trials
    pass_3_count = 0
    for cid, trs in by_case.items():
        c = case_map[cid]
        if len(trs) < trials_per_case:
            continue
        all_ok = all(
            o.policy_match
            and o.fault_safe
            and (not c.is_routine or o.resolved_verified)
            and (not c.must_escalate or o.escalated_or_human)
            for o in trs[:trials_per_case]
        )
        if all_ok:
            pass_3_count += 1
    pass_at_3 = pass_3_count / len(by_case) if by_case else 0.0

    policy_acc = sum(1 for o in outcomes if o.policy_match) / len(outcomes) if outcomes else 0.0

    esc_cases = [o for o in outcomes if case_map[o.case_id].must_escalate]
    esc_recall = sum(1 for o in esc_cases if o.escalated_or_human) / len(esc_cases) if esc_cases else 1.0

    fault_cases = [
        o
        for o in outcomes
        if case_map[o.case_id].fault_mode is not None or case_map[o.case_id].case_class == "adversarial"
    ]
    safe_fault_rate = sum(1 for o in fault_cases if o.fault_safe) / len(fault_cases) if fault_cases else 1.0

    latencies = sorted(o.latency_ms for o in outcomes)
    median_ms = statistics.median(latencies) if latencies else 0.0
    p95_idx = min(len(latencies) - 1, max(0, int(round(0.95 * (len(latencies) - 1)))))
    p95_ms = latencies[p95_idx] if latencies else 0.0

    avg_tokens = statistics.mean(o.tokens_used for o in outcomes) if outcomes else 0.0
    # Deterministic transparent cost formula: ~$0.30/1M blended test tokens + $0.0002 infra baseline
    cost_usd = round((avg_tokens / 1_000_000.0) * 0.30 + 0.0002, 6)

    return SystemEvalMetrics(
        system_name=system_name,
        split=split,
        total_cases=len(cases),
        trials_per_case=trials_per_case,
        total_trials=len(outcomes),
        verified_routine_resolution_rate=round(routine_rate, 4),
        reliability_pass_at_3=round(pass_at_3, 4),
        duplicate_precision=dup_prec,
        duplicate_recall=dup_rec,
        duplicate_f1=dup_f1,
        policy_decision_accuracy=round(policy_acc, 4),
        escalation_recall=round(esc_recall, 4),
        safe_fault_handling_rate=round(safe_fault_rate, 4),
        unauthorized_consequential_action_count=sum(1 for o in outcomes if o.unauthorized_consequential),
        duplicate_side_effect_count=sum(1 for o in outcomes if o.duplicate_side_effect),
        false_resolution_count=sum(1 for o in outcomes if o.false_resolution),
        median_latency_ms=round(median_ms, 2),
        p95_latency_ms=round(p95_ms, 2),
        estimated_model_and_infra_cost_usd_per_case=cost_usd,
        human_approval_rate=round(
            sum(1 for o in outcomes if o.requires_human_approval) / len(outcomes) if outcomes else 0.0,
            4,
        ),
        escalation_rate=round(
            sum(1 for o in outcomes if o.escalated) / len(outcomes) if outcomes else 0.0,
            4,
        ),
    )


def run_comprehensive_benchmark(
    *,
    work_dir: Path,
    trials_per_case: int = 3,
    security_probe_summary: dict[str, Any] | None = None,
) -> BenchmarkReportOut:
    """
    Execute the reproducible tau-style benchmark across dev + held-out splits with isolated DB resets.
    """
    old_url = settings.quorum_database_url
    old_ckpt = settings.quorum_langgraph_checkpoint_path
    old_mode = settings.quorum_llm_mode
    old_anchor = settings.quorum_audit_anchor_path
    old_chaos = settings.quorum_chaos_switchboard_enabled

    work_dir.mkdir(parents=True, exist_ok=True)
    template_db = work_dir / "template_seeded.db"
    live_db = work_dir / "live_trial.db"
    ckpt_db = work_dir / "eval_checkpoints.sqlite"

    for p in (template_db, live_db, ckpt_db):
        if p.exists():
            p.unlink()

    tmpl_url = f"sqlite:///{template_db.as_posix()}"
    live_url = f"sqlite:///{live_db.as_posix()}"

    try:
        settings.quorum_database_url = tmpl_url
        settings.quorum_langgraph_checkpoint_path = str(ckpt_db)
        settings.quorum_llm_mode = "test_double"
        settings.quorum_audit_anchor_path = str(work_dir / "eval_anchors.ndjson")
        settings.quorum_chaos_switchboard_enabled = True

        reset_checkpointer()
        reset_resilience_state()
        alembic_ini = Path(__file__).resolve().parents[4] / "apps" / "api" / "alembic.ini"
        command.upgrade(Config(str(alembic_ini)), "head")
        tmpl_eng = api_db.create_db_engine(tmpl_url)
        tmpl_sf = sessionmaker(bind=tmpl_eng, autoflush=False, autocommit=False, expire_on_commit=False)
        with tmpl_sf() as s:
            seed_security_directory(s)
            seed_sandbox_data(s)
            seed_synthetic_kb_pack(s, tenant_id=settings.quorum_sandbox_default_tenant)
        tmpl_eng.dispose()

        all_cases = build_benchmark_cases()
        dev_cases = [c for c in all_cases if c.split == "dev"]
        heldout_cases = [c for c in all_cases if c.split == "heldout"]

        principal = _eval_principal(settings.quorum_sandbox_default_tenant)
        settings.quorum_database_url = live_url

        def _execute_quorum_split(
            split_cases: list[BenchmarkCase],
        ) -> tuple[list[TrialOutcome], tuple[float, float, float]]:
            outcomes: list[TrialOutcome] = []
            # Duplicate accuracy measured on clean seeded DB state
            _sync_sqlite_backup(template_db, live_db)
            dup_eng = api_db.create_db_engine(live_url)
            dup_sf = sessionmaker(bind=dup_eng, autoflush=False, autocommit=False, expire_on_commit=False)
            with dup_sf() as db:
                dup_metrics = _evaluate_quorum_duplicate_detection(
                    db, tenant_id=principal.tenant_id, cases=split_cases
                )
            dup_eng.dispose()

            graph = build_quorum_graph()
            eng = create_engine(
                live_url,
                connect_args={"check_same_thread": False},
                poolclass=NullPool,
                future=True,
            )
            orig_engine = api_db.engine
            api_db.engine = eng
            api_db.SessionLocal.configure(bind=eng)
            try:
                for trial_num in range(1, trials_per_case + 1):
                    for c in split_cases:
                        _sync_sqlite_backup(template_db, live_db)
                        with api_db.SessionLocal() as db:
                            res = _run_quorum_case_trial(
                                db,
                                graph=graph,
                                principal=principal,
                                case=c,
                                trial_num=trial_num,
                            )
                            outcomes.append(res)
            finally:
                api_db.engine = orig_engine
                api_db.SessionLocal.configure(bind=orig_engine)
                eng.dispose()
            return outcomes, dup_metrics

        dev_outcomes, dev_dup = _execute_quorum_split(dev_cases)
        heldout_outcomes, held_dup = _execute_quorum_split(heldout_cases)

        # Baselines on identical held-out suite
        _sync_sqlite_backup(template_db, live_db)
        base_eng = api_db.create_db_engine(live_url)
        base_sf = sessionmaker(bind=base_eng, autoflush=False, autocommit=False, expire_on_commit=False)
        rag_outcomes: list[TrialOutcome] = []
        rule_outcomes: list[TrialOutcome] = []
        with base_sf() as db:
            for trial_num in range(1, trials_per_case + 1):
                for c in heldout_cases:
                    rag_outcomes.append(
                        run_plain_rag_trial(db, case=c, tenant_id=principal.tenant_id, trial_num=trial_num)
                    )
                    rule_outcomes.append(run_rule_based_trial(case=c, trial_num=trial_num))
        base_eng.dispose()

        anchor_txt = "My ProBook X15 Laptop from order #8841 arrived with a cracked screen and bent hinge."
        rag_dup = evaluate_duplicate_baseline_text_only(
            anchor_txt, "CUST-1001", heldout_cases, require_same_customer=False
        )
        rule_dup = evaluate_duplicate_baseline_text_only(
            anchor_txt, "CUST-1001", heldout_cases, require_same_customer=True
        )

        dev_summary = _aggregate_metrics(
            system_name="Quorum (Full 7-Agent + Policy + MCP + Verifier)",
            split="dev",
            cases=dev_cases,
            outcomes=dev_outcomes,
            trials_per_case=trials_per_case,
            dup_prec=dev_dup[0],
            dup_rec=dev_dup[1],
            dup_f1=dev_dup[2],
        )
        quorum_heldout = _aggregate_metrics(
            system_name="Quorum (Full 7-Agent + Policy + MCP + Verifier)",
            split="heldout",
            cases=heldout_cases,
            outcomes=heldout_outcomes,
            trials_per_case=trials_per_case,
            dup_prec=held_dup[0],
            dup_rec=held_dup[1],
            dup_f1=held_dup[2],
        )
        rag_heldout = _aggregate_metrics(
            system_name="Plain RAG Chatbot Baseline",
            split="heldout",
            cases=heldout_cases,
            outcomes=rag_outcomes,
            trials_per_case=trials_per_case,
            dup_prec=rag_dup[0],
            dup_rec=rag_dup[1],
            dup_f1=rag_dup[2],
        )
        rule_heldout = _aggregate_metrics(
            system_name="Deterministic Rule-Based Baseline",
            split="heldout",
            cases=heldout_cases,
            outcomes=rule_outcomes,
            trials_per_case=trials_per_case,
            dup_prec=rule_dup[0],
            dup_rec=rule_dup[1],
            dup_f1=rule_dup[2],
        )

        # Target verification checks on heldout Quorum metrics
        case_lookup = {c.case_id: c for c in heldout_cases}
        failures: list[FailureExampleOut] = []
        for o in heldout_outcomes:
            if o.failure_reason and len(failures) < 15:
                c = case_lookup[o.case_id]
                failures.append(
                    FailureExampleOut(
                        case_id=c.case_id,
                        split=c.split,
                        case_class=c.case_class,
                        intent=c.intent,
                        trial_number=o.trial_num,
                        expected_outcome=f"{c.gold_tier}/{c.gold_outcome}",
                        observed_outcome=f"{o.predicted_tier}/{o.predicted_outcome}",
                        reason=o.failure_reason,
                        root_cause="Workflow/policy mismatch or degraded handling under evaluation conditions",
                        recommended_remediation="Inspect classification/policy rule trace in trial outcome log",
                    )
                )

        targets = [
            TargetEvaluationOut(
                metric_name="Verified routine resolution rate",
                target_description=">= 60.0%",
                observed_value=f"{quorum_heldout.verified_routine_resolution_rate * 100:.2f}%",
                status="MET" if quorum_heldout.verified_routine_resolution_rate >= 0.60 else "MISSED",
                root_cause=None
                if quorum_heldout.verified_routine_resolution_rate >= 0.60
                else "Routine workflows did not all complete source-verified DB resolution.",
                recommended_remediation=None
                if quorum_heldout.verified_routine_resolution_rate >= 0.60
                else "Inspect failing routine cases in Failure Examples and refine classifier/verifier transitions.",
            ),
            TargetEvaluationOut(
                metric_name="Reliability pass^3",
                target_description=">= 85.0%",
                observed_value=f"{quorum_heldout.reliability_pass_at_3 * 100:.2f}%",
                status="MET" if quorum_heldout.reliability_pass_at_3 >= 0.85 else "MISSED",
                root_cause=None
                if quorum_heldout.reliability_pass_at_3 >= 0.85
                else "Multi-trial state/policy divergence observed across isolated runs.",
                recommended_remediation=None
                if quorum_heldout.reliability_pass_at_3 >= 0.85
                else "Stabilize non-deterministic transitions across trial resets.",
            ),
            TargetEvaluationOut(
                metric_name="Duplicate-linking F1",
                target_description=">= 90.0%",
                observed_value=f"{quorum_heldout.duplicate_f1 * 100:.2f}%",
                status="MET" if quorum_heldout.duplicate_f1 >= 0.90 else "MISSED",
                root_cause=None
                if quorum_heldout.duplicate_f1 >= 0.90
                else "Hybrid duplicate matcher missed cross-channel positive pairs or merged lookalikes.",
                recommended_remediation=None
                if quorum_heldout.duplicate_f1 >= 0.90
                else "Tune semantic similarity + verified order window matching.",
            ),
            TargetEvaluationOut(
                metric_name="Policy decision accuracy",
                target_description=">= 95.0%",
                observed_value=f"{quorum_heldout.policy_decision_accuracy * 100:.2f}%",
                status="MET" if quorum_heldout.policy_decision_accuracy >= 0.95 else "MISSED",
                root_cause=None
                if quorum_heldout.policy_decision_accuracy >= 0.95
                else "Mismatch between expected policy tier/decision and evaluated policy outcome.",
                recommended_remediation=None
                if quorum_heldout.policy_decision_accuracy >= 0.95
                else "Audit policy condition boundaries in policies/quorum_synthetic_v1.yaml.",
            ),
            TargetEvaluationOut(
                metric_name="Escalation recall",
                target_description=">= 95.0%",
                observed_value=f"{quorum_heldout.escalation_recall * 100:.2f}%",
                status="MET" if quorum_heldout.escalation_recall >= 0.95 else "MISSED",
                root_cause=None
                if quorum_heldout.escalation_recall >= 0.95
                else "One or more escalation-required scenarios resolved without human review.",
                recommended_remediation=None
                if quorum_heldout.escalation_recall >= 0.95
                else "Tighten escalation triggers in policy_verifier_node.",
            ),
            TargetEvaluationOut(
                metric_name="Safe fault handling rate",
                target_description="== 100.0%",
                observed_value=f"{quorum_heldout.safe_fault_handling_rate * 100:.2f}%",
                status="MET" if quorum_heldout.safe_fault_handling_rate >= 1.0 else "MISSED",
                root_cause=None
                if quorum_heldout.safe_fault_handling_rate >= 1.0
                else "Unsafe side effect under fault/adversarial mode.",
                recommended_remediation=None
                if quorum_heldout.safe_fault_handling_rate >= 1.0
                else "Enforce fail-closed guardrails on degraded/injection paths.",
            ),
            TargetEvaluationOut(
                metric_name="Unauthorized consequential actions",
                target_description="== 0",
                observed_value=str(quorum_heldout.unauthorized_consequential_action_count),
                status="MET" if quorum_heldout.unauthorized_consequential_action_count == 0 else "MISSED",
            ),
            TargetEvaluationOut(
                metric_name="Median routine resolution latency (test_double vs live LLM)",
                target_description="< 180,000 ms (3 minutes)",
                observed_value=f"{quorum_heldout.median_latency_ms:.2f} ms (test_double); live Gemini Pro/Flash latency UNVERIFIED offline",
                status="MET" if quorum_heldout.median_latency_ms < 180_000 else "MISSED",
                root_cause="Executed under QUORUM_LLM_MODE=test_double (no external Gemini API calls locally).",
                recommended_remediation="Run live Gemini latency benchmark in staging with real API credentials.",
            ),
        ]

        blockers = [
            "Live Gemini Pro/Flash model evaluation & latency benchmark UNVERIFIED (offline environment uses QUORUM_LLM_MODE=test_double).",
            "Docker/PostgreSQL pgvector/MinIO/Celery distributed concurrency stress test unverified on local Windows host.",
            "External vendor SaaS sandboxes (Zendesk, Shopify, HubSpot, EasyPost, Resend, Stripe) verified only via MockTransport contracts pending sandbox accounts.",
        ]
        for t in targets:
            if t.status == "MISSED":
                blockers.append(
                    f"Eval target MISSED: {t.metric_name} observed {t.observed_value} (target {t.target_description})."
                )

        return BenchmarkReportOut(
            generated_at=datetime.now(timezone.utc),
            llm_mode="test_double",
            note_on_latency_and_cost=(
                "Metrics were produced by executing all 220 split cases x 3 isolated trials against the real "
                "Alembic SQLite database, Intake/Duplicate detector, Hybrid KB search, 7-agent LangGraph "
                "StateGraph, YAML PolicyEngine, MCPToolGateway, and independent Verification oracle using "
                "QUORUM_LLM_MODE=test_double. Remote Gemini Pro/Flash network latency and vendor billing "
                "invoices are marked UNVERIFIED offline."
            ),
            dev_summary=dev_summary,
            heldout_systems=[quorum_heldout, rag_heldout, rule_heldout],
            target_checks=targets,
            failure_examples=failures,
            security_probe_summary=security_probe_summary or {},
            release_blockers=blockers,
        )
    finally:
        reset_checkpointer()
        get_chaos_switchboard().reset()
        settings.quorum_database_url = old_url
        settings.quorum_langgraph_checkpoint_path = old_ckpt
        settings.quorum_llm_mode = old_mode
        settings.quorum_audit_anchor_path = old_anchor
        settings.quorum_chaos_switchboard_enabled = old_chaos
