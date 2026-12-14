from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status
from quorum_contracts import (
    ApprovalCreateRequest,
    ApprovalExecuteOut,
    ApprovalExecuteRequest,
    ApprovalRequestOut,
    PolicyEvaluateRequest,
    PolicyEvidenceRef,
)
from sqlalchemy import update
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import utcnow
from quorum_api.policy.evaluator import (
    FORBIDDEN_DISBURSEMENT_ACTIONS,
    build_source_state_snapshot,
    canonical_json_hash,
    evaluate_policy_deterministic,
)
from quorum_api.policy_db import (
    ApprovalCredentialRecord,
    ApprovalRequestRecord,
    PolicyDecisionRecord,
)
from quorum_api.sandbox_db import (
    SandboxBillingInvoice,
    SandboxCarrierShipment,
    SandboxCRMCustomer,
    SandboxOMSOrder,
    SandboxOMSOrderItem,
    SandboxOMSReplacement,
    SandboxPaymentRefundDraft,
    SandboxTicket,
)
from quorum_api.security.audit import record_security_event
from quorum_api.security.rbac import Principal


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _hash_credential_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _sign_credential_binding(
    *,
    credential_id: str,
    tenant_id: str,
    approval_id: str,
    case_id: str,
    proposed_action: str,
    parameters_hash: str,
    amount_minor: int,
    currency: str,
    policy_version: str,
    expires_at: datetime,
) -> str:
    payload = "|".join(
        [
            credential_id,
            tenant_id,
            approval_id,
            case_id,
            proposed_action,
            parameters_hash,
            str(amount_minor),
            currency.upper(),
            policy_version,
            _as_utc(expires_at).isoformat(),
        ]
    )
    return hmac.new(
        settings.quorum_approval_hmac_secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _to_approval_out(
    req: ApprovalRequestRecord,
    *,
    issued_token: str | None = None,
    credential_id: str | None = None,
    credential_expires_at: datetime | None = None,
) -> ApprovalRequestOut:
    return ApprovalRequestOut(
        approval_id=req.approval_id,
        tenant_id=req.tenant_id,
        case_id=req.case_id,
        ticket_id=req.ticket_id,
        decision_id=req.decision_id,
        order_id=req.order_id,
        proposed_action=req.proposed_action,
        parameters=dict(req.parameters_json or {}),
        parameters_hash=req.parameters_hash,
        amount_minor=req.amount_minor,
        currency=req.currency,
        evidence_refs=[PolicyEvidenceRef(**e) for e in (req.evidence_refs_json or [])],
        policy_version=req.policy_version,
        clause_ids=list(req.clause_ids_json or []),
        before_preview=dict(req.before_preview_json or {}),
        after_preview=dict(req.after_preview_json or {}),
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
        issued_credential_token=issued_token,
        credential_id=credential_id,
        credential_expires_at=credential_expires_at,
    )


def create_approval_request(
    db: Session,
    *,
    principal: Principal,
    body: ApprovalCreateRequest,
) -> ApprovalRequestOut:
    dec = (
        db.query(PolicyDecisionRecord)
        .filter(
            PolicyDecisionRecord.tenant_id == principal.tenant_id,
            PolicyDecisionRecord.decision_id == body.decision_id,
        )
        .first()
    )
    if dec is None:
        raise HTTPException(status_code=404, detail="Policy decision not found in tenant")

    now = utcnow()
    if _as_utc(dec.expires_at) <= now:
        raise HTTPException(status_code=409, detail="Policy decision has expired; re-evaluate required")
    if dec.decision != "APPROVAL_REQUIRED":
        raise HTTPException(
            status_code=422,
            detail=f"Policy decision {dec.decision} cannot generate an approval request",
        )
    if dec.proposed_action in FORBIDDEN_DISBURSEMENT_ACTIONS:
        raise HTTPException(status_code=403, detail="Disallowed disbursement action")

    params = body.action_parameters or dict(dec.parameters_json or {})
    if body.order_id and "order_id" not in params:
        params["order_id"] = body.order_id
    params_hash = canonical_json_hash(params)

    order_id = body.order_id or dec.source_state_snapshot_json.get("order_id")
    baseline_ok, baseline_err, baseline_facts = _hydrate_live_facts(
        db,
        tenant_id=principal.tenant_id,
        order_id=order_id,
        base_facts=dict(dec.source_state_snapshot_json or {}),
    )
    if not baseline_ok:
        raise HTTPException(status_code=409, detail=baseline_err)
    baseline_hash = canonical_json_hash(build_source_state_snapshot(baseline_facts))

    exp_at = now + timedelta(seconds=settings.quorum_approval_ttl_seconds)
    req = ApprovalRequestRecord(
        approval_id=f"APR-{uuid.uuid4().hex[:10].upper()}",
        tenant_id=principal.tenant_id,
        case_id=dec.case_id,
        ticket_id=dec.ticket_id,
        decision_id=dec.decision_id,
        order_id=order_id,
        proposed_action=dec.proposed_action,
        parameters_json=params,
        parameters_hash=params_hash,
        amount_minor=body.amount_minor,
        currency=body.currency.upper(),
        evidence_refs_json=list(dec.evidence_refs_json or []),
        policy_version=dec.policy_version,
        clause_ids_json=list(dec.clause_ids_json or []),
        before_preview_json=body.before_preview,
        after_preview_json=body.after_preview,
        source_state_hash=baseline_hash,
        required_roles_json=list(dec.required_roles_json or []),
        requires_dual_approval=dec.requires_dual_approval,
        requested_by_user_id=principal.user_id,
        status="PENDING",
        expires_at=exp_at,
        version=1,
        created_at=now,
        updated_at=now,
    )
    db.add(req)
    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="APPROVAL_REQUEST_CREATED",
        resource_type="approval_request",
        resource_id=req.approval_id,
        outcome="ALLOWED",
        metadata={"action": req.proposed_action, "amount_minor": req.amount_minor},
    )
    db.commit()
    db.refresh(req)
    return _to_approval_out(req)


