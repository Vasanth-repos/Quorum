from __future__ import annotations

import uuid
from datetime import timezone
from typing import Any, Literal, cast

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from langgraph.types import Command
from quorum_contracts import (
    CustomerProofReceiptOut,
    PortalAccountOut,
    PortalApprovalState,
    PortalApprovalSummary,
    PortalAttachmentOut,
    PortalCaseCreateRequest,
    PortalCaseDetail,
    PortalCaseFeedbackOut,
    PortalCaseSummary,
    PortalClarificationRequest,
    PortalConversationMessage,
    PortalEscalationSummary,
    PortalFeedbackRequest,
    PortalOrderLineItem,
    PortalOrderOut,
    PortalRefundDraftSummary,
    PortalReopenRequest,
    PortalReplacementSummary,
    PortalShipmentSummary,
    PortalTimelineStep,
    PortalTrackingEventSummary,
    PortalVerifiedActionSummary,
    QuorumRole,
)
from sqlalchemy.orm import Session

from quorum_api import db as api_db
from quorum_api.config import settings
from quorum_api.db import get_db, utcnow
from quorum_api.intake.intake_agent import normalize_order_id
from quorum_api.intake_db import (
    InboundMessageRecord,
    IntakeTicketRecord,
    TicketLifecycleEventRecord,
)
from quorum_api.ledger_db import ResolutionProofReceiptRecord
from quorum_api.ops_ws import get_ops_ws_manager
from quorum_api.orchestrator import (
    build_quorum_graph,
    compute_initial_state,
    default_deadline,
    get_model_availability,
    run_graph_invoke,
)
from quorum_api.orchestrator_db import WorkflowRunRecord
from quorum_api.policy_db import ApprovalRequestRecord
from quorum_api.portal_db import CaseFeedbackRecord
from quorum_api.portal_ws import get_portal_ws_manager
from quorum_api.routes_workflows import _as_utc, _sync_record_from_graph
from quorum_api.sandbox_db import (
    SandboxCarrierEvent,
    SandboxCarrierShipment,
    SandboxCRMCustomer,
    SandboxOMSOrder,
    SandboxOMSOrderItem,
    SandboxOMSReplacement,
    SandboxPaymentRefundDraft,
)
from quorum_api.security.attachments import validate_and_store_attachment
from quorum_api.security.audit import record_security_event
from quorum_api.security.oidc import verify_oidc_jwt
from quorum_api.security.otp import verify_otp_challenge
from quorum_api.security.pii import mask_email, mask_phone, redact_pii_text
from quorum_api.security.rbac import ROLE_PERMISSIONS, Principal, get_current_principal
from quorum_api.security_db import (
    CaseAttachmentRecord,
    OTPChallengeRecord,
    TenantMembershipRecord,
    UserAccountRecord,
    UserSessionRecord,
)
from quorum_api.verification import to_customer_safe_receipt

router = APIRouter(prefix="/api/v1/portal", tags=["customer-portal"])

_CATEGORY_PROMPT_HINT = {
    "damaged_item": "",
    "order_tracking": "[Topic: order_tracking] ",
    "refund": "[Topic: refund] ",
    "account_access": "[Topic: account_access] ",
    "troubleshooting": "[Topic: troubleshooting] ",
}


def _require_customer_portal_identity(principal: Principal) -> str:
    if not principal.customer_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A verified customer profile link is required to access the Customer Portal.",
        )
    return principal.customer_id


def _load_portal_order(
    db: Session,
    *,
    tenant_id: str,
    customer_id: str,
    order_id: str,
) -> PortalOrderOut | None:
    order = (
        db.query(SandboxOMSOrder)
        .filter(
            SandboxOMSOrder.tenant_id == tenant_id,
            SandboxOMSOrder.customer_id == customer_id,
            SandboxOMSOrder.order_id == order_id,
        )
        .first()
    )
    if order is None:
        return None
    items = (
        db.query(SandboxOMSOrderItem)
        .filter(
            SandboxOMSOrderItem.tenant_id == tenant_id,
            SandboxOMSOrderItem.order_id == order.order_id,
        )
        .all()
    )
    ship = (
        db.query(SandboxCarrierShipment)
        .filter(
            SandboxCarrierShipment.tenant_id == tenant_id,
            SandboxCarrierShipment.order_id == order.order_id,
        )
        .first()
    )
    shipment_out: PortalShipmentSummary | None = None
    if ship is not None:
        events = (
            db.query(SandboxCarrierEvent)
            .filter(
                SandboxCarrierEvent.tenant_id == tenant_id,
                SandboxCarrierEvent.tracking_id == ship.tracking_id,
            )
            .order_by(SandboxCarrierEvent.occurred_at.desc())
            .limit(8)
            .all()
        )
        shipment_out = PortalShipmentSummary(
            tracking_id=ship.tracking_id,
            carrier_name=ship.carrier_name,
            shipment_status=ship.shipment_status,
            last_scan_location=ship.last_scan_location,
            delivered_at=ship.delivered_at,
            exception_code=ship.exception_code,
            recent_events=[
                PortalTrackingEventSummary(
                    status=e.status,
                    location=e.location,
                    description=redact_pii_text(e.description),
                    occurred_at=e.occurred_at,
                )
                for e in events
            ],
        )

    reps = (
        db.query(SandboxOMSReplacement)
        .filter(
            SandboxOMSReplacement.tenant_id == tenant_id,
            SandboxOMSReplacement.order_id == order.order_id,
            SandboxOMSReplacement.customer_id == customer_id,
        )
        .order_by(SandboxOMSReplacement.created_at.desc())
        .all()
    )
    drafts = (
        db.query(SandboxPaymentRefundDraft)
        .filter(
            SandboxPaymentRefundDraft.tenant_id == tenant_id,
            SandboxPaymentRefundDraft.order_id == order.order_id,
            SandboxPaymentRefundDraft.customer_id == customer_id,
        )
        .order_by(SandboxPaymentRefundDraft.created_at.desc())
        .all()
    )
    parts = [p.strip() for p in (order.shipping_address or "").split(",") if p.strip()]
    city_region = (
        ", ".join(parts[-2:]) if len(parts) >= 2 else (parts[-1] if parts else "Verified address on file")
    )
    return PortalOrderOut(
        order_id=order.order_id,
        order_status=order.order_status,
        total_minor=order.total_minor,
        currency=order.currency,
        shipping_city_region=redact_pii_text(city_region),
        delivered_at=order.delivered_at,
        items=[
            PortalOrderLineItem(
                sku=i.sku,
                product_name=i.product_name,
                quantity=i.quantity,
                unit_price_minor=i.unit_price_minor,
                currency=i.currency,
            )
            for i in items
        ],
        shipment=shipment_out,
        replacements=[
            PortalReplacementSummary(
                replacement_id=r.replacement_id,
                order_id=r.order_id,
                sku=r.sku,
                quantity=r.quantity,
                reason=r.reason,
                status=r.status,
                tracking_id=r.tracking_id,
                created_at=r.created_at,
            )
            for r in reps
        ],
        refund_drafts=[
            PortalRefundDraftSummary(
                refund_id=d.refund_id,
                order_id=d.order_id,
                amount_minor=d.amount_minor,
                currency=d.currency,
                status=d.status,
                funds_released=False,
                note="Refund draft staged; actual disbursement occurs only after authorized external payment settlement.",
            )
            for d in drafts
        ],
    )


