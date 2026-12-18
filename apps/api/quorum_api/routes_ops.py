from __future__ import annotations

import uuid
from typing import cast

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from langgraph.types import Command
from quorum_contracts import (
    AttachmentUploadOut,
    BenchmarkReportOut,
    OpsApprovalDetailOut,
    OpsApprovalReviewDecisionOut,
    OpsApprovalReviewDecisionRequest,
    OpsAssignRequest,
    OpsCaseWorkspaceOut,
    OpsEscalationItem,
    OpsMetricDefinition,
    OpsOverviewMetricsOut,
    OpsPolicyPackOut,
    OpsPolicyRuleOut,
    OpsTenantSettingsOut,
    OpsTicketInboxItem,
    OpsUserRoleItem,
    OpsUserRoleUpdateRequest,
    PaginatedResponse,
    PolicyEvidenceRef,
    QuorumRole,
)
from sqlalchemy.orm import Session

from policies.loader import load_policy_pack
from quorum_api import db as api_db
from quorum_api.config import REPO_ROOT, settings
from quorum_api.db import get_db, utcnow
from quorum_api.intake.pipeline import _to_ticket_out
from quorum_api.intake_db import IntakeTicketRecord, TicketLifecycleEventRecord
from quorum_api.ledger_db import ResolutionProofReceiptRecord
from quorum_api.mcp import to_operation_out
from quorum_api.mcp_db import MCPOperationRecord
from quorum_api.ops_ws import get_ops_ws_manager
from quorum_api.orchestrator import build_quorum_graph, get_model_availability, run_graph_invoke
from quorum_api.orchestrator_db import WorkflowRunRecord
from quorum_api.policy import approve_request, reject_request, request_more_info
from quorum_api.policy_db import ApprovalRequestRecord, PolicyDecisionRecord
from quorum_api.recovery_db import DeadLetterRecord, IncidentRecord, OperationalAlertRecord
from quorum_api.resilience import acquire_case_lock
from quorum_api.routes_workflows import (
    _as_utc,
    _notify_portal_ws_for_workflow,
    _sync_record_from_graph,
    _to_workflow_out,
)
from quorum_api.security.audit import record_security_event
from quorum_api.security.oidc import verify_oidc_jwt
from quorum_api.security.rbac import (
    ROLE_PERMISSIONS,
    Principal,
    require_any_permission,
    require_permission,
)
from quorum_api.security_db import (
    CaseAttachmentRecord,
    TenantMembershipRecord,
    TenantRecord,
    UserAccountRecord,
    UserSessionRecord,
)
from quorum_api.verification import to_full_receipt

router = APIRouter(prefix="/api/v1/ops", tags=["supervisor-command-centre"])

_STAFF_ROLES = frozenset({"support_agent", "supervisor", "finance_approver", "tenant_admin", "auditor"})


def _assert_staff(principal: Principal) -> None:
    if principal.role not in _STAFF_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operations Command Centre requires a staff or auditor role.",
        )


def _enrich_approval_detail(
    db: Session,
    *,
    req: ApprovalRequestRecord,
    wf_by_case: dict[str, WorkflowRunRecord] | None = None,
    dec_by_id: dict[str, PolicyDecisionRecord] | None = None,
) -> OpsApprovalDetailOut:
    dec = (
        dec_by_id.get(req.decision_id)
        if dec_by_id is not None
        else db.query(PolicyDecisionRecord)
        .filter(
            PolicyDecisionRecord.tenant_id == req.tenant_id,
            PolicyDecisionRecord.decision_id == req.decision_id,
        )
        .first()
    )
    wf = (
        wf_by_case.get(req.case_id)
        if wf_by_case is not None
        else db.query(WorkflowRunRecord)
        .filter(
            WorkflowRunRecord.tenant_id == req.tenant_id,
            WorkflowRunRecord.case_id == req.case_id,
        )
        .order_by(WorkflowRunRecord.created_at.desc())
        .first()
    )
    age_s = max(0, int((utcnow() - _as_utc(req.created_at)).total_seconds()))
    fresh_label = (
        f"Snapshot captured {age_s // 60}m ago (re-evaluated live at execution)"
        if age_s >= 60
        else f"Snapshot captured {age_s}s ago (verified fresh)"
    )
    return OpsApprovalDetailOut(
        approval_id=req.approval_id,
        tenant_id=req.tenant_id,
        case_id=req.case_id,
        ticket_id=req.ticket_id,
        decision_id=req.decision_id,
        order_id=req.order_id,
        workflow_id=wf.workflow_id if wf is not None else None,
        proposed_action=req.proposed_action,
        parameters=dict(req.parameters_json or {}),
        parameters_hash=req.parameters_hash,
        amount_minor=req.amount_minor,
        currency=req.currency,
        evidence_refs=[PolicyEvidenceRef(**e) for e in (req.evidence_refs_json or [])],
        policy_version=req.policy_version,
        policy_pack=dec.policy_pack if dec is not None else "quorum-synthetic",
        rule_id=dec.rule_id if dec is not None else None,
        risk_tier=dec.risk_tier if dec is not None else "T2",  # type: ignore[arg-type]
        clause_ids=list(req.clause_ids_json or []),
        before_preview=dict(req.before_preview_json or {}),
        after_preview=dict(req.after_preview_json or {}),
        evidence_freshness_label=fresh_label,
        requires_explicit_review=True,
        required_roles=list(req.required_roles_json or []),  # type: ignore[arg-type]
        requires_dual_approval=req.requires_dual_approval,
        requested_by_user_id=req.requested_by_user_id,
        status=req.status,  # type: ignore[arg-type]
        approver_1_user_id=req.approver_1_user_id,
        approver_1_role=req.approver_1_role,
        approved_1_at=req.approved_1_at,
        approver_2_user_id=req.approver_2_user_id,
        approver_2_role=req.approver_2_role,
        approved_2_at=req.approved_2_at,
        decision_note=req.decision_note,
        info_request_prompt=req.info_request_prompt,
        expires_at=req.expires_at,
        version=req.version,
        created_at=req.created_at,
        updated_at=req.updated_at,
    )