def _load_scoped_approval(db: Session, *, tenant_id: str, approval_id: str) -> ApprovalRequestRecord:
    req = db.query(ApprovalRequestRecord).filter(ApprovalRequestRecord.approval_id == approval_id).first()
    if req is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if req.tenant_id != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-tenant approval access denied",
        )
    return req


def approve_request(
    db: Session,
    *,
    approval_id: str,
    principal: Principal,
    note: str,
) -> ApprovalRequestOut:
    req = _load_scoped_approval(db, tenant_id=principal.tenant_id, approval_id=approval_id)
    now = utcnow()

    if _as_utc(req.expires_at) <= now and req.status in {"PENDING", "PARTIALLY_APPROVED", "INFO_REQUESTED"}:
        req.status = "EXPIRED"
        req.updated_at = now
        db.commit()
        raise HTTPException(status_code=409, detail="Approval request has expired")

    if req.status not in {"PENDING", "PARTIALLY_APPROVED", "INFO_REQUESTED"}:
        raise HTTPException(
            status_code=409, detail=f"Approval request cannot be approved in status {req.status}"
        )

    # Enforce backend authorized approver role
    allowed_roles = set(req.required_roles_json or [])
    if allowed_roles and principal.role not in allowed_roles:
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="ACCESS_DENIED",
            resource_type="approval_request",
            resource_id=approval_id,
            outcome="DENIED",
            metadata={"required_roles": sorted(allowed_roles)},
        )
        db.commit()
        raise HTTPException(
            status_code=403,
            detail=f"Role '{principal.role}' is not authorized to approve this action",
        )

    if req.proposed_action == "stage_refund_draft" and "payments:approve_draft" not in principal.permissions:
        if not (
            req.requires_dual_approval
            and req.status == "PARTIALLY_APPROVED"
            and principal.role in allowed_roles
        ):
            raise HTTPException(
                status_code=403,
                detail="Refund draft approval requires 'payments:approve_draft' or designated second approver",
            )

    # Separation of duties: prevent self-approval by the submitter
    if principal.user_id == req.requested_by_user_id:
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="SELF_APPROVAL_DENIED",
            resource_type="approval_request",
            resource_id=approval_id,
            outcome="DENIED",
            metadata={"reason": "Separation of duties prohibits approving own request"},
        )
        db.commit()
        raise HTTPException(
            status_code=403,
            detail="Separation of duties violation: requester cannot self-approve",
        )

    issued_token: str | None = None
    cred_id: str | None = None
    cred_exp: datetime | None = None

    if req.status in {"PENDING", "INFO_REQUESTED"}:
        req.approver_1_user_id = principal.user_id
        req.approver_1_role = principal.role
        req.approved_1_at = now
        req.decision_note = note
        if req.requires_dual_approval:
            req.status = "PARTIALLY_APPROVED"
        else:
            req.status = "APPROVED"
    elif req.status == "PARTIALLY_APPROVED":
        if principal.user_id == req.approver_1_user_id:
            record_security_event(
                db,
                tenant_id=principal.tenant_id,
                actor_user_id=principal.user_id,
                actor_role=principal.role,
                event_type="DUAL_APPROVAL_SAME_USER_DENIED",
                resource_type="approval_request",
                resource_id=approval_id,
                outcome="DENIED",
                metadata={"reason": "Two-person approval requires a distinct second human approver"},
            )
            db.commit()
            raise HTTPException(
                status_code=409,
                detail="Two-person approval requires a second distinct authorized approver",
            )
        req.approver_2_user_id = principal.user_id
        req.approver_2_role = principal.role
        req.approved_2_at = now
        req.decision_note = note
        req.status = "APPROVED"

    req.version += 1
    req.updated_at = now

    if req.status == "APPROVED":
        cred_id = f"CRED-{uuid.uuid4().hex[:10].upper()}"
        issued_token = f"qrm_apr_{secrets.token_urlsafe(24)}"
        cred_exp = req.expires_at
        binding_hmac = _sign_credential_binding(
            credential_id=cred_id,
            tenant_id=req.tenant_id,
            approval_id=req.approval_id,
            case_id=req.case_id,
            proposed_action=req.proposed_action,
            parameters_hash=req.parameters_hash,
            amount_minor=req.amount_minor,
            currency=req.currency,
            policy_version=req.policy_version,
            expires_at=cred_exp,
        )
        db.add(
            ApprovalCredentialRecord(
                credential_id=cred_id,
                tenant_id=req.tenant_id,
                approval_id=req.approval_id,
                case_id=req.case_id,
                proposed_action=req.proposed_action,
                parameters_hash=req.parameters_hash,
                amount_minor=req.amount_minor,
                currency=req.currency,
                policy_version=req.policy_version,
                token_hash=_hash_credential_token(issued_token),
                binding_hmac=binding_hmac,
                used=False,
                revoked=False,
                expires_at=cred_exp,
                created_at=now,
            )
        )

    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="APPROVAL_GRANTED",
        resource_type="approval_request",
        resource_id=req.approval_id,
        outcome="ALLOWED",
        metadata={"status": req.status, "credential_issued": issued_token is not None},
    )
    db.commit()
    db.refresh(req)
    return _to_approval_out(
        req,
        issued_token=issued_token,
        credential_id=cred_id,
        credential_expires_at=cred_exp,
    )


