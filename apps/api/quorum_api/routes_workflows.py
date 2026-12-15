from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from langgraph.types import Command
from quorum_contracts import (
    ModelAvailabilityInfo,
    OperationalEvent,
    SubIssueStatus,
    VerificationResult,
    WorkflowCaseStartRequest,
    WorkflowFollowUpRequest,
    WorkflowPlan,
    WorkflowResumeRequest,
    WorkflowRunOut,
    WorkflowStatus,
)
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import get_db, utcnow
from quorum_api.intake.intake_agent import hash_sender_ref, normalize_order_id
from quorum_api.intake_db import InboundMessageRecord
from quorum_api.orchestrator import (
    build_quorum_graph,
    compute_initial_state,
    default_deadline,
    get_model_availability,
    run_graph_invoke,
)
from quorum_api.ops_ws import get_ops_ws_manager
from quorum_api.orchestrator_db import WorkflowRunRecord
from quorum_api.portal_ws import get_portal_ws_manager
from quorum_api.security.audit import record_security_event
from quorum_api.security.pii import redact_pii_text
from quorum_api.security.rbac import Principal, require_permission

router = APIRouter(prefix="/api/v1/workflows", tags=["workflows"])

_STAFF_OR_AUDITOR_ROLES = frozenset(
    {"support_agent", "supervisor", "finance_approver", "tenant_admin", "auditor"}
)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _derive_status(values: dict[str, Any], pending_interrupt: dict[str, Any] | None) -> WorkflowStatus:
    if pending_interrupt is not None:
        ptype = pending_interrupt.get("type")
        if ptype == "customer_clarification":
            return "AWAITING_CUSTOMER"
        if ptype == "human_approval":
            return "AWAITING_APPROVAL"
    raw = str(values.get("final_status") or "RUNNING")
    allowed = {
        "RUNNING",
        "AWAITING_CUSTOMER",
        "AWAITING_APPROVAL",
        "PENDING_EXTERNAL_ACTION",
        "VERIFIED_PARTIAL_COMPLETION",
        "COMPLETED",
        "ESCALATED",
        "CANCELLED",
        "FAILED",
        "DEGRADED_MODEL_UNAVAILABLE",
    }
    return raw if raw in allowed else "RUNNING"  # type: ignore[return-value]


def _derive_outcome(status_val: WorkflowStatus, values: dict[str, Any]) -> str:
    explicit = values.get("outcome_type")
    if explicit:
        return str(explicit)
    if status_val == "COMPLETED":
        return "VERIFIED_RESOLUTION"
    return status_val


def _sync_record_from_graph(
    rec: WorkflowRunRecord,
    values: dict[str, Any],
    pending_interrupt: dict[str, Any] | None,
) -> None:
    computed_status = _derive_status(values, pending_interrupt)
    if rec.cancelled:
        computed_status = "CANCELLED"
    rec.status = computed_status
    rec.outcome_type = _derive_outcome(computed_status, values)
    rec.active_agent = str(values.get("active_agent") or rec.active_agent)
    rec.intent = values.get("intent")
    rec.priority = values.get("priority")
    rec.order_id = values.get("order_id")
    rec.model_status = str(values.get("model_status") or rec.model_status)
    rec.replan_count = int(values.get("replan_count", rec.replan_count))
    rec.retry_count = int(values.get("retry_count", rec.retry_count))
    rec.tokens_used = int(values.get("tokens_used", rec.tokens_used))
    rec.tool_calls_used = int(values.get("tool_calls_used", rec.tool_calls_used))
    rec.customer_reply = values.get("customer_reply")
    rec.operational_events_json = list(values.get("operational_events", []))
    rec.state_snapshot_json = {
        "ticket_id": values.get("ticket_id"),
        "customer_id": values.get("customer_id"),
        "identity_verified": bool(values.get("identity_verified")),
        "secondary_intents": list(values.get("secondary_intents", [])),
        "sub_issues": list(values.get("sub_issues", [])),
        "evidence_refs": list(values.get("evidence_refs", [])),
        "proposed_plan": values.get("proposed_plan"),
        "policy_decision": values.get("policy_decision"),
        "approvals": dict(values.get("approvals", {})),
        "operation_results": list(values.get("operation_results", [])),
        "verification_results": values.get("verification_results"),
        "verification_outcome": values.get("verification_outcome"),
        "receipt_id": values.get("receipt_id"),
        "facts_degraded": bool((values.get("facts") or {}).get("facts_degraded")),
        "degraded_sources": list((values.get("facts") or {}).get("degraded_sources") or []),
        "unknown_fields": list((values.get("facts") or {}).get("unknown_fields") or []),
        "evidence_status": (values.get("facts") or {}).get("evidence_status"),
        "prompt_injection_detected": bool(values.get("prompt_injection_detected")),
        "pending_interrupt": pending_interrupt,
        "state_history": list(values.get("state_history", [])),
        "escalation_reason": values.get("escalation_reason"),
    }
    rec.version += 1
    rec.updated_at = utcnow()