def _workflow_belongs_to_customer(
    db: Session,
    *,
    wf: WorkflowRunRecord,
    customer_id: str,
) -> tuple[bool, IntakeTicketRecord | None]:
    snap = dict(wf.state_snapshot_json or {})
    ticket_id = snap.get("ticket_id")
    ticket: IntakeTicketRecord | None = None
    if ticket_id:
        ticket = (
            db.query(IntakeTicketRecord)
            .filter(
                IntakeTicketRecord.tenant_id == wf.tenant_id,
                IntakeTicketRecord.ticket_id == ticket_id,
            )
            .first()
        )
    snap_cid = snap.get("customer_id")
    tkt_cid = ticket.customer_id if ticket is not None else None
    owner_cid = snap_cid or tkt_cid
    if owner_cid == customer_id:
        return True, ticket
    if wf.order_id and owner_cid is None:
        own_order = (
            db.query(SandboxOMSOrder)
            .filter(
                SandboxOMSOrder.tenant_id == wf.tenant_id,
                SandboxOMSOrder.order_id == wf.order_id,
                SandboxOMSOrder.customer_id == customer_id,
            )
            .first()
        )
        if own_order is not None:
            return True, ticket
    return False, ticket


def _sanitize_approval_summary(
    db: Session,
    *,
    tenant_id: str,
    snap: dict[str, Any],
    status_val: str,
) -> PortalApprovalSummary:
    app_info = dict(snap.get("approvals") or {})
    app_id = app_info.get("approval_id")
    if not app_id and status_val != "AWAITING_APPROVAL":
        return PortalApprovalSummary()

    rec = (
        db.query(ApprovalRequestRecord)
        .filter(
            ApprovalRequestRecord.tenant_id == tenant_id,
            ApprovalRequestRecord.approval_id == str(app_id or ""),
        )
        .first()
        if app_id
        else None
    )
    if rec is None:
        if status_val == "AWAITING_APPROVAL":
            dual = bool(app_info.get("requires_dual_approval"))
            return PortalApprovalSummary(
                status="AWAITING_APPROVAL",
                requires_dual_approval=dual,
                approvals_completed=0,
                approvals_required=2 if dual else 1,
                summary="Your request requires specialist review before action execution.",
            )
        return PortalApprovalSummary()

    dual = bool(rec.requires_dual_approval)
    completed = int(bool(rec.approver_1_user_id)) + int(bool(rec.approver_2_user_id))
    required = 2 if dual else 1
    raw_st = rec.status
    mapped: PortalApprovalState = "NOT_REQUIRED"
    summary = "No additional approval required."
    if raw_st == "PENDING":
        mapped = "AWAITING_APPROVAL"
        summary = (
            f"Waiting for {'dual specialist approvals' if dual else 'specialist approval'} "
            f"({completed} of {required} completed)."
        )
    elif raw_st == "PARTIALLY_APPROVED":
        mapped = "PARTIALLY_APPROVED"
        summary = f"First approval recorded; awaiting second independent approval ({completed} of {required} completed)."
    elif raw_st in {"APPROVED", "EXECUTED"}:
        mapped = "APPROVED"
        summary = "Authorized specialist approval completed."
    elif raw_st == "REJECTED":
        mapped = "REJECTED"
        summary = "Specialist review declined automatic execution and routed this case for follow-up."
    elif raw_st in {"EXPIRED", "INVALIDATED"}:
        mapped = "EXPIRED"
        summary = "Review window expired or order state changed; re-verification requested."
    return PortalApprovalSummary(
        status=mapped,
        requires_dual_approval=dual,
        approvals_completed=completed,
        approvals_required=required,
        summary=summary,
    )


