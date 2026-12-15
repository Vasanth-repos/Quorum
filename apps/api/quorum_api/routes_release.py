from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from quorum_contracts import (
    DataRetentionDeletionOut,
    DataRetentionDeletionRequest,
    ReleaseVersionOut,
    TenantDeploymentMode,
    TenantDeploymentModeOut,
    TenantDeploymentModeUpdateRequest,
    TenantOnboardingOut,
    TenantOnboardingRequest,
)
from sqlalchemy.orm import Session

from quorum_api.config import REPO_ROOT, settings
from quorum_api.db import get_db, utcnow
from quorum_api.intake_db import InboundMessageRecord, IntakeTicketRecord
from quorum_api.observability import set_tenant_budget_limits
from quorum_api.observability_db import TelemetryTraceRecord
from quorum_api.sandbox_db import SandboxCRMCustomer
from quorum_api.security.audit import record_security_event
from quorum_api.security.oidc import hash_password
from quorum_api.security.rbac import Principal, require_permission
from quorum_api.security_db import TenantMembershipRecord, TenantRecord, UserAccountRecord

router = APIRouter(prefix="/api/v1/release", tags=["release-operations"])


def _read_version_file() -> str:
    v_path = Path(REPO_ROOT / "VERSION")
    if v_path.exists():
        return v_path.read_text(encoding="utf-8").strip()
    return settings.quorum_version


@router.get("/version", response_model=ReleaseVersionOut)
def get_release_version() -> ReleaseVersionOut:
    return ReleaseVersionOut(
        release_version=_read_version_file(),
        environment=settings.quorum_env,
        oidc_mode=settings.quorum_oidc_mode,
        chaos_switchboard_enabled=bool(
            settings.quorum_env.lower().strip() != "production" and settings.quorum_chaos_switchboard_enabled
        ),
        sandbox_enabled=bool(settings.quorum_sandbox_enabled),
        auto_refund_disbursement_possible=False,
        readiness_classification="STAGING_READY",
    )


@router.post("/tenants/onboard", response_model=TenantOnboardingOut, status_code=status.HTTP_201_CREATED)
def guided_tenant_onboarding(
    body: TenantOnboardingRequest,
    principal: Principal = Depends(require_permission("tenants:manage")),
    db: Session = Depends(get_db),
) -> TenantOnboardingOut:
    """
    Provision a new enterprise tenant safely starting in strict `shadow` mode.
    Automated writes stay disabled until pilot review explicitly promotes `deployment_mode`.
    """
    existing = db.query(TenantRecord).filter(TenantRecord.tenant_id == body.tenant_id).first()
    if existing is not None:
        raise HTTPException(status_code=409, detail=f"Tenant '{body.tenant_id}' already exists.")

    now = utcnow()
    tenant = TenantRecord(
        tenant_id=body.tenant_id,
        name=body.tenant_name,
        status="ACTIVE",
        deployment_mode="shadow",
        onboarding_completed=True,
        data_retention_days=body.data_retention_days,
        pilot_reviewed_at=None,
        created_at=now,
    )
    db.add(tenant)
    db.flush()

    admin_user = (
        db.query(UserAccountRecord).filter(UserAccountRecord.email == body.admin_email.lower()).first()
    )
    if admin_user is None:
        admin_uid = f"USR-{uuid.uuid4().hex[:8].upper()}"
        admin_user = UserAccountRecord(
            user_id=admin_uid,
            subject=f"sub-{admin_uid.lower()}",
            email=body.admin_email.lower(),
            full_name=body.admin_full_name,
            password_hash=hash_password(f"QuorumTmp!{uuid.uuid4().hex[:8]}"),
            linked_customer_id=None,
            is_active=True,
            created_at=now,
        )
        db.add(admin_user)
        db.flush()

    db.add(
        TenantMembershipRecord(
            tenant_id=body.tenant_id,
            user_id=admin_user.user_id,
            role="tenant_admin",
            created_at=now,
        )
    )
    set_tenant_budget_limits(
        db,
        tenant_id=body.tenant_id,
        token_limit=body.daily_token_limit,
        cost_limit_usd=body.daily_cost_limit_usd,
        updated_by=principal.user_id,
    )
    record_security_event(
        db,
        tenant_id=body.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="TENANT_ONBOARDED_SHADOW_MODE",
        resource_type="tenant",
        resource_id=body.tenant_id,
        outcome="ALLOWED",
        metadata={"deployment_mode": "shadow", "retention_days": body.data_retention_days},
    )
    db.commit()

    return TenantOnboardingOut(
        tenant_id=tenant.tenant_id,
        tenant_name=tenant.name,
        deployment_mode="shadow",
        admin_user_id=admin_user.user_id,
        data_retention_days=body.data_retention_days,
        onboarding_steps_completed=[
            "tenant_record_created_in_shadow_mode",
            "tenant_admin_rbac_assigned",
            "per_tenant_model_budget_configured",
            "security_audit_event_recorded",
        ],
        next_recommended_step=(
            "Ingest tenant policy pack & KB documents, connect sandbox enterprise integrations, "
            "and observe shadow evaluations before promoting to `read_only` or `low_risk`."
        ),
        created_at=now,
    )