def _to_workflow_out(rec: WorkflowRunRecord) -> WorkflowRunOut:
    snap = dict(rec.state_snapshot_json or {})
    plan_raw = snap.get("proposed_plan")
    plan_obj = WorkflowPlan.model_validate(plan_raw) if plan_raw else None
    ver_raw = snap.get("verification_results")
    ver_obj = VerificationResult.model_validate(ver_raw) if ver_raw else None
    events = [OperationalEvent.model_validate(e) for e in (rec.operational_events_json or [])]
    sub_issues = [SubIssueStatus.model_validate(s) for s in (snap.get("sub_issues") or [])]
    return WorkflowRunOut(
        workflow_id=rec.workflow_id,
        case_id=rec.case_id,
        tenant_id=rec.tenant_id,
        thread_id=rec.thread_id,
        status=rec.status,  # type: ignore[arg-type]
        outcome_type=rec.outcome_type,  # type: ignore[arg-type]
        active_agent=rec.active_agent,
        intent=rec.intent,
        secondary_intents=list(snap.get("secondary_intents", [])),
        sub_issues=sub_issues,
        priority=rec.priority,
        order_id=rec.order_id,
        model_status=rec.model_status,  # type: ignore[arg-type]
        planner_model=rec.planner_model,
        worker_model=rec.worker_model,
        evidence_refs=list(snap.get("evidence_refs", [])),
        proposed_plan=plan_obj,
        policy_decision=snap.get("policy_decision"),
        approvals=dict(snap.get("approvals", {})),
        operation_results=list(snap.get("operation_results", [])),
        verification_results=ver_obj,
        verification_outcome=snap.get("verification_outcome"),
        receipt_id=snap.get("receipt_id"),
        facts_degraded=bool(snap.get("facts_degraded")),
        degraded_sources=list(snap.get("degraded_sources") or []),
        unknown_fields=list(snap.get("unknown_fields") or []),
        evidence_status=snap.get("evidence_status"),
        prompt_injection_detected=bool(snap.get("prompt_injection_detected")),
        customer_reply=rec.customer_reply,
        pending_interrupt=snap.get("pending_interrupt"),
        replan_count=rec.replan_count,
        retry_count=rec.retry_count,
        tokens_used=rec.tokens_used,
        token_budget=rec.token_budget,
        tool_calls_used=rec.tool_calls_used,
        tool_call_budget=rec.tool_call_budget,
        cancelled=rec.cancelled,
        deadline_at=rec.deadline_at,
        state_history=list(snap.get("state_history", [])),
        operational_events=events,
        created_at=rec.created_at,
        updated_at=rec.updated_at,
    )


def _assert_staff_or_auditor(principal: Principal) -> None:
    if principal.role not in _STAFF_OR_AUDITOR_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Staff or auditor role required for workflow inspection.",
        )


@router.get(
    "/models/status",
    response_model=ModelAvailabilityInfo,
    summary="Check configured Gemini Pro/Flash model registration and provider credential availability",
)
def workflow_models_status(
    principal: Principal = Depends(require_permission("mcp:read")),
) -> ModelAvailabilityInfo:
    _assert_staff_or_auditor(principal)
    return get_model_availability()