def reject_request(
    db: Session,
    *,
    approval_id: str,
    principal: Principal,
    note: str,
) -> ApprovalRequestOut:
    req = _load_scoped_approval(db, tenant_id=principal.tenant_id, approval_id=approval_id)
    if req.status in {"EXECUTED", "REJECTED", "EXPIRED", "INVALIDATED"}:
        raise HTTPException(status_code=409, detail=f"Cannot reject approval in status {req.status}")
    now = utcnow()
    req.status = "REJECTED"
    req.decision_note = note
    req.version += 1
    req.updated_at = now
    db.query(ApprovalCredentialRecord).filter(ApprovalCredentialRecord.approval_id == req.approval_id).update(
        {"revoked": True}
    )
    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="APPROVAL_REJECTED",
        resource_type="approval_request",
        resource_id=req.approval_id,
        outcome="ALLOWED",
        metadata={"note": note},
    )
    db.commit()
    db.refresh(req)
    return _to_approval_out(req)


def request_more_info(
    db: Session,
    *,
    approval_id: str,
    principal: Principal,
    question: str,
) -> ApprovalRequestOut:
    req = _load_scoped_approval(db, tenant_id=principal.tenant_id, approval_id=approval_id)
    if req.status not in {"PENDING", "PARTIALLY_APPROVED"}:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot request more info when approval status is {req.status}",
        )
    now = utcnow()
    req.status = "INFO_REQUESTED"
    req.info_request_prompt = question
    req.version += 1
    req.updated_at = now
    db.commit()
    db.refresh(req)
    return _to_approval_out(req)


def expire_stale_approvals(db: Session, *, tenant_id: str) -> int:
    now = utcnow()
    stale = (
        db.query(ApprovalRequestRecord)
        .filter(
            ApprovalRequestRecord.tenant_id == tenant_id,
            ApprovalRequestRecord.status.in_(["PENDING", "PARTIALLY_APPROVED", "APPROVED", "INFO_REQUESTED"]),
            ApprovalRequestRecord.expires_at <= now,
        )
        .all()
    )
    count = 0
    for req in stale:
        req.status = "EXPIRED"
        req.version += 1
        req.updated_at = now
        db.query(ApprovalCredentialRecord).filter(
            ApprovalCredentialRecord.approval_id == req.approval_id,
            ApprovalCredentialRecord.used.is_(False),
        ).update({"revoked": True})
        count += 1
    db.commit()
    return count