def _sanitize_event_title_and_detail(ev: dict[str, Any]) -> tuple[str, str, str]:
    etype = str(ev.get("event_type") or "UPDATE")
    status_val = str(ev.get("status") or "INFO")
    details = dict(ev.get("details") or {})
    if etype == "INTAKE_NORMALIZED":
        return (
            "intake",
            "Support request received",
            f"Ticket recorded (order {details.get('order_id') or 'pending'}).",
        )
    if etype == "CLARIFICATION_RECEIVED":
        return "clarification", "Clarification received", "Your additional details were attached to the case."
    if etype == "EVIDENCE_COLLECTED":
        if status_val == "DEGRADED":
            return (
                "verification",
                "Order records partially available",
                "Some upstream order systems were unavailable; verified fallback checks applied.",
            )
        return (
            "investigation",
            "Order & policy records checked",
            "Retrieved order, shipment, and policy eligibility details.",
        )
    if etype == "POLICY_EVALUATED":
        dec = details.get("decision") or status_val
        clauses = ", ".join(details.get("clauses") or []) or "standard terms"
        return "policy", "Eligibility evaluated", f"Decision: {dec} (reference clauses: {clauses})."
    if etype == "HUMAN_APPROVAL_RESUMED":
        return "approval", "Specialist decision recorded", f"Approval status: {status_val}."
    if etype == "HUMAN_APPROVAL_REJECTED":
        return "approval", "Specialist review declined", "Action was not approved; escalated to support team."
    if etype == "MCP_WRITE_EXECUTED":
        return "action", "Resolution action submitted", "Authorized fulfillment update submitted cleanly."
    if etype == "OUTCOME_VERIFIED":
        return "verification", "Outcome verified against source records", f"Verified status: {status_val}."
    if etype == "CUSTOMER_COMMUNICATION_SENT":
        return "update", "Customer update prepared", "Evidence-backed response added to your conversation."
    if etype in {"WORKFLOW_ESCALATED", "WORKFLOW_CANCELLED"}:
        return (
            "escalation",
            "Case routed to specialist team",
            redact_pii_text(str(details.get("reason") or "Escalated for manual assistance.")),
        )
    return "progress", etype.replace("_", " ").title(), redact_pii_text(f"Status updated to {status_val}.")