@router.post(
    "/cases",
    response_model=WorkflowRunOut,
    status_code=status.HTTP_201_CREATED,
    summary="Start a durable 7-agent LangGraph case resolution workflow",
)
def start_workflow_case(
    body: WorkflowCaseStartRequest,
    principal: Principal = Depends(require_permission("policy:evaluate")),
    db: Session = Depends(get_db),
) -> WorkflowRunOut:
    avail = get_model_availability()
    workflow_id = f"WF-{uuid.uuid4().hex[:12].upper()}"
    case_id = (body.case_id or f"CASE-{uuid.uuid4().hex[:10].upper()}").strip()
    thread_id = f"thr-{workflow_id}"
    deadline_at = default_deadline()

    rec = WorkflowRunRecord(
        workflow_id=workflow_id,
        case_id=case_id,
        tenant_id=principal.tenant_id,
        thread_id=thread_id,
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
        deadline_at=deadline_at,
        cancelled=False,
    )
    db.add(rec)
    db.flush()

    initial_state = compute_initial_state(
        workflow_id=workflow_id,
        case_id=case_id,
        tenant_id=principal.tenant_id,
        thread_id=thread_id,
        channel=body.channel,
        sender_ref=body.sender_ref,
        subject=body.subject,
        message=body.message,
        ticket_id=body.ticket_id,
        order_id=body.order_id,
        new_shipping_address=body.new_shipping_address,
        identity_verified_override=body.identity_verified_override,
        proposed_plan_override=body.proposed_plan_override,
        force_verification_mismatch=body.force_verification_mismatch,
        adapter_supports_reversal=body.adapter_supports_reversal,
        deadline_at=deadline_at,
        attachment_refs=[a.model_dump(mode="json") for a in body.attachment_refs],
        account_operation=body.account_operation,
        customer_outcome_preference=body.customer_outcome_preference,
        require_damage_evidence=body.require_damage_evidence,
        simulate_eventual_consistency_polls=body.simulate_eventual_consistency_polls,
        simulate_http_200_missing_record=body.simulate_http_200_missing_record,
        simulate_unknown_external_outcome=body.simulate_unknown_external_outcome,
    )

    graph = build_quorum_graph()
    values, pending = run_graph_invoke(
        graph,
        db=db,
        principal=principal,
        thread_id=thread_id,
        payload=initial_state,
    )
    _sync_record_from_graph(rec, values, pending)

    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="WORKFLOW_STARTED",
        resource_type="workflow_run",
        resource_id=workflow_id,
        outcome="ESCALATED" if rec.status == "ESCALATED" else "ALLOWED",
        metadata={"case_id": case_id, "workflow_status": rec.status, "model_status": rec.model_status},
    )
    db.commit()
    db.refresh(rec)
    _notify_portal_ws_for_workflow(db, rec, detail="Workflow initialized.")
    return _to_workflow_out(rec)


@router.post(
    "/{workflow_id}/resume",
    response_model=WorkflowRunOut,
    summary="Resume an interrupted workflow with customer clarification or human approval credentials",
)
def resume_workflow_case(
    workflow_id: str,
    body: WorkflowResumeRequest,
    principal: Principal = Depends(require_permission("policy:evaluate")),
    db: Session = Depends(get_db),
) -> WorkflowRunOut:
    rec = (
        db.query(WorkflowRunRecord)
        .filter(
            WorkflowRunRecord.workflow_id == workflow_id,
            WorkflowRunRecord.tenant_id == principal.tenant_id,
        )
        .first()
    )
    if rec is None:
        raise HTTPException(status_code=404, detail="Workflow run not found in tenant")
    if rec.cancelled or rec.status == "CANCELLED":
        raise HTTPException(status_code=409, detail="Cancelled workflow cannot be resumed")
    if rec.status not in {"AWAITING_CUSTOMER", "AWAITING_APPROVAL"}:
        raise HTTPException(
            status_code=409,
            detail=f"Workflow status {rec.status} is not awaiting resume input",
        )
    if utcnow() > _as_utc(rec.deadline_at):
        rec.status = "ESCALATED"
        rec.version += 1
        db.commit()
        raise HTTPException(status_code=409, detail="Workflow deadline exceeded before resume")

    resume_payload: dict[str, Any]
    if body.resume_type == "customer_clarification":
        resume_payload = {
            "order_id": body.order_id,
            "otp_verified": body.otp_verified,
            "damage_evidence_provided": body.damage_evidence_provided,
            "troubleshooting_resolved": body.troubleshooting_resolved,
            "hardware_fault_confirmed": body.hardware_fault_confirmed,
            "customer_note": body.customer_note,
        }
    else:
        resume_payload = {
            "approved": bool(body.approved),
            "approval_id": body.approval_id,
            "credential_token": body.credential_token,
            "note": body.customer_note,
        }

    graph = build_quorum_graph()
    values, pending = run_graph_invoke(
        graph,
        db=db,
        principal=principal,
        thread_id=rec.thread_id,
        payload=Command(resume=resume_payload),
    )
    _sync_record_from_graph(rec, values, pending)

    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="WORKFLOW_RESUMED",
        resource_type="workflow_run",
        resource_id=workflow_id,
        outcome="ESCALATED" if rec.status == "ESCALATED" else "ALLOWED",
        metadata={"resume_type": body.resume_type, "workflow_status": rec.status},
    )
    db.commit()
    db.refresh(rec)
    _notify_portal_ws_for_workflow(db, rec, detail="Case updated.")
    return _to_workflow_out(rec)


