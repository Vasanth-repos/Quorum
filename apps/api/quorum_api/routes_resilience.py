from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from quorum_contracts import (
    ChaosSwitchboardOut,
    ChaosToggleRequest,
    DeadLetterOut,
    IncidentRecordOut,
    OperationalAlertOut,
    RecoveryJobOut,
    ResilienceStatusOut,
)
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import get_db
from quorum_api.recovery_db import (
    DeadLetterRecord,
    IncidentRecord,
    OperationalAlertRecord,
    RecoveryJobRecord,
)
from quorum_api.resilience import (
    get_chaos_switchboard,
    list_circuit_breakers,
    recover_workflow_from_checkpoint,
    reset_resilience_state,
    run_recovery_cycle,
)
from quorum_api.security.rbac import Principal, require_permission
from quorum_api.verification import append_ledger_entry

resilience_router = APIRouter(prefix="/api/v1/resilience", tags=["resilience"])
chaos_router = APIRouter(prefix="/api/v1/chaos", tags=["chaos"])


@resilience_router.get("/status", response_model=ResilienceStatusOut)
def get_resilience_status(
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("audit:read")),
) -> ResilienceStatusOut:
    queued_jobs = (
        db.query(RecoveryJobRecord)
        .filter(
            RecoveryJobRecord.tenant_id == principal.tenant_id,
            RecoveryJobRecord.status.in_(["QUEUED", "RETRY_SCHEDULED", "RUNNING"]),
        )
        .count()
    )
    dead_letters = (
        db.query(DeadLetterRecord).filter(DeadLetterRecord.tenant_id == principal.tenant_id).count()
    )
    open_incidents = (
        db.query(IncidentRecord)
        .filter(
            IncidentRecord.tenant_id == principal.tenant_id,
            IncidentRecord.status != "RESOLVED",
        )
        .count()
    )
    active_alerts = (
        db.query(OperationalAlertRecord)
        .filter(
            OperationalAlertRecord.tenant_id == principal.tenant_id,
            OperationalAlertRecord.acknowledged.is_(False),
        )
        .count()
    )
    return ResilienceStatusOut(
        environment=settings.quorum_env,
        chaos_switchboard_enabled=get_chaos_switchboard().is_chaos_allowed(),
        circuit_breakers=list_circuit_breakers(),
        queued_recovery_jobs=queued_jobs,
        dead_letter_jobs=dead_letters,
        open_incidents=open_incidents,
        active_alerts=active_alerts,
    )


@resilience_router.get("/recovery/jobs", response_model=list[RecoveryJobOut])
def list_recovery_jobs(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("audit:read")),
) -> list[RecoveryJobOut]:
    rows = (
        db.query(RecoveryJobRecord)
        .filter(RecoveryJobRecord.tenant_id == principal.tenant_id)
        .order_by(RecoveryJobRecord.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        RecoveryJobOut(
            job_id=r.job_id,
            tenant_id=r.tenant_id,
            case_id=r.case_id,
            workflow_id=r.workflow_id,
            operation_id=r.operation_id,
            job_type=r.job_type,
            status=r.status,  # type: ignore[arg-type]
            attempts=r.attempts,
            max_attempts=r.max_attempts,
            last_error=r.last_error,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )
        for r in rows
    ]


@resilience_router.post("/recovery/run")
def trigger_recovery_cycle(
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("policy:evaluate")),
) -> dict[str, int]:
    return run_recovery_cycle(db, tenant_id=principal.tenant_id)


@resilience_router.post("/recovery/workflows/{workflow_id}/recover")
def recover_workflow_endpoint(
    workflow_id: str,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("policy:evaluate")),
) -> dict[str, str | None]:
    wf = recover_workflow_from_checkpoint(db, tenant_id=principal.tenant_id, workflow_id=workflow_id)
    append_ledger_entry(
        db,
        tenant_id=principal.tenant_id,
        case_id=wf.case_id,
        workflow_id=wf.workflow_id,
        event_type="WORKFLOW_CHECKPOINT_RECOVERED",
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        payload={"workflow_id": wf.workflow_id, "status": wf.status},
    )
    return {
        "workflow_id": wf.workflow_id,
        "case_id": wf.case_id,
        "status": wf.status,
        "active_agent": wf.active_agent,
        "outcome_type": wf.outcome_type,
    }