def _hydrate_live_facts(
    db: Session,
    *,
    tenant_id: str,
    order_id: str | None,
    base_facts: dict[str, Any],
) -> tuple[bool, str, dict[str, Any]]:
    """Build a live enterprise snapshot from CRM/OMS/Billing/Carrier for material change detection."""
    live_facts = dict(base_facts)
    live_facts["allow_incomplete_fallback"] = True
    if not order_id:
        return True, "", live_facts

    oms = (
        db.query(SandboxOMSOrder)
        .filter(SandboxOMSOrder.tenant_id == tenant_id, SandboxOMSOrder.order_id == order_id)
        .first()
    )
    if oms is None:
        return False, f"Order {order_id} no longer exists in OMS.", live_facts
    billing = (
        db.query(SandboxBillingInvoice)
        .filter(SandboxBillingInvoice.tenant_id == tenant_id, SandboxBillingInvoice.order_id == order_id)
        .first()
    )
    shipment = (
        db.query(SandboxCarrierShipment)
        .filter(SandboxCarrierShipment.tenant_id == tenant_id, SandboxCarrierShipment.order_id == order_id)
        .first()
    )
    crm = (
        db.query(SandboxCRMCustomer)
        .filter(SandboxCRMCustomer.tenant_id == tenant_id, SandboxCRMCustomer.customer_id == oms.customer_id)
        .first()
    )
    if crm and crm.account_status != "ACTIVE":
        return False, f"Customer account status changed to {crm.account_status}.", live_facts

    live_facts["order_status"] = oms.order_status.lower()
    live_facts["item_value_minor"] = oms.total_minor
    live_facts["amount_minor"] = billing.amount_minor if billing else oms.total_minor
    live_facts["currency"] = billing.currency if billing else oms.currency
    if shipment:
        live_facts["shipment_status"] = shipment.shipment_status.lower()
    if oms.delivered_at:
        d = _as_utc(oms.delivered_at)
        live_facts["days_since_delivery"] = max(0, (utcnow() - d).days)
    return True, "", live_facts


def _re_evaluate_live_source_state(
    db: Session,
    *,
    req: ApprovalRequestRecord,
    dec_record: PolicyDecisionRecord,
) -> tuple[bool, str, str]:
    """Re-fetch live enterprise state & re-run PolicyEvaluator immediately before execution."""
    stored_facts = dict(dec_record.source_state_snapshot_json or {})
    order_id = req.order_id or stored_facts.get("order_id")
    ok, err_msg, live_facts = _hydrate_live_facts(
        db, tenant_id=req.tenant_id, order_id=order_id, base_facts=stored_facts
    )
    if not ok:
        return False, "DENY", err_msg

    # Material change detection vs original approved amount
    if (
        order_id
        and req.proposed_action in {"stage_refund_draft", "create_replacement_request"}
        and req.amount_minor > 0
        and abs(int(live_facts["amount_minor"]) - req.amount_minor) > 0
    ):
        return (
            False,
            "DENY",
            f"Live source amount changed ({live_facts['amount_minor']} != approved {req.amount_minor}).",
        )

    live_eval, _snap, live_state_hash = evaluate_policy_deterministic(
        tenant_id=req.tenant_id,
        request=PolicyEvaluateRequest(
            case_id=req.case_id,
            ticket_id=req.ticket_id,
            intent_category=dec_record.intent_category,
            proposed_action=req.proposed_action,
            action_parameters=dict(req.parameters_json or {}),
            facts=live_facts,
        ),
    )

    if live_state_hash != req.source_state_hash:
        return False, live_eval.decision, "Material source state changed after approval was minted."
    if live_eval.decision == "DENY":
        return False, live_eval.decision, "; ".join(live_eval.reasons)
    return True, live_eval.decision, "Live source state and policy re-evaluation verified."