def _build_case_detail(
    db: Session,
    *,
    wf: WorkflowRunRecord,
    ticket: IntakeTicketRecord | None,
    customer_id: str,
    include_order: bool = True,
) -> PortalCaseDetail:
    snap = dict(wf.state_snapshot_json or {})
    pending = snap.get("pending_interrupt") if isinstance(snap.get("pending_interrupt"), dict) else None

    ticket_id = ticket.ticket_id if ticket is not None else snap.get("ticket_id")
    subject = (ticket.subject if ticket is not None else None) or f"Support Case {wf.case_id}"

    # Messages (strictly customer & support replies; PII-redacted text)
    msgs_out: list[PortalConversationMessage] = []
    if ticket_id:
        msgs = (
            db.query(InboundMessageRecord)
            .filter(
                InboundMessageRecord.tenant_id == wf.tenant_id,
                InboundMessageRecord.ticket_id == ticket_id,
            )
            .order_by(InboundMessageRecord.received_at.asc(), InboundMessageRecord.created_at.asc())
            .all()
        )
        for m in msgs:
            st: Literal["customer", "support", "system"] = (
                "customer"
                if m.sender_type == "customer"
                else ("support" if m.sender_type == "agent" else "system")
            )
            msgs_out.append(
                PortalConversationMessage(
                    message_id=m.message_id,
                    sender_type=st,
                    channel=m.channel,  # type: ignore[arg-type]
                    text=m.redacted_text,
                    timestamp=m.received_at,
                )
            )
    if not msgs_out and wf.customer_reply:
        msgs_out.append(
            PortalConversationMessage(
                message_id=f"MSG-{wf.workflow_id}",
                sender_type="support",
                channel="web_form",
                text=redact_pii_text(wf.customer_reply),
                timestamp=wf.updated_at,
            )
        )

    # Attachments
    attachments_out: list[PortalAttachmentOut] = []
    if ticket_id:
        att_rows = (
            db.query(CaseAttachmentRecord)
            .filter(
                CaseAttachmentRecord.tenant_id == wf.tenant_id,
                CaseAttachmentRecord.ticket_id == ticket_id,
            )
            .order_by(CaseAttachmentRecord.created_at.asc())
            .all()
        )
        attachments_out = [
            PortalAttachmentOut(
                attachment_id=a.attachment_id,
                filename=a.filename,
                content_type=a.content_type,
                byte_size=a.size_bytes,
                scan_status=a.scan_status,  # type: ignore[arg-type]
                created_at=a.created_at,
            )
            for a in att_rows
        ]

    # Timeline (strictly sanitized customer milestones)
    timeline_out: list[PortalTimelineStep] = []
    for idx, ev in enumerate(wf.operational_events_json or []):
        stage, title, detail = _sanitize_event_title_and_detail(ev)
        ts_raw = ev.get("timestamp")
        try:
            from datetime import datetime

            ts_dt = datetime.fromisoformat(str(ts_raw)) if ts_raw else wf.updated_at
        except ValueError:
            ts_dt = wf.updated_at
        timeline_out.append(
            PortalTimelineStep(
                step_id=str(ev.get("event_id") or f"step-{idx + 1}"),
                timestamp=ts_dt,
                stage=stage,
                status=str(ev.get("status") or "INFO"),
                title=title,
                detail=detail,
            )
        )
    if ticket_id:
        reopen_events = (
            db.query(TicketLifecycleEventRecord)
            .filter(
                TicketLifecycleEventRecord.tenant_id == wf.tenant_id,
                TicketLifecycleEventRecord.ticket_id == ticket_id,
                TicketLifecycleEventRecord.to_status == "REOPENED",
            )
            .order_by(TicketLifecycleEventRecord.occurred_at.asc())
            .all()
        )
        for rev in reopen_events:
            timeline_out.append(
                PortalTimelineStep(
                    step_id=rev.event_id,
                    timestamp=rev.occurred_at,
                    stage="reopen",
                    status="REOPENED",
                    title="Case reopened by customer",
                    detail=redact_pii_text(rev.reason),
                )
            )
    timeline_out.sort(
        key=lambda item: (
            item.timestamp.replace(tzinfo=timezone.utc) if item.timestamp.tzinfo is None else item.timestamp
        )
    )

    reopened_count = (
        db.query(TicketLifecycleEventRecord)
        .filter(
            TicketLifecycleEventRecord.tenant_id == wf.tenant_id,
            TicketLifecycleEventRecord.ticket_id == ticket_id,
            TicketLifecycleEventRecord.to_status == "REOPENED",
        )
        .count()
        if ticket_id
        else 0
    )

    # Customer-safe Proof Receipt (ONLY CustomerProofReceiptOut)
    receipt_id = snap.get("receipt_id")
    receipt_rec = (
        db.query(ResolutionProofReceiptRecord)
        .filter(
            ResolutionProofReceiptRecord.tenant_id == wf.tenant_id,
            ResolutionProofReceiptRecord.receipt_id == receipt_id,
        )
        .first()
        if receipt_id
        else None
    )
    if receipt_rec is None:
        receipt_rec = (
            db.query(ResolutionProofReceiptRecord)
            .filter(
                ResolutionProofReceiptRecord.tenant_id == wf.tenant_id,
                ResolutionProofReceiptRecord.workflow_id == wf.workflow_id,
            )
            .order_by(ResolutionProofReceiptRecord.created_at.desc())
            .first()
        )
    proof_out: CustomerProofReceiptOut | None = (
        to_customer_safe_receipt(receipt_rec) if receipt_rec is not None else None
    )

    verified_actions: list[PortalVerifiedActionSummary] = []
    if receipt_rec is not None:
        ver_res = dict(snap.get("verification_results") or {})
        src_ids = dict(receipt_rec.source_identifiers_json or {})
        ref_id = (
            src_ids.get("replacement_id")
            or src_ids.get("refund_id")
            or src_ids.get("tracking_id")
            or src_ids.get("order_id")
        )
        ext_note: str | None = None
        if receipt_rec.proposed_action == "stage_refund_draft":
            ext_note = "Refund draft staged cleanly; actual funds release requires authorized external payment settlement."
        elif receipt_rec.proposed_action == "open_logistics_exception_handoff":
            ext_note = "Carrier investigation opened; awaiting courier investigation update."
        verified_actions.append(
            PortalVerifiedActionSummary(
                action_type=receipt_rec.proposed_action,
                status=receipt_rec.verification_outcome,
                outcome_label=receipt_rec.proposed_action.replace("_", " ").title(),
                reference_id=str(ref_id) if ref_id else None,
                verified_at=receipt_rec.verified_at,
                state_diff=dict(receipt_rec.state_diff_json or ver_res.get("state_diff") or {}),
                pending_external_note=ext_note,
            )
        )

    approval_summary = _sanitize_approval_summary(db, tenant_id=wf.tenant_id, snap=snap, status_val=wf.status)
    clar_needed = (
        bool(pending and pending.get("type") == "customer_clarification") or wf.status == "AWAITING_CUSTOMER"
    )
    clar_q = (
        str(pending.get("question"))
        if pending and pending.get("question")
        else (ticket.clarification_question if ticket and ticket.clarification_needed else None)
    )

    escalation_summary: PortalEscalationSummary | None = None
    if wf.status == "ESCALATED":
        esc_reason = redact_pii_text(
            str(snap.get("escalation_reason") or "Assigned to a human support specialist for review.")
        )
        escalation_summary = PortalEscalationSummary(
            escalated=True,
            reason=esc_reason,
            guidance="A support specialist will review your evidence and follow up on this case thread.",
            escalated_at=ticket.escalated_at if ticket else wf.updated_at,
        )

    fb_rec = (
        db.query(CaseFeedbackRecord)
        .filter(
            CaseFeedbackRecord.tenant_id == wf.tenant_id,
            CaseFeedbackRecord.workflow_id == wf.workflow_id,
            CaseFeedbackRecord.customer_id == customer_id,
        )
        .order_by(CaseFeedbackRecord.created_at.desc())
        .first()
    )
    fb_out = (
        PortalCaseFeedbackOut(
            feedback_id=fb_rec.feedback_id,
            rating=fb_rec.rating,
            resolved_confirmed=fb_rec.resolved_confirmed,
            comment=fb_rec.comment,
            submitted_at=fb_rec.created_at,
        )
        if fb_rec is not None
        else None
    )

    order_out = (
        _load_portal_order(db, tenant_id=wf.tenant_id, customer_id=customer_id, order_id=wf.order_id)
        if include_order and wf.order_id
        else None
    )

    return PortalCaseDetail(
        workflow_id=wf.workflow_id,
        case_id=wf.case_id,
        ticket_id=ticket_id,
        status=wf.status,  # type: ignore[arg-type]
        outcome_type=wf.outcome_type,  # type: ignore[arg-type]
        intent=wf.intent,
        subject=subject,
        order_id=wf.order_id,
        clarification_needed=clar_needed,
        clarification_question=clar_q,
        approval_pending=wf.status == "AWAITING_APPROVAL"
        or approval_summary.status in {"AWAITING_APPROVAL", "PARTIALLY_APPROVED"},
        has_proof_receipt=proof_out is not None,
        escalated=wf.status == "ESCALATED",
        reopened_count=reopened_count,
        updated_at=wf.updated_at,
        created_at=wf.created_at,
        messages=msgs_out,
        timeline=timeline_out,
        attachments=attachments_out,
        approval_summary=approval_summary,
        verified_actions=verified_actions,
        proof_receipt=proof_out,
        escalation_summary=escalation_summary,
        feedback=fb_out,
        can_submit_clarification=wf.status == "AWAITING_CUSTOMER",
        can_reopen=wf.status in {"COMPLETED", "VERIFIED_PARTIAL_COMPLETION", "ESCALATED"},
        customer_reply=redact_pii_text(wf.customer_reply) if wf.customer_reply else None,
        order=order_out,
    )