@resilience_router.get("/dead-letters", response_model=list[DeadLetterOut])
def list_dead_letters(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("audit:read")),
) -> list[DeadLetterOut]:
    rows = (
        db.query(DeadLetterRecord)
        .filter(DeadLetterRecord.tenant_id == principal.tenant_id)
        .order_by(DeadLetterRecord.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        DeadLetterOut(
            dlq_id=r.dlq_id,
            job_id=r.job_id,
            tenant_id=r.tenant_id,
            case_id=r.case_id,
            job_type=r.job_type,
            attempts=r.attempts,
            error_summary=r.error_summary,
            payload=dict(r.payload_json or {}),
            created_at=r.created_at,
        )
        for r in rows
    ]


@resilience_router.get("/incidents", response_model=list[IncidentRecordOut])
def list_incidents(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("audit:read")),
) -> list[IncidentRecordOut]:
    rows = (
        db.query(IncidentRecord)
        .filter(IncidentRecord.tenant_id == principal.tenant_id)
        .order_by(IncidentRecord.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        IncidentRecordOut(
            incident_id=r.incident_id,
            tenant_id=r.tenant_id,
            case_id=r.case_id,
            workflow_id=r.workflow_id,
            incident_type=r.incident_type,
            severity=r.severity,  # type: ignore[arg-type]
            status=r.status,  # type: ignore[arg-type]
            summary=r.summary,
            evidence_pack=dict(r.evidence_pack_json or {}),
            created_at=r.created_at,
            updated_at=r.updated_at,
        )
        for r in rows
    ]


@resilience_router.get("/alerts", response_model=list[OperationalAlertOut])
def list_alerts(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("audit:read")),
) -> list[OperationalAlertOut]:
    rows = (
        db.query(OperationalAlertRecord)
        .filter(OperationalAlertRecord.tenant_id == principal.tenant_id)
        .order_by(OperationalAlertRecord.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        OperationalAlertOut(
            alert_id=r.alert_id,
            tenant_id=r.tenant_id,
            severity=r.severity,  # type: ignore[arg-type]
            component=r.component,
            alert_type=r.alert_type,
            message=r.message,
            metadata=dict(r.metadata_json or {}),
            acknowledged=r.acknowledged,
            created_at=r.created_at,
        )
        for r in rows
    ]


@resilience_router.post("/alerts/{alert_id}/ack")
def acknowledge_alert(
    alert_id: str,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("policy:evaluate")),
) -> dict[str, bool | str]:
    row = (
        db.query(OperationalAlertRecord)
        .filter(
            OperationalAlertRecord.tenant_id == principal.tenant_id,
            OperationalAlertRecord.alert_id == alert_id,
        )
        .first()
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")
    row.acknowledged = True
    db.commit()
    return {"alert_id": alert_id, "acknowledged": True}


@resilience_router.post("/circuit-breakers/reset")
def reset_circuits(
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("tenants:manage")),
) -> dict[str, object]:
    reset_resilience_state()
    append_ledger_entry(
        db,
        tenant_id=principal.tenant_id,
        case_id="OPS-RESILIENCE",
        workflow_id=None,
        event_type="CIRCUIT_BREAKERS_RESET",
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        payload={"environment": settings.quorum_env},
    )
    return {"reset": True, "circuit_breakers": [c.model_dump(mode="json") for c in list_circuit_breakers()]}


@chaos_router.get("/status", response_model=ChaosSwitchboardOut)
def get_chaos_status(
    principal: Principal = Depends(require_permission("tenants:manage")),
) -> ChaosSwitchboardOut:
    chaos = get_chaos_switchboard()
    chaos.assert_control_allowed()
    return chaos.status(tenant_id=principal.tenant_id)


@chaos_router.post("/toggle", response_model=ChaosSwitchboardOut)
def toggle_chaos_fault(
    body: ChaosToggleRequest,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("tenants:manage")),
) -> ChaosSwitchboardOut:
    chaos = get_chaos_switchboard()
    if body.enabled:
        chaos.enable_fault(
            tenant_id=principal.tenant_id,
            fault_name=body.fault_name,
            remaining_hits=body.remaining_hits,
            note=body.note,
        )
    else:
        chaos.disable_fault(tenant_id=principal.tenant_id, fault_name=body.fault_name)

    append_ledger_entry(
        db,
        tenant_id=principal.tenant_id,
        case_id="OPS-CHAOS-SWITCHBOARD",
        workflow_id=None,
        event_type="CHAOS_FAULT_TOGGLED",
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        payload={
            "fault_name": body.fault_name,
            "enabled": body.enabled,
            "remaining_hits": body.remaining_hits,
        },
    )
    return chaos.status(tenant_id=principal.tenant_id)


@chaos_router.post("/reset", response_model=ChaosSwitchboardOut)
def reset_chaos_switchboard(
    principal: Principal = Depends(require_permission("tenants:manage")),
) -> ChaosSwitchboardOut:
    chaos = get_chaos_switchboard()
    chaos.assert_control_allowed()
    chaos.reset()
    return chaos.status(tenant_id=principal.tenant_id)