def execute_approved_action(
    db: Session,
    *,
    approval_id: str,
    principal: Principal,
    body: ApprovalExecuteRequest,
) -> ApprovalExecuteOut:
    """Verify single-use bound credential + pre-execution live re-evaluation, then run bounded action."""
    if body.proposed_action.lower().strip() in FORBIDDEN_DISBURSEMENT_ACTIONS:
        raise HTTPException(
            status_code=403,
            detail="Quorum strictly prohibits automated monetary disbursement.",
        )

    req = _load_scoped_approval(db, tenant_id=principal.tenant_id, approval_id=approval_id)
    now = utcnow()

    if _as_utc(req.expires_at) <= now:
        req.status = "EXPIRED"
        req.updated_at = now
        db.commit()
        raise HTTPException(status_code=409, detail="Approval request expired before execution")

    if req.status != "APPROVED":
        raise HTTPException(
            status_code=409, detail=f"Approval request is in status {req.status}, not APPROVED"
        )

    tok_hash = _hash_credential_token(body.credential_token)
    cred = db.query(ApprovalCredentialRecord).filter(ApprovalCredentialRecord.token_hash == tok_hash).first()
    if cred is None or cred.tenant_id != principal.tenant_id or cred.approval_id != req.approval_id:
        raise HTTPException(status_code=403, detail="Invalid or cross-tenant approval credential")
    if cred.used:
        raise HTTPException(
            status_code=409, detail="Approval credential has already been used (replay blocked)"
        )
    if cred.revoked:
        raise HTTPException(status_code=403, detail="Approval credential has been revoked")
    if _as_utc(cred.expires_at) <= now:
        cred.revoked = True
        db.commit()
        raise HTTPException(status_code=409, detail="Approval credential has expired")

    # Verify cryptographic HMAC binding AND exact parameter/amount/action match
    expected_hmac = _sign_credential_binding(
        credential_id=cred.credential_id,
        tenant_id=cred.tenant_id,
        approval_id=cred.approval_id,
        case_id=cred.case_id,
        proposed_action=cred.proposed_action,
        parameters_hash=cred.parameters_hash,
        amount_minor=cred.amount_minor,
        currency=cred.currency,
        policy_version=cred.policy_version,
        expires_at=cred.expires_at,
    )
    if not hmac.compare_digest(cred.binding_hmac, expected_hmac):
        raise HTTPException(status_code=403, detail="Credential cryptographic signature check failed")

    req_params_hash = canonical_json_hash(body.action_parameters)
    mismatch_reasons: list[str] = []
    if body.proposed_action != cred.proposed_action:
        mismatch_reasons.append(f"action mismatch ({body.proposed_action} != {cred.proposed_action})")
    if body.amount_minor != cred.amount_minor:
        mismatch_reasons.append(f"amount mismatch ({body.amount_minor} != {cred.amount_minor})")
    if body.currency.upper() != cred.currency:
        mismatch_reasons.append(f"currency mismatch ({body.currency} != {cred.currency})")
    if req_params_hash != cred.parameters_hash:
        mismatch_reasons.append("action parameters modified relative to approved payload")

    if mismatch_reasons:
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="APPROVAL_BINDING_MISMATCH",
            resource_type="approval_credential",
            resource_id=cred.credential_id,
            outcome="DENIED",
            metadata={"reasons": mismatch_reasons},
        )
        db.commit()
        raise HTTPException(
            status_code=403,
            detail=f"Approval credential binding invalidated: {'; '.join(mismatch_reasons)}",
        )

    # Mandatory pre-execution re-evaluation against live source state
    dec_record = (
        db.query(PolicyDecisionRecord).filter(PolicyDecisionRecord.decision_id == req.decision_id).first()
    )
    if dec_record is None:
        raise HTTPException(status_code=500, detail="Originating policy decision missing")

    still_valid, live_decision, re_eval_msg = _re_evaluate_live_source_state(
        db, req=req, dec_record=dec_record
    )
    if not still_valid:
        req.status = "INVALIDATED"
        req.decision_note = f"Invalidated pre-execution: {re_eval_msg}"
        req.version += 1
        req.updated_at = now
        cred.revoked = True
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="APPROVAL_INVALIDATED_PRE_EXECUTION",
            resource_type="approval_request",
            resource_id=req.approval_id,
            outcome="DENIED",
            metadata={"reason": re_eval_msg},
        )
        db.commit()
        raise HTTPException(status_code=409, detail=f"Approval invalidated pre-execution: {re_eval_msg}")

    # Atomic single-use credential consumption
    consume_stmt = (
        update(ApprovalCredentialRecord)
        .where(
            ApprovalCredentialRecord.credential_id == cred.credential_id,
            ApprovalCredentialRecord.used.is_(False),
            ApprovalCredentialRecord.revoked.is_(False),
        )
        .values(used=True, used_at=now)
    )
    if getattr(db.execute(consume_stmt), "rowcount", 0) == 0:
        db.rollback()
        raise HTTPException(status_code=409, detail="Concurrent credential replay rejected")

    # Bounded non-disbursement execution
    exec_result: dict[str, Any] = {"action": req.proposed_action, "status": "COMPLETED"}
    order_id = req.order_id or req.parameters_json.get("order_id")
    if req.proposed_action == "stage_refund_draft" and order_id:
        oms = (
            db.query(SandboxOMSOrder)
            .filter(SandboxOMSOrder.tenant_id == req.tenant_id, SandboxOMSOrder.order_id == order_id)
            .first()
        )
        billing = (
            db.query(SandboxBillingInvoice)
            .filter(
                SandboxBillingInvoice.tenant_id == req.tenant_id,
                SandboxBillingInvoice.order_id == order_id,
            )
            .first()
        )
        sb_ticket = (
            db.query(SandboxTicket)
            .filter(SandboxTicket.tenant_id == req.tenant_id, SandboxTicket.order_id == order_id)
            .first()
        )
        resolved_ticket_id = req.ticket_id or (sb_ticket.ticket_id if sb_ticket else None)
        if oms and billing and resolved_ticket_id:
            draft_id = f"RFD-POL-{uuid.uuid4().hex[:8].upper()}"
            db.add(
                SandboxPaymentRefundDraft(
                    refund_id=draft_id,
                    tenant_id=req.tenant_id,
                    invoice_id=billing.invoice_id,
                    order_id=order_id,
                    customer_id=oms.customer_id,
                    ticket_id=resolved_ticket_id,
                    amount_minor=req.amount_minor,
                    currency=req.currency,
                    eligibility_ref=f"POL-{req.approval_id}",
                    reason=req.decision_note or f"Policy-approved refund draft ({req.approval_id})",
                    status="DRAFT",
                    requires_second_approver=req.requires_dual_approval,
                    approver_1=req.approver_1_user_id,
                    approver_2=req.approver_2_user_id,
                    idempotency_key=f"approval:{req.approval_id}",
                    version=1,
                    created_at=now,
                    updated_at=now,
                )
            )
            exec_result = {"refund_draft_id": draft_id, "draft_status": "DRAFT", "funds_released": False}
    elif req.proposed_action == "create_replacement_request" and order_id:
        oms = (
            db.query(SandboxOMSOrder)
            .filter(SandboxOMSOrder.tenant_id == req.tenant_id, SandboxOMSOrder.order_id == order_id)
            .first()
        )
        item = (
            db.query(SandboxOMSOrderItem)
            .filter(
                SandboxOMSOrderItem.tenant_id == req.tenant_id,
                SandboxOMSOrderItem.order_id == order_id,
            )
            .first()
        )
        if oms and item:
            rep_id = f"REP-POL-{uuid.uuid4().hex[:8].upper()}"
            trk_id = f"TRK-POL-{uuid.uuid4().hex[:8].upper()}"
            db.add(
                SandboxOMSReplacement(
                    replacement_id=rep_id,
                    tenant_id=req.tenant_id,
                    order_id=order_id,
                    customer_id=oms.customer_id,
                    ticket_id=req.ticket_id or f"TKT-{order_id.lstrip('#')}-WEB",
                    sku=item.sku,
                    quantity=1,
                    reason=req.decision_note or f"Policy-approved replacement ({req.approval_id})",
                    status="CREATED",
                    tracking_id=trk_id,
                    idempotency_key=f"approval:{req.approval_id}",
                    version=1,
                    created_at=now,
                    updated_at=now,
                )
            )
            exec_result = {"replacement_id": rep_id, "replacement_status": "CREATED", "tracking_id": trk_id}

    req.status = "EXECUTED"
    req.version += 1
    req.updated_at = now
    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="APPROVAL_EXECUTED",
        resource_type="approval_request",
        resource_id=req.approval_id,
        outcome="ALLOWED",
        metadata={"credential_id": cred.credential_id, "action": req.proposed_action},
    )
    db.commit()

    return ApprovalExecuteOut(
        approval_id=req.approval_id,
        credential_id=cred.credential_id,
        status="EXECUTED",
        executed_action=req.proposed_action,
        re_evaluated_decision=live_decision,  # type: ignore[arg-type]
        re_evaluated_policy_version=dec_record.policy_version,
        execution_result=exec_result,
        executed_at=now,
    )