def _find_owned_workflow(
    db: Session,
    *,
    case_ref: str,
    principal: Principal,
) -> tuple[WorkflowRunRecord, IntakeTicketRecord | None, str]:
    cid = _require_customer_portal_identity(principal)
    wf = (
        db.query(WorkflowRunRecord)
        .filter(
            WorkflowRunRecord.tenant_id == principal.tenant_id,
            WorkflowRunRecord.workflow_id == case_ref,
        )
        .first()
    )
    if wf is None:
        wf = (
            db.query(WorkflowRunRecord)
            .filter(
                WorkflowRunRecord.tenant_id == principal.tenant_id,
                WorkflowRunRecord.case_id == case_ref,
            )
            .order_by(WorkflowRunRecord.created_at.desc())
            .first()
        )
    if wf is None:
        raise HTTPException(status_code=404, detail="Support case not found.")
    owned, ticket = _workflow_belongs_to_customer(db, wf=wf, customer_id=cid)
    if not owned:
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="ACCESS_DENIED",
            resource_type="portal_case",
            resource_id=wf.workflow_id,
            outcome="DENIED",
            metadata={"reason": "Customer attempted cross-customer case access"},
        )
        db.commit()
        raise HTTPException(status_code=403, detail="Access denied for another customer's support case.")
    return wf, ticket, cid


def _publish_ws_from_record(
    wf: WorkflowRunRecord, *, customer_id: str, ticket_id: str | None, detail: str
) -> None:
    get_portal_ws_manager().publish_case_update_sync(
        tenant_id=wf.tenant_id,
        customer_id=customer_id,
        workflow_id=wf.workflow_id,
        case_id=wf.case_id,
        ticket_id=ticket_id,
        status=wf.status,
        outcome_type=wf.outcome_type,
        detail=detail,
    )
    get_ops_ws_manager().publish_ops_event_sync(
        tenant_id=wf.tenant_id,
        event_name="PORTAL_CASE_UPDATED",
        workflow_id=wf.workflow_id,
        case_id=wf.case_id,
        ticket_id=ticket_id,
        status=wf.status,
        detail=detail,
    )