@router.get("/overview", response_model=OpsOverviewMetricsOut)
def get_ops_overview(
    principal: Principal = Depends(require_any_permission("ticketing:read", "audit:read", "approvals:read")),
    db: Session = Depends(get_db),
) -> OpsOverviewMetricsOut:
    _assert_staff(principal)
    tid = principal.tenant_id
    now = utcnow()

    all_tickets = db.query(IntakeTicketRecord).filter(IntakeTicketRecord.tenant_id == tid).all()
    total_tickets = len(all_tickets)
    open_tickets = sum(1 for t in all_tickets if t.status != "RESOLVED")
    escalated_tickets = sum(1 for t in all_tickets if t.status == "ESCALATED")
    sla_breached_tickets = sum(
        1 for t in all_tickets if t.status != "RESOLVED" and _as_utc(t.sla_resolution_due_at) < now
    )

    pending_approvals = (
        db.query(ApprovalRequestRecord)
        .filter(
            ApprovalRequestRecord.tenant_id == tid,
            ApprovalRequestRecord.status.in_(["PENDING", "PARTIALLY_APPROVED"]),
        )
        .count()
    )
    verified_resolutions = (
        db.query(ResolutionProofReceiptRecord)
        .filter(
            ResolutionProofReceiptRecord.tenant_id == tid,
            ResolutionProofReceiptRecord.verification_outcome.in_(["VERIFIED_SUCCESS", "PARTIAL_COMPLETION"]),
        )
        .count()
    )
    active_workflows = (
        db.query(WorkflowRunRecord)
        .filter(
            WorkflowRunRecord.tenant_id == tid,
            WorkflowRunRecord.status.in_(["RUNNING", "AWAITING_CUSTOMER", "AWAITING_APPROVAL"]),
        )
        .count()
    )
    mcp_tool_calls_total = db.query(MCPOperationRecord).filter(MCPOperationRecord.tenant_id == tid).count()
    mcp_tool_failures = (
        db.query(MCPOperationRecord)
        .filter(
            MCPOperationRecord.tenant_id == tid,
            MCPOperationRecord.status.in_(["DENIED", "FAILED", "OUTCOME_UNCERTAIN"]),
        )
        .count()
    )
    open_incidents = (
        db.query(IncidentRecord)
        .filter(IncidentRecord.tenant_id == tid, IncidentRecord.status != "RESOLVED")
        .count()
    )
    dead_letter_jobs = db.query(DeadLetterRecord).filter(DeadLetterRecord.tenant_id == tid).count()
    active_alerts = (
        db.query(OperationalAlertRecord)
        .filter(OperationalAlertRecord.tenant_id == tid, OperationalAlertRecord.acknowledged.is_(False))
        .count()
    )

    definitions = [
        OpsMetricDefinition(
            key="open_tickets",
            label="Open Support Tickets",
            value=open_tickets,
            formula="COUNT(*) FROM intake_tickets WHERE tenant_id = :tenant AND status != 'RESOLVED'",
            source_table="intake_tickets",
        ),
        OpsMetricDefinition(
            key="pending_approvals",
            label="Pending T2 Approvals",
            value=pending_approvals,
            formula="COUNT(*) FROM approval_requests WHERE tenant_id = :tenant AND status IN ('PENDING', 'PARTIALLY_APPROVED')",
            source_table="approval_requests",
        ),
        OpsMetricDefinition(
            key="escalated_tickets",
            label="Escalated Tickets",
            value=escalated_tickets,
            formula="COUNT(*) FROM intake_tickets WHERE tenant_id = :tenant AND status = 'ESCALATED'",
            source_table="intake_tickets",
        ),
        OpsMetricDefinition(
            key="sla_breached_tickets",
            label="SLA Breached Open Tickets",
            value=sla_breached_tickets,
            formula="COUNT(*) FROM intake_tickets WHERE status != 'RESOLVED' AND sla_resolution_due_at < NOW()",
            source_table="intake_tickets",
        ),
        OpsMetricDefinition(
            key="verified_resolutions",
            label="Verified Proof Receipts",
            value=verified_resolutions,
            formula="COUNT(*) FROM resolution_proof_receipts WHERE verification_outcome IN ('VERIFIED_SUCCESS', 'PARTIAL_COMPLETION')",
            source_table="resolution_proof_receipts",
        ),
        OpsMetricDefinition(
            key="mcp_tool_calls_total",
            label="Gateway Tool Calls",
            value=mcp_tool_calls_total,
            formula="COUNT(*) FROM mcp_operations WHERE tenant_id = :tenant",
            source_table="mcp_operations",
        ),
        OpsMetricDefinition(
            key="open_incidents",
            label="Open Operational Incidents",
            value=open_incidents,
            formula="COUNT(*) FROM incident_records WHERE tenant_id = :tenant AND status != 'RESOLVED'",
            source_table="incident_records",
        ),
    ]

    return OpsOverviewMetricsOut(
        tenant_id=tid,
        computed_at=now,
        total_tickets=total_tickets,
        open_tickets=open_tickets,
        pending_approvals=pending_approvals,
        escalated_tickets=escalated_tickets,
        sla_breached_tickets=sla_breached_tickets,
        verified_resolutions=verified_resolutions,
        active_workflows=active_workflows,
        mcp_tool_calls_total=mcp_tool_calls_total,
        mcp_tool_failures=mcp_tool_failures,
        open_incidents=open_incidents,
        dead_letter_jobs=dead_letter_jobs,
        active_alerts=active_alerts,
        metric_definitions=definitions,
    )