def _notify_portal_ws_for_workflow(db: Session, rec: WorkflowRunRecord, *, detail: str) -> None:
    snap = dict(rec.state_snapshot_json or {})
    cid = snap.get("customer_id")
    if not cid and rec.order_id:
        from quorum_api.sandbox_db import SandboxOMSOrder

        ord_row = (
            db.query(SandboxOMSOrder)
            .filter(
                SandboxOMSOrder.tenant_id == rec.tenant_id,
                SandboxOMSOrder.order_id == rec.order_id,
            )
            .first()
        )
        if ord_row is not None:
            cid = ord_row.customer_id
    if cid:
        get_portal_ws_manager().publish_case_update_sync(
            tenant_id=rec.tenant_id,
            customer_id=str(cid),
            workflow_id=rec.workflow_id,
            case_id=rec.case_id,
            ticket_id=snap.get("ticket_id"),
            status=rec.status,
            outcome_type=rec.outcome_type,
            detail=detail,
        )
    get_ops_ws_manager().publish_ops_event_sync(
        tenant_id=rec.tenant_id,
        event_name="WORKFLOW_UPDATED",
        workflow_id=rec.workflow_id,
        case_id=rec.case_id,
        ticket_id=snap.get("ticket_id"),
        status=rec.status,
        detail=detail,
    )


@router.post(
    "/{workflow_id}/followup",
    response_model=WorkflowRunOut,
    summary="Handle a customer follow-up on an active, awaiting, pending-external, or completed workflow",
)
def followup_workflow_case(
    workflow_id: str,
    body: WorkflowFollowUpRequest,
    principal: Principal = Depends(require_permission("policy:evaluate")),
    db: Session = Depends(get_db),
) -> WorkflowRunOut:
    rec = (
        db.query(WorkflowRunRecord)
        .filter(
            WorkflowRunRecord.workflow_id == workflow_id,
            WorkflowRunRecord.tenant_id == principal.tenant_id,
        )
        .first()
    )
    if rec is None:
        raise HTTPException(status_code=404, detail="Workflow run not found in tenant")
    if rec.cancelled or rec.status == "CANCELLED":
        raise HTTPException(status_code=409, detail="Cancelled workflow cannot accept follow-ups")

    if rec.status == "AWAITING_CUSTOMER":
        graph = build_quorum_graph()
        values, pending = run_graph_invoke(
            graph,
            db=db,
            principal=principal,
            thread_id=rec.thread_id,
            payload=Command(
                resume={
                    "order_id": normalize_order_id(body.order_id),
                    "troubleshooting_resolved": body.troubleshooting_resolved,
                    "hardware_fault_confirmed": body.hardware_fault_confirmed,
                    "customer_note": body.message,
                }
            ),
        )
        _sync_record_from_graph(rec, values, pending)
        db.commit()
        db.refresh(rec)
        return _to_workflow_out(rec)

    snap = dict(rec.state_snapshot_json or {})
    ticket_id = snap.get("ticket_id")
    if ticket_id:
        db.add(
            InboundMessageRecord(
                message_id=f"MSG-{uuid.uuid4().hex[:10].upper()}",
                tenant_id=principal.tenant_id,
                ticket_id=ticket_id,
                channel=body.channel,
                external_message_id=f"wf-fup-{uuid.uuid4().hex[:10]}",
                conversation_ref=f"wf-conv-{rec.case_id}",
                sender_ref_hash=hash_sender_ref(principal.email),
                sender_ref_redacted=redact_pii_text(principal.email),
                sender_type="customer",
                redacted_text=redact_pii_text(body.message),
                text_sha256=hash_sender_ref(body.message),
                attachment_refs_json=[],
                received_at=utcnow(),
                created_at=utcnow(),
            )
        )

    events = list(rec.operational_events_json or [])
    events.append(
        OperationalEvent(
            event_id=f"EVT-{uuid.uuid4().hex[:10].upper()}",
            agent="communicator",
            event_type="CUSTOMER_FOLLOWUP_HANDLED",
            status=rec.status,
            timestamp=utcnow(),
            details={"channel": body.channel},
        ).model_dump(mode="json")
    )
    if rec.status == "PENDING_EXTERNAL_ACTION":
        rec.customer_reply = (
            f"Follow-up noted for case {rec.case_id}: external action remains {rec.outcome_type} "
            "(no unauthorized settlement or premature ticket closure performed)."
        )
    elif body.hardware_fault_confirmed:
        rec.status = "ESCALATED"
        rec.outcome_type = "ESCALATED"
        rec.customer_reply = f"Follow-up escalated case {rec.case_id} to human engineering review due to unresolved hardware fault."
    else:
        rec.customer_reply = (
            f"Follow-up recorded on case {rec.case_id}; current verified outcome remains {rec.outcome_type}."
        )
    rec.operational_events_json = events
    rec.version += 1
    rec.updated_at = utcnow()
    db.commit()
    db.refresh(rec)
    _notify_portal_ws_for_workflow(db, rec, detail="Follow-up update recorded.")
    return _to_workflow_out(rec)