@router.put("/tenants/deployment-mode", response_model=TenantDeploymentModeOut)
def update_tenant_deployment_mode(
    body: TenantDeploymentModeUpdateRequest,
    principal: Principal = Depends(require_permission("tenants:manage")),
    db: Session = Depends(get_db),
) -> TenantDeploymentModeOut:
    """
    Transition tenant autonomy mode with strict pilot-review gating before enabling automated T1 writes.
    Consequential T2 actions and financial disbursements ALWAYS remain human-gated.
    """
    tenant = db.query(TenantRecord).filter(TenantRecord.tenant_id == principal.tenant_id).first()
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found.")

    if body.deployment_mode in ("low_risk", "consequential_human") and not body.pilot_outcomes_reviewed:
        raise HTTPException(
            status_code=409,
            detail=(
                "Promoting a tenant to automated `low_risk` or `consequential_human` mode requires "
                "`pilot_outcomes_reviewed=true` confirming shadow/pilot evaluation review."
            ),
        )

    now = utcnow()
    prev_mode = tenant.deployment_mode
    tenant.deployment_mode = body.deployment_mode
    if body.pilot_outcomes_reviewed:
        tenant.pilot_reviewed_at = now

    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="TENANT_DEPLOYMENT_MODE_CHANGED",
        resource_type="tenant",
        resource_id=principal.tenant_id,
        outcome="ALLOWED",
        metadata={
            "previous_mode": prev_mode,
            "new_mode": body.deployment_mode,
            "pilot_outcomes_reviewed": body.pilot_outcomes_reviewed,
            "review_note": body.review_note,
        },
    )
    db.commit()

    mode_typed: TenantDeploymentMode = body.deployment_mode
    return TenantDeploymentModeOut(
        tenant_id=tenant.tenant_id,
        deployment_mode=mode_typed,
        pilot_reviewed_at=tenant.pilot_reviewed_at,
        auto_disbursement_enabled=False,
        human_approval_required_for_t2=True,
        updated_at=now,
    )


@router.post("/retention/delete-customer-data", response_model=DataRetentionDeletionOut)
def delete_or_anonymize_customer_data(
    body: DataRetentionDeletionRequest,
    principal: Principal = Depends(require_permission("tenants:manage")),
    db: Session = Depends(get_db),
) -> DataRetentionDeletionOut:
    """
    Right-to-deletion / data-retention scrub workflow for a customer within the tenant.
    Anonymizes PII in CRM, intake tickets, inbound messages, and telemetry traces
    while keeping anonymized hash-chained `audit_chain` integrity intact.
    """
    tid = principal.tenant_id
    now = utcnow()

    crm_rows = (
        db.query(SandboxCRMCustomer)
        .filter(
            SandboxCRMCustomer.tenant_id == tid,
            SandboxCRMCustomer.customer_id == body.customer_id,
        )
        .all()
    )
    for c in crm_rows:
        c.full_name = "[REDACTED_CUSTOMER]"
        c.email = f"redacted+{c.customer_id.lower()}@deleted.invalid"
        c.phone = "+00000000000"
        c.verified_contacts = {}
        c.identity_refs = {"retention_status": "DELETED"}

    tkt_rows = (
        db.query(IntakeTicketRecord)
        .filter(
            IntakeTicketRecord.tenant_id == tid,
            IntakeTicketRecord.customer_id == body.customer_id,
        )
        .all()
    )
    tkt_ids = [t.ticket_id for t in tkt_rows]
    for t in tkt_rows:
        t.subject = "[REDACTED_BY_RETENTION_POLICY]"
        t.clarification_question = None

    msg_count = 0
    if tkt_ids:
        msgs = (
            db.query(InboundMessageRecord)
            .filter(
                InboundMessageRecord.tenant_id == tid,
                InboundMessageRecord.ticket_id.in_(tkt_ids),
            )
            .all()
        )
        for m in msgs:
            m.redacted_text = "[REDACTED_BY_RETENTION_POLICY]"
            m.sender_ref_redacted = "redacted"
            msg_count += 1

    trc_count = 0
    if tkt_ids:
        trc_count = int(
            db.query(TelemetryTraceRecord)
            .filter(
                TelemetryTraceRecord.tenant_id == tid,
                TelemetryTraceRecord.case_id.in_(tkt_ids),
            )
            .delete(synchronize_session=False)
            or 0
        )

    record_security_event(
        db,
        tenant_id=tid,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="CUSTOMER_DATA_RETENTION_SCRUBBED",
        resource_type="customer",
        resource_id=body.customer_id,
        outcome="ALLOWED",
        metadata={
            "reason": body.reason,
            "redacted_crm": len(crm_rows),
            "redacted_tickets": len(tkt_rows),
            "redacted_messages": msg_count,
            "deleted_traces": int(trc_count or 0),
        },
    )
    db.commit()

    return DataRetentionDeletionOut(
        tenant_id=tid,
        customer_id=body.customer_id,
        redacted_customer_rows=len(crm_rows),
        redacted_ticket_rows=len(tkt_rows),
        redacted_message_rows=msg_count,
        redacted_telemetry_rows=int(trc_count or 0),
        audit_chain_preserved=True,
        completed_at=now,
    )