@router.get("/evaluation-summary", response_model=BenchmarkReportOut)
def get_ops_evaluation_summary(
    principal: Principal = Depends(require_any_permission("ticketing:read", "audit:read", "approvals:read")),
) -> BenchmarkReportOut:
    """Return the persisted evaluation suite report (target checks vs measured outcomes) without fabrication."""
    _assert_staff(principal)
    report_path = REPO_ROOT / "reports" / "phase15_evaluation_report.json"
    if not report_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Evaluation benchmark report has not been generated yet.",
        )
    return BenchmarkReportOut.model_validate_json(report_path.read_text(encoding="utf-8"))


@router.get("/tickets", response_model=PaginatedResponse[OpsTicketInboxItem])
def list_ops_tickets(
    q: str | None = Query(default=None),
    ticket_status: str | None = Query(default=None, alias="status"),
    priority: str | None = Query(default=None),
    channel: str | None = Query(default=None),
    escalated_only: bool = Query(default=False),
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_any_permission("ticketing:read", "approvals:read", "audit:read")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[OpsTicketInboxItem]:
    _assert_staff(principal)
    tid = principal.tenant_id
    query = db.query(IntakeTicketRecord).filter(IntakeTicketRecord.tenant_id == tid)
    if ticket_status:
        query = query.filter(IntakeTicketRecord.status == ticket_status.upper().strip())
    if escalated_only:
        query = query.filter(IntakeTicketRecord.status == "ESCALATED")
    if priority:
        query = query.filter(IntakeTicketRecord.priority == priority.upper().strip())
    if channel:
        query = query.filter(IntakeTicketRecord.primary_channel == channel.lower().strip())

    rows = query.order_by(IntakeTicketRecord.updated_at.desc()).all()
    if q and q.strip():
        needle = q.strip().lower()
        rows = [
            r
            for r in rows
            if needle in r.ticket_id.lower()
            or needle in r.subject.lower()
            or (r.order_id or "").lower().find(needle) >= 0
            or (r.customer_id or "").lower().find(needle) >= 0
        ]

    total = len(rows)
    paged = rows[offset : offset + limit]

    workflows = (
        db.query(WorkflowRunRecord)
        .filter(WorkflowRunRecord.tenant_id == tid)
        .order_by(WorkflowRunRecord.updated_at.desc())
        .all()
    )
    wf_by_ticket: dict[str, WorkflowRunRecord] = {}
    for wf in workflows:
        snap = dict(wf.state_snapshot_json or {})
        t_ref = snap.get("ticket_id")
        if t_ref and str(t_ref) not in wf_by_ticket:
            wf_by_ticket[str(t_ref)] = wf

    now = utcnow()
    items: list[OpsTicketInboxItem] = []
    for t in paged:
        wf_match = wf_by_ticket.get(t.ticket_id)
        due = _as_utc(t.sla_resolution_due_at)
        rem_min = int((due - now).total_seconds() // 60)
        items.append(
            OpsTicketInboxItem(
                ticket_id=t.ticket_id,
                case_id=wf_match.case_id if wf_match else None,
                workflow_id=wf_match.workflow_id if wf_match else None,
                workflow_status=wf_match.status if wf_match else None,
                subject=t.subject,
                customer_id=t.customer_id,
                identity_verified=t.identity_verified,
                order_id=t.order_id,
                primary_channel=t.primary_channel,
                status=t.status,
                priority=t.priority,
                urgency=t.urgency,
                primary_intent=t.primary_intent,
                prompt_injection_detected=t.prompt_injection_detected,
                clarification_needed=t.clarification_needed,
                assigned_to_user_id=t.assigned_to_user_id,
                assigned_at=t.assigned_at,
                sla_resolution_due_at=t.sla_resolution_due_at,
                sla_breached=t.status != "RESOLVED" and due < now,
                sla_remaining_minutes=rem_min,
                created_at=t.created_at,
                updated_at=t.updated_at,
            )
        )
    return PaginatedResponse[OpsTicketInboxItem](items=items, total=total, limit=limit, offset=offset)


@router.get("/cases/{case_ref}", response_model=OpsCaseWorkspaceOut)
def get_ops_case_workspace(
    case_ref: str,
    principal: Principal = Depends(require_any_permission("ticketing:read", "approvals:read", "audit:read")),
    db: Session = Depends(get_db),
) -> OpsCaseWorkspaceOut:
    _assert_staff(principal)
    tid = principal.tenant_id

    wf = (
        db.query(WorkflowRunRecord)
        .filter(
            WorkflowRunRecord.tenant_id == tid,
            WorkflowRunRecord.workflow_id == case_ref,
        )
        .first()
    )
    if wf is None:
        wf = (
            db.query(WorkflowRunRecord)
            .filter(WorkflowRunRecord.tenant_id == tid, WorkflowRunRecord.case_id == case_ref)
            .order_by(WorkflowRunRecord.updated_at.desc())
            .first()
        )

    ticket = (
        db.query(IntakeTicketRecord)
        .filter(
            IntakeTicketRecord.tenant_id == tid,
            IntakeTicketRecord.ticket_id == case_ref,
        )
        .first()
    )
    if ticket is None and wf is not None:
        snap = dict(wf.state_snapshot_json or {})
        if snap.get("ticket_id"):
            ticket = (
                db.query(IntakeTicketRecord)
                .filter(
                    IntakeTicketRecord.tenant_id == tid,
                    IntakeTicketRecord.ticket_id == snap["ticket_id"],
                )
                .first()
            )
    if wf is None and ticket is not None:
        for cand in (
            db.query(WorkflowRunRecord)
            .filter(WorkflowRunRecord.tenant_id == tid)
            .order_by(WorkflowRunRecord.updated_at.desc())
            .all()
        ):
            if (cand.state_snapshot_json or {}).get("ticket_id") == ticket.ticket_id:
                wf = cand
                break

    if wf is None and ticket is None:
        raise HTTPException(status_code=404, detail="Case or ticket not found in tenant.")

    lookup_case_id = wf.case_id if wf is not None else case_ref
    ops_rows = (
        db.query(MCPOperationRecord)
        .filter(
            MCPOperationRecord.tenant_id == tid,
            MCPOperationRecord.case_id == lookup_case_id,
        )
        .order_by(MCPOperationRecord.created_at.asc())
        .all()
    )
    app_rows = (
        db.query(ApprovalRequestRecord)
        .filter(
            ApprovalRequestRecord.tenant_id == tid,
            ApprovalRequestRecord.case_id == lookup_case_id,
        )
        .order_by(ApprovalRequestRecord.created_at.desc())
        .all()
    )
    proof_rec = (
        db.query(ResolutionProofReceiptRecord)
        .filter(
            ResolutionProofReceiptRecord.tenant_id == tid,
            ResolutionProofReceiptRecord.case_id == lookup_case_id,
        )
        .order_by(ResolutionProofReceiptRecord.created_at.desc())
        .first()
    )
    atts: list[CaseAttachmentRecord] = []
    if ticket is not None:
        atts = (
            db.query(CaseAttachmentRecord)
            .filter(
                CaseAttachmentRecord.tenant_id == tid,
                CaseAttachmentRecord.ticket_id == ticket.ticket_id,
            )
            .order_by(CaseAttachmentRecord.created_at.asc())
            .all()
        )

    wf_out = _to_workflow_out(wf) if wf is not None else None
    # Never expose internal credential tokens in supervisor workspace payload
    if wf_out is not None and isinstance(wf_out.approvals, dict) and "credential_token" in wf_out.approvals:
        wf_out.approvals = {k: v for k, v in wf_out.approvals.items() if k != "credential_token"}

    return OpsCaseWorkspaceOut(
        ticket=_to_ticket_out(db, ticket) if ticket is not None else None,
        workflow=wf_out,
        operations=[to_operation_out(op) for op in ops_rows],
        approvals=[_enrich_approval_detail(db, req=a) for a in app_rows],
        proof_receipt=to_full_receipt(proof_rec) if proof_rec is not None else None,
        attachments=[
            AttachmentUploadOut(
                attachment_id=a.attachment_id,
                tenant_id=a.tenant_id,
                ticket_id=a.ticket_id,
                filename=a.filename,
                content_type=a.content_type,
                size_bytes=a.size_bytes,
                sha256=a.sha256,
                scan_status=a.scan_status,  # type: ignore[arg-type]
                quarantine_reason=a.quarantine_reason,
                s3_key=a.s3_key,
                created_at=a.created_at,
            )
            for a in atts
        ],
    )


@router.get("/approvals", response_model=PaginatedResponse[OpsApprovalDetailOut])
def list_ops_approvals(
    approval_status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_permission("approvals:read")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[OpsApprovalDetailOut]:
    _assert_staff(principal)
    tid = principal.tenant_id
    q = db.query(ApprovalRequestRecord).filter(ApprovalRequestRecord.tenant_id == tid)
    if approval_status:
        q = q.filter(ApprovalRequestRecord.status == approval_status.upper().strip())
    total = q.count()
    rows = q.order_by(ApprovalRequestRecord.created_at.desc()).offset(offset).limit(limit).all()

    wfs = (
        db.query(WorkflowRunRecord)
        .filter(WorkflowRunRecord.tenant_id == tid)
        .order_by(WorkflowRunRecord.created_at.desc())
        .all()
    )
    wf_by_case: dict[str, WorkflowRunRecord] = {}
    for w in wfs:
        wf_by_case.setdefault(w.case_id, w)

    decs = db.query(PolicyDecisionRecord).filter(PolicyDecisionRecord.tenant_id == tid).all()
    dec_by_id = {d.decision_id: d for d in decs}

    return PaginatedResponse[OpsApprovalDetailOut](
        items=[_enrich_approval_detail(db, req=r, wf_by_case=wf_by_case, dec_by_id=dec_by_id) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("/approvals/{approval_id}/review-and-decide", response_model=OpsApprovalReviewDecisionOut)
def review_and_decide_approval(
    approval_id: str,
    body: OpsApprovalReviewDecisionRequest,
    principal: Principal = Depends(require_permission("approvals:decide")),
    db: Session = Depends(get_db),
) -> OpsApprovalReviewDecisionOut:
    _assert_staff(principal)
    if not body.confirm_exact_action_reviewed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit review confirmation of exact proposed action and amount is required.",
        )

    rec = (
        db.query(ApprovalRequestRecord)
        .filter(
            ApprovalRequestRecord.tenant_id == principal.tenant_id,
            ApprovalRequestRecord.approval_id == approval_id,
        )
        .first()
    )
    if rec is None:
        raise HTTPException(status_code=404, detail="Approval request not found in tenant.")
    if rec.proposed_action != body.expected_proposed_action or rec.amount_minor != body.expected_amount_minor:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Approval parameters differ from expected review snapshot; refresh before deciding.",
        )

    if body.decision == "approve":
        with acquire_case_lock(principal.tenant_id, approval_id):
            app_out = approve_request(db, approval_id=approval_id, principal=principal, note=body.note)
    elif body.decision == "reject":
        with acquire_case_lock(principal.tenant_id, approval_id):
            app_out = reject_request(db, approval_id=approval_id, principal=principal, note=body.note)
    else:
        with acquire_case_lock(principal.tenant_id, approval_id):
            app_out = request_more_info(db, approval_id=approval_id, principal=principal, question=body.note)

    wf_out = None
    wf = (
        db.query(WorkflowRunRecord)
        .filter(
            WorkflowRunRecord.tenant_id == principal.tenant_id,
            WorkflowRunRecord.case_id == app_out.case_id,
        )
        .order_by(WorkflowRunRecord.updated_at.desc())
        .first()
    )
    if (
        body.auto_resume_workflow
        and wf is not None
        and wf.status == "AWAITING_APPROVAL"
        and (
            (app_out.status == "APPROVED" and app_out.issued_credential_token) or app_out.status == "REJECTED"
        )
    ):
        resume_payload = (
            {
                "approved": True,
                "approval_id": app_out.approval_id,
                "credential_token": app_out.issued_credential_token,
                "note": body.note,
            }
            if app_out.status == "APPROVED"
            else {
                "approved": False,
                "approval_id": app_out.approval_id,
                "note": body.note,
            }
        )
        graph = build_quorum_graph()
        values, pending = run_graph_invoke(
            graph,
            db=db,
            principal=principal,
            thread_id=wf.thread_id,
            payload=Command(resume=resume_payload),
        )
        _sync_record_from_graph(wf, values, pending)
        db.commit()
        db.refresh(wf)
        wf_out = _to_workflow_out(wf)
        _notify_portal_ws_for_workflow(
            db,
            wf,
            detail=f"Human review decision applied ({app_out.status}).",
        )
    elif wf is not None:
        _notify_portal_ws_for_workflow(
            db,
            wf,
            detail=f"Approval status updated: {app_out.status}",
        )

    get_ops_ws_manager().publish_ops_event_sync(
        tenant_id=principal.tenant_id,
        event_name="APPROVAL_DECIDED",
        workflow_id=wf.workflow_id if wf else None,
        case_id=app_out.case_id,
        approval_id=app_out.approval_id,
        status=wf.status if wf else app_out.status,
        detail=f"Approval {app_out.approval_id} -> {app_out.status}",
    )
    return OpsApprovalReviewDecisionOut(approval=app_out, workflow=wf_out)


@router.get("/escalations", response_model=PaginatedResponse[OpsEscalationItem])
def list_ops_escalations(
    assigned_only: bool | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_any_permission("ticketing:read", "audit:read", "approvals:read")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[OpsEscalationItem]:
    _assert_staff(principal)
    tid = principal.tenant_id
    now = utcnow()

    tickets = (
        db.query(IntakeTicketRecord)
        .filter(IntakeTicketRecord.tenant_id == tid)
        .order_by(IntakeTicketRecord.sla_resolution_due_at.asc())
        .all()
    )
    esc_rows = [
        t
        for t in tickets
        if t.status == "ESCALATED" or (t.status != "RESOLVED" and _as_utc(t.sla_resolution_due_at) < now)
    ]
    if assigned_only is True:
        esc_rows = [t for t in esc_rows if t.assigned_to_user_id is not None]
    elif assigned_only is False:
        esc_rows = [t for t in esc_rows if t.assigned_to_user_id is None]

    total = len(esc_rows)
    paged = esc_rows[offset : offset + limit]

    wfs = db.query(WorkflowRunRecord).filter(WorkflowRunRecord.tenant_id == tid).all()
    wf_by_tkt: dict[str, WorkflowRunRecord] = {}
    for w in wfs:
        t_ref = (w.state_snapshot_json or {}).get("ticket_id")
        if t_ref:
            wf_by_tkt[str(t_ref)] = w

    incidents = (
        db.query(IncidentRecord)
        .filter(IncidentRecord.tenant_id == tid)
        .order_by(IncidentRecord.created_at.desc())
        .all()
    )
    inc_by_case = {i.case_id: i for i in incidents}

    items: list[OpsEscalationItem] = []
    for t in paged:
        wf_m = wf_by_tkt.get(t.ticket_id)
        inc_m = inc_by_case.get(wf_m.case_id) if wf_m else None
        due = _as_utc(t.sla_resolution_due_at)
        items.append(
            OpsEscalationItem(
                ticket_id=t.ticket_id,
                case_id=wf_m.case_id if wf_m else None,
                workflow_id=wf_m.workflow_id if wf_m else None,
                subject=t.subject,
                customer_id=t.customer_id,
                order_id=t.order_id,
                priority=t.priority,
                status=t.status,
                assigned_to_user_id=t.assigned_to_user_id,
                assigned_at=t.assigned_at,
                escalated_at=t.escalated_at,
                sla_resolution_due_at=t.sla_resolution_due_at,
                sla_breached=due < now,
                sla_remaining_minutes=int((due - now).total_seconds() // 60),
                incident_id=inc_m.incident_id if inc_m else None,
                incident_summary=inc_m.summary if inc_m else None,
            )
        )
    return PaginatedResponse[OpsEscalationItem](items=items, total=total, limit=limit, offset=offset)


@router.post("/escalations/{ticket_id}/assign", response_model=OpsEscalationItem)
def assign_escalated_ticket(
    ticket_id: str,
    body: OpsAssignRequest,
    principal: Principal = Depends(require_any_permission("ticketing:write", "approvals:decide")),
    db: Session = Depends(get_db),
) -> OpsEscalationItem:
    _assert_staff(principal)
    tid = principal.tenant_id
    tkt = (
        db.query(IntakeTicketRecord)
        .filter(IntakeTicketRecord.tenant_id == tid, IntakeTicketRecord.ticket_id == ticket_id)
        .first()
    )
    if tkt is None:
        raise HTTPException(status_code=404, detail="Ticket not found in tenant.")

    member = (
        db.query(TenantMembershipRecord)
        .filter(
            TenantMembershipRecord.tenant_id == tid,
            TenantMembershipRecord.user_id == body.assignee_user_id,
        )
        .first()
    )
    if member is None or member.role == "customer":
        raise HTTPException(
            status_code=400,
            detail="Assignee must be an active staff member within the tenant.",
        )

    now = utcnow()
    tkt.assigned_to_user_id = body.assignee_user_id
    tkt.assigned_at = now
    tkt.version += 1
    tkt.updated_at = now

    db.add(
        TicketLifecycleEventRecord(
            event_id=f"EVT-{uuid.uuid4().hex[:10].upper()}",
            tenant_id=tid,
            ticket_id=tkt.ticket_id,
            from_status=tkt.status,
            to_status=tkt.status,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            reason=f"Assigned to {body.assignee_user_id}" + (f": {body.note}" if body.note else ""),
            occurred_at=now,
        )
    )
    record_security_event(
        db,
        tenant_id=tid,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="ESCALATION_ASSIGNED",
        resource_type="intake_ticket",
        resource_id=tkt.ticket_id,
        outcome="ALLOWED",
        metadata={"assignee_user_id": body.assignee_user_id},
    )
    db.commit()
    db.refresh(tkt)

    get_ops_ws_manager().publish_ops_event_sync(
        tenant_id=tid,
        event_name="ESCALATION_ASSIGNED",
        ticket_id=tkt.ticket_id,
        status=tkt.status,
        detail=f"Assigned to {body.assignee_user_id}",
    )
    due = _as_utc(tkt.sla_resolution_due_at)
    return OpsEscalationItem(
        ticket_id=tkt.ticket_id,
        case_id=None,
        workflow_id=None,
        subject=tkt.subject,
        customer_id=tkt.customer_id,
        order_id=tkt.order_id,
        priority=tkt.priority,
        status=tkt.status,
        assigned_to_user_id=tkt.assigned_to_user_id,
        assigned_at=tkt.assigned_at,
        escalated_at=tkt.escalated_at,
        sla_resolution_due_at=tkt.sla_resolution_due_at,
        sla_breached=due < now,
        sla_remaining_minutes=int((due - now).total_seconds() // 60),
    )


@router.get("/policies", response_model=OpsPolicyPackOut)
def get_ops_policy_pack(
    principal: Principal = Depends(require_any_permission("kb:read", "audit:read", "policy:evaluate")),
) -> OpsPolicyPackOut:
    _assert_staff(principal)
    pack = load_policy_pack(settings.quorum_synthetic_policy_pack_path)
    now = utcnow()
    expired = bool(pack.expires_at is not None and _as_utc(pack.expires_at) < now)
    return OpsPolicyPackOut(
        policy_pack=pack.policy_pack,
        version=pack.version,
        effective_from=pack.effective_from,
        expires_at=pack.expires_at,
        is_synthetic="SYNTHETIC" in pack.classification.upper(),
        expired=expired,
        thresholds=dict(pack.thresholds),
        rules=[
            OpsPolicyRuleOut(
                id=r.id,
                title=r.title,
                clause=r.clause,
                applies_to=r.applies_to,
                eligible_when=list(r.eligible_when),
                tier=dict(r.tier),
                action=r.action or r.action_t1 or r.action_t0,
                reversible=r.reversible,
                required_approval_roles=list(r.required_approval_roles),
                description=r.description,
            )
            for r in pack.rules
        ],
    )


@router.get("/tenant-settings", response_model=OpsTenantSettingsOut)
def get_ops_tenant_settings(
    principal: Principal = Depends(require_any_permission("tenants:manage", "audit:read", "ticketing:read")),
    db: Session = Depends(get_db),
) -> OpsTenantSettingsOut:
    _assert_staff(principal)
    tid = principal.tenant_id
    tenant = db.query(TenantRecord).filter(TenantRecord.tenant_id == tid).first()
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")

    avail = get_model_availability()
    members = (
        db.query(TenantMembershipRecord, UserAccountRecord)
        .join(UserAccountRecord, TenantMembershipRecord.user_id == UserAccountRecord.user_id)
        .filter(TenantMembershipRecord.tenant_id == tid)
        .order_by(UserAccountRecord.user_id.asc())
        .all()
    )
    users: list[OpsUserRoleItem] = []
    for mem, usr in members:
        role_typed = cast(QuorumRole, mem.role)
        users.append(
            OpsUserRoleItem(
                user_id=usr.user_id,
                email=usr.email,
                full_name=usr.full_name,
                role=role_typed,
                linked_customer_id=usr.linked_customer_id,
                is_active=usr.is_active,
                permissions=sorted(ROLE_PERMISSIONS.get(role_typed, frozenset())),
            )
        )

    return OpsTenantSettingsOut(
        tenant_id=tenant.tenant_id,
        tenant_name=tenant.name,
        status=tenant.status,
        environment=settings.quorum_env,
        oidc_mode=settings.quorum_oidc_mode,
        chaos_switchboard_enabled=bool(
            settings.quorum_env.lower().strip() != "production" and settings.quorum_chaos_switchboard_enabled
        ),
        planner_model=avail.planner_model,
        worker_model=avail.worker_model,
        users=users,
    )


@router.post("/users/{user_id}/role", response_model=OpsUserRoleItem)
def update_ops_user_role(
    user_id: str,
    body: OpsUserRoleUpdateRequest,
    principal: Principal = Depends(require_permission("tenants:manage")),
    db: Session = Depends(get_db),
) -> OpsUserRoleItem:
    _assert_staff(principal)
    if user_id == principal.user_id:
        raise HTTPException(status_code=400, detail="Administrators cannot modify their own role assignment.")
    tid = principal.tenant_id
    mem = (
        db.query(TenantMembershipRecord)
        .filter(TenantMembershipRecord.tenant_id == tid, TenantMembershipRecord.user_id == user_id)
        .first()
    )
    usr = db.query(UserAccountRecord).filter(UserAccountRecord.user_id == user_id).first()
    if mem is None or usr is None:
        raise HTTPException(status_code=404, detail="User membership not found in tenant.")

    old_role = mem.role
    mem.role = body.role
    record_security_event(
        db,
        tenant_id=tid,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="PRIVILEGED_ACTION",
        resource_type="tenant_membership",
        resource_id=user_id,
        outcome="ALLOWED",
        metadata={"action": "role_change", "from_role": old_role, "to_role": body.role},
    )
    db.commit()
    role_typed = cast(QuorumRole, mem.role)
    return OpsUserRoleItem(
        user_id=usr.user_id,
        email=usr.email,
        full_name=usr.full_name,
        role=role_typed,
        linked_customer_id=usr.linked_customer_id,
        is_active=usr.is_active,
        permissions=sorted(ROLE_PERMISSIONS.get(role_typed, frozenset())),
    )


def _authenticate_ops_websocket_token(raw_token: str) -> Principal | None:
    if not raw_token:
        return None
    try:
        claims = verify_oidc_jwt(raw_token)
    except HTTPException:
        return None
    subject = str(claims.get("sub") or "")
    tenant_id = str(claims.get("tenant_id") or "")
    session_id = str(claims.get("sid") or "")
    if not subject or not tenant_id:
        return None

    with api_db.SessionLocal() as db:
        user = db.query(UserAccountRecord).filter(UserAccountRecord.subject == subject).first()
        if not user or not user.is_active:
            return None
        if session_id:
            sess = (
                db.query(UserSessionRecord)
                .filter(
                    UserSessionRecord.session_id == session_id,
                    UserSessionRecord.user_id == user.user_id,
                )
                .first()
            )
            if not sess or sess.revoked:
                return None
            exp = sess.expires_at
            now = utcnow()
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=now.tzinfo)
            if exp < now:
                return None
        mem = (
            db.query(TenantMembershipRecord)
            .filter(
                TenantMembershipRecord.tenant_id == tenant_id,
                TenantMembershipRecord.user_id == user.user_id,
            )
            .first()
        )
        if mem is None or mem.role not in _STAFF_ROLES:
            return None
        role_typed = cast(QuorumRole, mem.role)
        return Principal(
            user_id=user.user_id,
            subject=user.subject,
            email=user.email,
            tenant_id=tenant_id,
            role=role_typed,
            customer_id=user.linked_customer_id,
            permissions=ROLE_PERMISSIONS.get(role_typed, frozenset()),
            auth_method="bearer",
        )


@router.websocket("/ws")
async def ops_websocket(
    websocket: WebSocket,
    token: str | None = Query(default=None),
) -> None:
    cookie_tok = websocket.cookies.get(settings.quorum_session_cookie_name, "").strip()
    raw_token = (token or "").strip() or cookie_tok
    principal = _authenticate_ops_websocket_token(raw_token)
    if principal is None:
        await websocket.close(code=4008)
        return

    mgr = get_ops_ws_manager()
    await mgr.connect(websocket, tenant_id=principal.tenant_id)
    try:
        await websocket.send_json(
            {
                "type": "connected",
                "tenant_id": principal.tenant_id,
                "timestamp": utcnow().isoformat(),
            }
        )
        while True:
            msg = await websocket.receive_json()
            if isinstance(msg, dict) and msg.get("type") == "ping":
                await websocket.send_json({"type": "pong", "timestamp": utcnow().isoformat()})
    except WebSocketDisconnect:
        mgr.disconnect(websocket, tenant_id=principal.tenant_id)
    except Exception:
        mgr.disconnect(websocket, tenant_id=principal.tenant_id)