@router.get("/account", response_model=PortalAccountOut)
def get_portal_account(
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> PortalAccountOut:
    cid = _require_customer_portal_identity(principal)
    cust = (
        db.query(SandboxCRMCustomer)
        .filter(
            SandboxCRMCustomer.tenant_id == principal.tenant_id,
            SandboxCRMCustomer.customer_id == cid,
        )
        .first()
    )
    if cust is None:
        raise HTTPException(status_code=404, detail="Customer profile not found in CRM.")
    verified = cust.verified_contacts or {}
    last_otp = (
        db.query(OTPChallengeRecord)
        .filter(
            OTPChallengeRecord.tenant_id == principal.tenant_id,
            OTPChallengeRecord.customer_id == cid,
            OTPChallengeRecord.consumed.is_(True),
            OTPChallengeRecord.escalated.is_(False),
        )
        .order_by(OTPChallengeRecord.created_at.desc())
        .first()
    )
    return PortalAccountOut(
        user_id=principal.user_id,
        customer_id=cust.customer_id,
        tenant_id=cust.tenant_id,
        full_name=cust.full_name,
        email_masked=mask_email(cust.email),
        phone_masked=mask_phone(cust.phone),
        email_verified=bool(verified.get("email_verified")),
        phone_verified=bool(verified.get("phone_verified")),
        account_status=cust.account_status,
        tier=cust.tier,
        otp_verified=last_otp is not None,
        otp_verified_at=last_otp.created_at if last_otp is not None else None,
    )


@router.get("/orders", response_model=list[PortalOrderOut])
def list_portal_orders(
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> list[PortalOrderOut]:
    cid = _require_customer_portal_identity(principal)
    orders = (
        db.query(SandboxOMSOrder)
        .filter(
            SandboxOMSOrder.tenant_id == principal.tenant_id,
            SandboxOMSOrder.customer_id == cid,
        )
        .order_by(SandboxOMSOrder.created_at.desc())
        .all()
    )
    results: list[PortalOrderOut] = []
    for o in orders:
        loaded = _load_portal_order(db, tenant_id=principal.tenant_id, customer_id=cid, order_id=o.order_id)
        if loaded is not None:
            results.append(loaded)
    return results


@router.get("/cases", response_model=list[PortalCaseSummary])
def list_portal_cases(
    status_filter: str | None = Query(default=None, alias="status"),
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> list[PortalCaseSummary]:
    cid = _require_customer_portal_identity(principal)
    q = db.query(WorkflowRunRecord).filter(WorkflowRunRecord.tenant_id == principal.tenant_id)
    if status_filter:
        q = q.filter(WorkflowRunRecord.status == status_filter.upper().strip())
    rows = q.order_by(WorkflowRunRecord.updated_at.desc()).limit(100).all()
    summaries: list[PortalCaseSummary] = []
    for wf in rows:
        owned, ticket = _workflow_belongs_to_customer(db, wf=wf, customer_id=cid)
        if not owned:
            continue
        detail = _build_case_detail(db, wf=wf, ticket=ticket, customer_id=cid, include_order=False)
        summaries.append(PortalCaseSummary.model_validate(detail.model_dump()))
    return summaries


@router.get("/cases/{case_ref}", response_model=PortalCaseDetail)
def get_portal_case(
    case_ref: str,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> PortalCaseDetail:
    wf, ticket, cid = _find_owned_workflow(db, case_ref=case_ref, principal=principal)
    return _build_case_detail(db, wf=wf, ticket=ticket, customer_id=cid, include_order=True)


@router.post("/cases", response_model=PortalCaseDetail, status_code=status.HTTP_201_CREATED)
def create_portal_case(
    body: PortalCaseCreateRequest,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> PortalCaseDetail:
    cid = _require_customer_portal_identity(principal)
    cust = (
        db.query(SandboxCRMCustomer)
        .filter(
            SandboxCRMCustomer.tenant_id == principal.tenant_id,
            SandboxCRMCustomer.customer_id == cid,
        )
        .first()
    )
    if cust is None:
        raise HTTPException(status_code=404, detail="Customer CRM profile missing.")

    norm_order = normalize_order_id(body.order_id) if body.order_id else None
    if norm_order:
        own_order = (
            db.query(SandboxOMSOrder)
            .filter(
                SandboxOMSOrder.tenant_id == principal.tenant_id,
                SandboxOMSOrder.order_id == norm_order,
            )
            .first()
        )
        if own_order is None or own_order.customer_id != cid:
            record_security_event(
                db,
                tenant_id=principal.tenant_id,
                actor_user_id=principal.user_id,
                actor_role=principal.role,
                event_type="ACCESS_DENIED",
                resource_type="portal_order",
                resource_id=norm_order,
                outcome="DENIED",
                metadata={"reason": "Customer submitted order_id not owned by caller"},
            )
            db.commit()
            raise HTTPException(
                status_code=403,
                detail="Order does not belong to your account.",
            )

    avail = get_model_availability()
    workflow_id = f"WF-{uuid.uuid4().hex[:12].upper()}"
    case_id = f"CASE-{uuid.uuid4().hex[:10].upper()}"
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

    hint = _CATEGORY_PROMPT_HINT.get(body.category, "")
    initial_state = compute_initial_state(
        workflow_id=workflow_id,
        case_id=case_id,
        tenant_id=principal.tenant_id,
        thread_id=thread_id,
        channel=body.channel,
        sender_ref=cust.email,
        subject=body.subject,
        message=f"{hint}{body.message}",
        ticket_id=None,
        order_id=norm_order,
        new_shipping_address=None,
        identity_verified_override=bool((cust.verified_contacts or {}).get("email_verified")),
        proposed_plan_override=None,
        force_verification_mismatch=False,
        adapter_supports_reversal=True,
        require_damage_evidence=body.require_damage_evidence,
        deadline_at=deadline_at,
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
    db.commit()
    db.refresh(rec)

    _, ticket = _workflow_belongs_to_customer(db, wf=rec, customer_id=cid)
    _publish_ws_from_record(
        rec,
        customer_id=cid,
        ticket_id=ticket.ticket_id if ticket else None,
        detail="Support case submitted.",
    )
    return _build_case_detail(db, wf=rec, ticket=ticket, customer_id=cid, include_order=True)


@router.post("/cases/{case_ref}/clarify", response_model=PortalCaseDetail)
def submit_portal_clarification(
    case_ref: str,
    body: PortalClarificationRequest,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> PortalCaseDetail:
    wf, ticket, cid = _find_owned_workflow(db, case_ref=case_ref, principal=principal)
    if wf.cancelled or wf.status == "CANCELLED":
        raise HTTPException(status_code=409, detail="Cancelled case cannot receive clarifications.")
    if wf.status != "AWAITING_CUSTOMER":
        raise HTTPException(
            status_code=409,
            detail=f"Case is currently {wf.status} and is not waiting for clarification.",
        )
    if utcnow() > _as_utc(wf.deadline_at):
        wf.status = "ESCALATED"
        wf.version += 1
        db.commit()
        raise HTTPException(
            status_code=409, detail="Workflow deadline exceeded before clarification response."
        )

    otp_verified_flag = False
    if body.otp_challenge_id and body.otp_code:
        ver_res = verify_otp_challenge(
            db,
            tenant_id=principal.tenant_id,
            challenge_id=body.otp_challenge_id,
            otp_code=body.otp_code,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            expected_customer_id=cid,
        )
        otp_verified_flag = bool(ver_res.verified)
        if not otp_verified_flag:
            raise HTTPException(status_code=400, detail=ver_res.reason)

    norm_order = normalize_order_id(body.order_id) if body.order_id else None
    if norm_order:
        own_order = (
            db.query(SandboxOMSOrder)
            .filter(
                SandboxOMSOrder.tenant_id == principal.tenant_id,
                SandboxOMSOrder.order_id == norm_order,
                SandboxOMSOrder.customer_id == cid,
            )
            .first()
        )
        if own_order is None:
            raise HTTPException(status_code=403, detail="Specified order does not belong to your account.")

    has_clean_attachment = False
    if ticket is not None:
        has_clean_attachment = (
            db.query(CaseAttachmentRecord)
            .filter(
                CaseAttachmentRecord.tenant_id == principal.tenant_id,
                CaseAttachmentRecord.ticket_id == ticket.ticket_id,
                CaseAttachmentRecord.scan_status == "CLEAN",
            )
            .count()
            > 0
        )

    damage_ev = (
        body.damage_evidence_provided
        if body.damage_evidence_provided is not None
        else (has_clean_attachment or (wf.intent == "damaged_item" and len(body.message.strip()) >= 8))
    )
    resume_payload = {
        "order_id": norm_order,
        "otp_verified": otp_verified_flag or None,
        "damage_evidence_provided": damage_ev,
        "troubleshooting_resolved": body.troubleshooting_resolved,
        "hardware_fault_confirmed": body.hardware_fault_confirmed,
        "customer_note": body.message,
    }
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

    _publish_ws_from_record(
        wf,
        customer_id=cid,
        ticket_id=ticket.ticket_id if ticket else None,
        detail="Clarification processed.",
    )
    return _build_case_detail(db, wf=wf, ticket=ticket, customer_id=cid, include_order=True)


@router.post("/cases/{case_ref}/attachments", response_model=PortalAttachmentOut, status_code=201)
async def upload_portal_attachment(
    case_ref: str,
    file: UploadFile = File(...),
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> PortalAttachmentOut:
    wf, ticket, cid = _find_owned_workflow(db, case_ref=case_ref, principal=principal)
    if ticket is None:
        raise HTTPException(status_code=409, detail="Case ticket record is not initialized for attachments.")
    raw_bytes = await file.read(settings.quorum_max_attachment_bytes + 1)
    uploaded = validate_and_store_attachment(
        db,
        tenant_id=principal.tenant_id,
        ticket_id=ticket.ticket_id,
        uploaded_by_user_id=principal.user_id,
        actor_role=principal.role,
        filename=file.filename or "evidence.bin",
        content_type=file.content_type or "application/octet-stream",
        data=raw_bytes,
    )
    if uploaded.scan_status == "QUARANTINED":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=uploaded.quarantine_reason or "Attachment failed security scan and was quarantined.",
        )
    _publish_ws_from_record(
        wf,
        customer_id=cid,
        ticket_id=ticket.ticket_id,
        detail="Verified attachment uploaded.",
    )
    return PortalAttachmentOut(
        attachment_id=uploaded.attachment_id,
        filename=uploaded.filename,
        content_type=uploaded.content_type,
        byte_size=uploaded.size_bytes,
        scan_status=uploaded.scan_status,
        created_at=uploaded.created_at,
    )


@router.post("/cases/{case_ref}/feedback", response_model=PortalCaseFeedbackOut, status_code=201)
def submit_portal_feedback(
    case_ref: str,
    body: PortalFeedbackRequest,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> PortalCaseFeedbackOut:
    wf, ticket, cid = _find_owned_workflow(db, case_ref=case_ref, principal=principal)
    if wf.status not in {"COMPLETED", "VERIFIED_PARTIAL_COMPLETION", "PENDING_EXTERNAL_ACTION", "ESCALATED"}:
        raise HTTPException(
            status_code=409,
            detail="Feedback can be submitted once a case reaches verification, pending settlement, or escalation.",
        )
    fb = CaseFeedbackRecord(
        feedback_id=f"FBK-{uuid.uuid4().hex[:10].upper()}",
        tenant_id=principal.tenant_id,
        case_id=wf.case_id,
        workflow_id=wf.workflow_id,
        ticket_id=ticket.ticket_id if ticket else None,
        customer_id=cid,
        rating=body.rating,
        resolved_confirmed=body.resolved_confirmed,
        comment=redact_pii_text(body.comment.strip()),
        created_at=utcnow(),
    )
    db.add(fb)
    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="PORTAL_FEEDBACK_SUBMITTED",
        resource_type="case_feedback",
        resource_id=fb.feedback_id,
        outcome="ALLOWED",
        metadata={"workflow_id": wf.workflow_id, "rating": body.rating},
    )
    db.commit()
    db.refresh(fb)
    _publish_ws_from_record(
        wf,
        customer_id=cid,
        ticket_id=ticket.ticket_id if ticket else None,
        detail="Customer feedback recorded.",
    )
    return PortalCaseFeedbackOut(
        feedback_id=fb.feedback_id,
        rating=fb.rating,
        resolved_confirmed=fb.resolved_confirmed,
        comment=fb.comment,
        submitted_at=fb.created_at,
    )


@router.post("/cases/{case_ref}/reopen", response_model=PortalCaseDetail)
def reopen_portal_case(
    case_ref: str,
    body: PortalReopenRequest,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> PortalCaseDetail:
    wf, ticket, cid = _find_owned_workflow(db, case_ref=case_ref, principal=principal)
    if wf.status not in {"COMPLETED", "VERIFIED_PARTIAL_COMPLETION", "ESCALATED"}:
        raise HTTPException(
            status_code=409,
            detail=f"Case status {wf.status} cannot be reopened.",
        )

    now = utcnow()
    if ticket is not None:
        from_status = ticket.status
        ticket.status = "REOPENED"
        ticket.reopened_at = now
        ticket.clarification_needed = True
        ticket.clarification_question = "Please share any new details or evidence for your reopened request."
        ticket.version += 1
        ticket.updated_at = now
        db.add(
            TicketLifecycleEventRecord(
                event_id=f"EVT-{uuid.uuid4().hex[:10].upper()}",
                tenant_id=principal.tenant_id,
                ticket_id=ticket.ticket_id,
                from_status=from_status,
                to_status="REOPENED",
                actor_user_id=principal.user_id,
                actor_role=principal.role,
                reason=redact_pii_text(body.reason.strip()),
                occurred_at=now,
            )
        )

    # Start a fresh follow-up workflow thread linked to the same case_id & ticket_id for full investigation continuity
    cust = (
        db.query(SandboxCRMCustomer)
        .filter(
            SandboxCRMCustomer.tenant_id == principal.tenant_id,
            SandboxCRMCustomer.customer_id == cid,
        )
        .first()
    )
    sender_email = cust.email if cust is not None else principal.email
    new_wf_id = f"WF-{uuid.uuid4().hex[:12].upper()}"
    new_thread_id = f"thr-{new_wf_id}"
    deadline_at = default_deadline()
    avail = get_model_availability()
    new_rec = WorkflowRunRecord(
        workflow_id=new_wf_id,
        case_id=wf.case_id,
        tenant_id=principal.tenant_id,
        thread_id=new_thread_id,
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
    db.add(new_rec)
    db.flush()

    initial_state = compute_initial_state(
        workflow_id=new_wf_id,
        case_id=wf.case_id,
        tenant_id=principal.tenant_id,
        thread_id=new_thread_id,
        channel="web_form",
        sender_ref=sender_email,
        subject=ticket.subject if ticket is not None else f"Reopened {wf.case_id}",
        message=f"[Reopened Case {wf.case_id}] {body.reason.strip()}",
        ticket_id=ticket.ticket_id if ticket is not None else None,
        order_id=wf.order_id,
        new_shipping_address=None,
        identity_verified_override=True,
        proposed_plan_override=None,
        force_verification_mismatch=False,
        adapter_supports_reversal=True,
        deadline_at=deadline_at,
    )
    graph = build_quorum_graph()
    values, pending = run_graph_invoke(
        graph,
        db=db,
        principal=principal,
        thread_id=new_thread_id,
        payload=initial_state,
    )
    _sync_record_from_graph(new_rec, values, pending)
    db.commit()
    db.refresh(new_rec)

    _publish_ws_from_record(
        new_rec,
        customer_id=cid,
        ticket_id=ticket.ticket_id if ticket else None,
        detail="Reopened case submitted for fresh investigation.",
    )
    return _build_case_detail(db, wf=new_rec, ticket=ticket, customer_id=cid, include_order=True)


def _authenticate_websocket_token(raw_token: str) -> Principal | None:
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
        if not user or not user.is_active or not user.linked_customer_id:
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
        membership = (
            db.query(TenantMembershipRecord)
            .filter(
                TenantMembershipRecord.tenant_id == tenant_id,
                TenantMembershipRecord.user_id == user.user_id,
            )
            .first()
        )
        if not membership:
            return None
        role = cast(QuorumRole, membership.role)
        perms = ROLE_PERMISSIONS.get(role, frozenset())
        return Principal(
            user_id=user.user_id,
            subject=user.subject,
            email=user.email,
            tenant_id=tenant_id,
            role=role,
            customer_id=user.linked_customer_id,
            permissions=perms,
            auth_method="bearer",
        )


@router.websocket("/ws")
async def portal_websocket(
    websocket: WebSocket,
    token: str | None = Query(default=None),
) -> None:
    cookie_tok = websocket.cookies.get(settings.quorum_session_cookie_name, "").strip()
    raw_token = (token or "").strip() or cookie_tok
    principal = _authenticate_websocket_token(raw_token)
    if principal is None or not principal.customer_id:
        await websocket.close(code=4008)
        return

    mgr = get_portal_ws_manager()
    await mgr.connect(websocket, tenant_id=principal.tenant_id, customer_id=principal.customer_id)
    try:
        await websocket.send_json(
            {
                "type": "connected",
                "tenant_id": principal.tenant_id,
                "customer_id": principal.customer_id,
                "timestamp": utcnow().isoformat(),
            }
        )
        while True:
            msg = await websocket.receive_json()
            if isinstance(msg, dict) and msg.get("type") == "ping":
                await websocket.send_json({"type": "pong", "timestamp": utcnow().isoformat()})
    except WebSocketDisconnect:
        mgr.disconnect(websocket, tenant_id=principal.tenant_id, customer_id=principal.customer_id)
    except Exception:
        mgr.disconnect(websocket, tenant_id=principal.tenant_id, customer_id=principal.customer_id)
