from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from quorum_contracts import (
    ApprovalActionNoteRequest,
    ApprovalCreateRequest,
    ApprovalExecuteOut,
    ApprovalExecuteRequest,
    ApprovalRequestInfoRequest,
    ApprovalRequestOut,
    PaginatedResponse,
    PolicyDecisionOut,
    PolicyEvaluateRequest,
    PolicyEvidenceRef,
)
from sqlalchemy.orm import Session

from quorum_api.db import get_db
from quorum_api.orchestrator_db import WorkflowRunRecord
from quorum_api.policy import (
    approve_request,
    create_approval_request,
    evaluate_and_persist_policy,
    execute_approved_action,
    expire_stale_approvals,
    reject_request,
    request_more_info,
)
from quorum_api.policy_db import ApprovalRequestRecord
from quorum_api.routes_workflows import _notify_portal_ws_for_workflow
from quorum_api.security.rbac import Principal, require_permission

router = APIRouter(prefix="/api/v1", tags=["policy-and-approvals"])


def _approval_out(req: ApprovalRequestRecord) -> ApprovalRequestOut:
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
    )


@router.post("/policy/evaluate", response_model=PolicyDecisionOut, status_code=status.HTTP_201_CREATED)
def evaluate_policy_endpoint(
    body: PolicyEvaluateRequest,
    principal: Principal = Depends(require_permission("policy:evaluate")),
    db: Session = Depends(get_db),
) -> PolicyDecisionOut:
    return evaluate_and_persist_policy(db, principal=principal, request=body)


@router.post("/approvals", response_model=ApprovalRequestOut, status_code=status.HTTP_201_CREATED)
def create_approval_endpoint(
    body: ApprovalCreateRequest,
    principal: Principal = Depends(require_permission("approvals:create")),
    db: Session = Depends(get_db),
) -> ApprovalRequestOut:
    return create_approval_request(db, principal=principal, body=body)


@router.get("/approvals", response_model=PaginatedResponse[ApprovalRequestOut])
def list_approvals_endpoint(
    approval_status: str | None = Query(default=None, alias="status"),
    case_id: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_permission("approvals:read")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ApprovalRequestOut]:
    q = db.query(ApprovalRequestRecord).filter(ApprovalRequestRecord.tenant_id == principal.tenant_id)
    if approval_status:
        q = q.filter(ApprovalRequestRecord.status == approval_status.upper().strip())
    if case_id:
        q = q.filter(ApprovalRequestRecord.case_id == case_id.strip())
    total = q.count()
    rows = q.order_by(ApprovalRequestRecord.created_at.desc()).offset(offset).limit(limit).all()
    return PaginatedResponse[ApprovalRequestOut](
        items=[_approval_out(r) for r in rows], total=total, limit=limit, offset=offset
    )


@router.get("/approvals/{approval_id}", response_model=ApprovalRequestOut)
def get_approval_endpoint(
    approval_id: str,
    principal: Principal = Depends(require_permission("approvals:read")),
    db: Session = Depends(get_db),
) -> ApprovalRequestOut:
    req = db.query(ApprovalRequestRecord).filter(ApprovalRequestRecord.approval_id == approval_id).first()
    if req is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    if req.tenant_id != principal.tenant_id:
        raise HTTPException(status_code=403, detail="Cross-tenant approval access denied")
    return _approval_out(req)


def _notify_approval_change(db: Session, *, tenant_id: str, case_id: str, detail: str) -> None:
    wf = (
        db.query(WorkflowRunRecord)
        .filter(WorkflowRunRecord.tenant_id == tenant_id, WorkflowRunRecord.case_id == case_id)
        .order_by(WorkflowRunRecord.updated_at.desc())
        .first()
    )
    if wf is not None:
        _notify_portal_ws_for_workflow(db, wf, detail=detail)


@router.post("/approvals/{approval_id}/approve", response_model=ApprovalRequestOut)
def approve_approval_endpoint(
    approval_id: str,
    body: ApprovalActionNoteRequest,
    principal: Principal = Depends(require_permission("approvals:decide")),
    db: Session = Depends(get_db),
) -> ApprovalRequestOut:
    out = approve_request(db, approval_id=approval_id, principal=principal, note=body.note)
    _notify_approval_change(
        db, tenant_id=out.tenant_id, case_id=out.case_id, detail=f"Approval status updated: {out.status}"
    )
    return out


@router.post("/approvals/{approval_id}/reject", response_model=ApprovalRequestOut)
def reject_approval_endpoint(
    approval_id: str,
    body: ApprovalActionNoteRequest,
    principal: Principal = Depends(require_permission("approvals:decide")),
    db: Session = Depends(get_db),
) -> ApprovalRequestOut:
    out = reject_request(db, approval_id=approval_id, principal=principal, note=body.note)
    _notify_approval_change(
        db, tenant_id=out.tenant_id, case_id=out.case_id, detail=f"Approval status updated: {out.status}"
    )
    return out


@router.post("/approvals/{approval_id}/request-info", response_model=ApprovalRequestOut)
def request_info_endpoint(
    approval_id: str,
    body: ApprovalRequestInfoRequest,
    principal: Principal = Depends(require_permission("approvals:decide")),
    db: Session = Depends(get_db),
) -> ApprovalRequestOut:
    return request_more_info(db, approval_id=approval_id, principal=principal, question=body.question)


@router.post("/approvals/expire-stale")
def expire_stale_approvals_endpoint(
    principal: Principal = Depends(require_permission("approvals:decide")),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    expired_count = expire_stale_approvals(db, tenant_id=principal.tenant_id)
    return {"expired_count": expired_count}


@router.post("/approvals/{approval_id}/execute", response_model=ApprovalExecuteOut)
def execute_approval_endpoint(
    approval_id: str,
    body: ApprovalExecuteRequest,
    principal: Principal = Depends(require_permission("approvals:execute")),
    db: Session = Depends(get_db),
) -> ApprovalExecuteOut:
    return execute_approved_action(db, approval_id=approval_id, principal=principal, body=body)