@router.post(
    "/{workflow_id}/cancel",
    response_model=WorkflowRunOut,
    summary="Cancel an active or interrupted workflow cleanly",
)
def cancel_workflow_case(
    workflow_id: str,
    principal: Principal = Depends(require_permission("policy:evaluate")),
    db: Session = Depends(get_db),
) -> WorkflowRunOut:
    rec = (
        db.query(WorkflowRunRecord)
        .filter(
            WorkflowRunRecord.workflow_id == workflow_id,
            WorkflowRunRecord.tenant_id == principal.tenant_id,
        )
        .first()
    )
    if rec is None:
        raise HTTPException(status_code=404, detail="Workflow run not found in tenant")
    if rec.status in {"COMPLETED", "CANCELLED"}:
        raise HTTPException(status_code=409, detail=f"Workflow already in terminal status {rec.status}")

    rec.cancelled = True
    rec.status = "CANCELLED"
    rec.active_agent = "communicator"
    events = list(rec.operational_events_json or [])
    events.append(
        OperationalEvent(
            event_id=f"EVT-{uuid.uuid4().hex[:10].upper()}",
            agent="communicator",
            event_type="WORKFLOW_CANCELLED",
            status="CANCELLED",
            timestamp=utcnow(),
            details={"cancelled_by": principal.user_id},
        ).model_dump(mode="json")
    )
    rec.operational_events_json = events
    rec.version += 1
    rec.updated_at = utcnow()

    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="WORKFLOW_CANCELLED",
        resource_type="workflow_run",
        resource_id=workflow_id,
        outcome="ALLOWED",
        metadata={"workflow_status": "CANCELLED"},
    )
    db.commit()
    db.refresh(rec)
    _notify_portal_ws_for_workflow(db, rec, detail="Workflow initialized.")
    return _to_workflow_out(rec)


@router.get(
    "/{workflow_id}",
    response_model=WorkflowRunOut,
    summary="Inspect tenant-scoped workflow execution state and structured operational events",
)
def get_workflow_case(
    workflow_id: str,
    principal: Principal = Depends(require_permission("mcp:read")),
    db: Session = Depends(get_db),
) -> WorkflowRunOut:
    _assert_staff_or_auditor(principal)
    rec = (
        db.query(WorkflowRunRecord)
        .filter(
            WorkflowRunRecord.workflow_id == workflow_id,
            WorkflowRunRecord.tenant_id == principal.tenant_id,
        )
        .first()
    )
    if rec is None:
        raise HTTPException(status_code=404, detail="Workflow run not found in tenant")
    return _to_workflow_out(rec)


@router.get(
    "",
    response_model=dict[str, Any],
    summary="List tenant-scoped multi-agent workflow runs",
)
def list_workflow_cases(
    case_id: str | None = Query(default=None),
    workflow_status: WorkflowStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_permission("mcp:read")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _assert_staff_or_auditor(principal)
    q = db.query(WorkflowRunRecord).filter(WorkflowRunRecord.tenant_id == principal.tenant_id)
    if case_id:
        q = q.filter(WorkflowRunRecord.case_id == case_id)
    if workflow_status:
        q = q.filter(WorkflowRunRecord.status == workflow_status)
    total = q.count()
    rows = q.order_by(WorkflowRunRecord.created_at.desc()).offset(offset).limit(limit).all()
    return {
        "items": [_to_workflow_out(r).model_dump(mode="json") for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }
