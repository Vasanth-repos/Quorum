from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy.orm import Session

from quorum_api.db import utcnow
from quorum_api.mcp_db import MCPOperationRecord
from quorum_api.orchestrator_db import WorkflowRunRecord
from quorum_api.recovery_db import (
    DeadLetterRecord,
    IncidentRecord,
    OperationalAlertRecord,
    RecoveryJobRecord,
)
from quorum_api.resilience.primitives import list_circuit_breakers
from quorum_api.sandbox_db import SandboxOMSReplacement, SandboxPaymentRefundDraft
from quorum_api.security.pii import redact_pii_dict


def emit_operational_alert(
    db: Session,
    *,
    tenant_id: str,
    severity: Literal["INFO", "WARN", "HIGH", "CRITICAL"],
    component: str,
    alert_type: str,
    message: str,
    metadata: dict[str, Any] | None = None,
) -> OperationalAlertRecord:
    rec = OperationalAlertRecord(
        alert_id=f"ALT-{uuid.uuid4().hex[:10].upper()}",
        tenant_id=tenant_id,
        severity=severity,
        component=component,
        alert_type=alert_type,
        message=message[:1000],
        metadata_json=redact_pii_dict(metadata or {}),
        acknowledged=False,
        created_at=utcnow(),
    )
    db.add(rec)
    db.flush()
    return rec


def create_incident_with_evidence(
    db: Session,
    *,
    tenant_id: str,
    case_id: str,
    workflow_id: str | None,
    incident_type: str,
    severity: Literal["P1", "P2", "P3"],
    summary: str,
    evidence_pack: dict[str, Any],
) -> IncidentRecord:
    safe_pack = redact_pii_dict(
        {
            **evidence_pack,
            "circuit_breakers": [cb.model_dump(mode="json") for cb in list_circuit_breakers()],
        }
    )
    rec = IncidentRecord(
        incident_id=f"INC-{uuid.uuid4().hex[:10].upper()}",
        tenant_id=tenant_id,
        case_id=case_id,
        workflow_id=workflow_id,
        incident_type=incident_type,
        severity=severity,
        status="ESCALATED",
        summary=summary[:1000],
        evidence_pack_json=safe_pack,
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    db.add(rec)
    db.flush()
    return rec


def enqueue_recovery_job(
    db: Session,
    *,
    tenant_id: str,
    case_id: str,
    workflow_id: str | None,
    operation_id: str | None,
    job_type: str,
    payload: dict[str, Any],
    max_attempts: int = 3,
    last_error: str | None = None,
) -> RecoveryJobRecord:
    rec = RecoveryJobRecord(
        job_id=f"REC-{uuid.uuid4().hex[:10].upper()}",
        tenant_id=tenant_id,
        case_id=case_id,
        workflow_id=workflow_id,
        operation_id=operation_id,
        job_type=job_type,
        status="QUEUED",
        attempts=0,
        max_attempts=min(3, max(1, max_attempts)),
        next_attempt_at=utcnow(),
        payload_json=redact_pii_dict(payload),
        last_error=last_error,
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    db.add(rec)
    db.flush()
    return rec


def _move_to_dlq(db: Session, job: RecoveryJobRecord, error_summary: str) -> DeadLetterRecord:
    job.status = "DEAD_LETTERED"
    job.last_error = error_summary[:1000]
    job.updated_at = utcnow()
    dlq = DeadLetterRecord(
        dlq_id=f"DLQ-{uuid.uuid4().hex[:10].upper()}",
        job_id=job.job_id,
        tenant_id=job.tenant_id,
        case_id=job.case_id,
        job_type=job.job_type,
        attempts=job.attempts,
        error_summary=error_summary[:1000],
        payload_json=dict(job.payload_json or {}),
        created_at=utcnow(),
    )
    db.add(dlq)
    emit_operational_alert(
        db,
        tenant_id=job.tenant_id,
        severity="CRITICAL",
        component="recovery_queue",
        alert_type="RECOVERY_DEAD_LETTERED",
        message=f"Recovery job {job.job_id} ({job.job_type}) exhausted {job.max_attempts} attempts -> DLQ",
        metadata={"job_id": job.job_id, "case_id": job.case_id, "dlq_id": dlq.dlq_id},
    )
    create_incident_with_evidence(
        db,
        tenant_id=job.tenant_id,
        case_id=job.case_id,
        workflow_id=job.workflow_id,
        incident_type="RECOVERY_EXHAUSTED_DLQ",
        severity="P1",
        summary=f"Recovery job {job.job_id} moved to dead-letter queue: {error_summary}",
        evidence_pack={"job_id": job.job_id, "dlq_id": dlq.dlq_id, "operation_id": job.operation_id},
    )
    return dlq


def run_recovery_cycle(db: Session, *, tenant_id: str) -> dict[str, int]:
    """
    Process queued/retry-scheduled persistent recovery jobs bounded by `max_attempts`.
    Reconciles ambiguous external operations cleanly via read-back without blind write retries.
    """
    jobs = (
        db.query(RecoveryJobRecord)
        .filter(
            RecoveryJobRecord.tenant_id == tenant_id,
            RecoveryJobRecord.status.in_(["QUEUED", "RETRY_SCHEDULED"]),
        )
        .order_by(RecoveryJobRecord.created_at.asc())
        .all()
    )
    stats = {"processed": 0, "reconciled": 0, "rescheduled": 0, "dead_lettered": 0}
    now = utcnow()

    for job in jobs:
        stats["processed"] += 1
        job.attempts += 1
        job.status = "RUNNING"
        job.updated_at = now

        if job.job_type == "RECONCILE_UNCERTAIN_OP" and job.operation_id:
            op = (
                db.query(MCPOperationRecord)
                .filter(
                    MCPOperationRecord.tenant_id == tenant_id,
                    MCPOperationRecord.operation_id == job.operation_id,
                )
                .first()
            )
            order_id = str((job.payload_json or {}).get("order_id") or "")
            if op is not None and op.tool_name == "payments_stage_refund_draft" and order_id:
                draft = (
                    db.query(SandboxPaymentRefundDraft)
                    .filter(
                        SandboxPaymentRefundDraft.tenant_id == tenant_id,
                        SandboxPaymentRefundDraft.order_id == order_id,
                    )
                    .first()
                )
                if draft is not None:
                    op.status = "RECONCILED"
                    op.redacted_output_json = {
                        "refund_id": draft.refund_id,
                        "status": draft.status,
                        "reconciled": True,
                    }
                    op.updated_at = now
                    job.status = "RECONCILED"
                    job.last_error = None
                    job.updated_at = now
                    stats["reconciled"] += 1
                    continue
            if op is not None and op.tool_name == "oms_create_replacement_request" and order_id:
                rep = (
                    db.query(SandboxOMSReplacement)
                    .filter(
                        SandboxOMSReplacement.tenant_id == tenant_id,
                        SandboxOMSReplacement.order_id == order_id,
                    )
                    .first()
                )
                if rep is not None:
                    op.status = "RECONCILED"
                    op.redacted_output_json = {
                        "replacement_id": rep.replacement_id,
                        "status": rep.status,
                        "reconciled": True,
                    }
                    op.updated_at = now
                    job.status = "RECONCILED"
                    job.last_error = None
                    job.updated_at = now
                    stats["reconciled"] += 1
                    continue

        err = (
            f"Ambiguous or unconfirmed external record during recovery attempt "
            f"{job.attempts}/{job.max_attempts}"
        )
        if job.attempts >= job.max_attempts:
            _move_to_dlq(db, job, err)
            stats["dead_lettered"] += 1
        else:
            job.status = "RETRY_SCHEDULED"
            job.next_attempt_at = now + timedelta(seconds=2**job.attempts)
            job.last_error = err
            job.updated_at = now
            stats["rescheduled"] += 1

    db.commit()
    return stats


def recover_workflow_from_checkpoint(
    db: Session,
    *,
    tenant_id: str,
    workflow_id: str,
) -> WorkflowRunRecord:
    """Inspect durable LangGraph checkpoint after worker crash/restart and recover workflow visibility."""
    from quorum_api.orchestrator.graph import build_quorum_graph, extract_pending_interrupt

    rec = (
        db.query(WorkflowRunRecord)
        .filter(
            WorkflowRunRecord.tenant_id == tenant_id,
            WorkflowRunRecord.workflow_id == workflow_id,
        )
        .first()
    )
    if rec is None:
        raise HTTPException(status_code=404, detail="Workflow run not found in tenant")

    graph = build_quorum_graph()
    snap = graph.get_state({"configurable": {"thread_id": rec.thread_id}})
    values = dict(getattr(snap, "values", None) or {})
    pending = extract_pending_interrupt(snap)
    if values:
        rec.active_agent = str(values.get("active_agent") or rec.active_agent)
        if pending is not None:
            ptype = pending.get("type")
            rec.status = "AWAITING_APPROVAL" if ptype == "human_approval" else "AWAITING_CUSTOMER"
        elif values.get("final_status") and values["final_status"] != "RUNNING":
            rec.status = str(values["final_status"])
        snap_json = dict(rec.state_snapshot_json or {})
        snap_json["pending_interrupt"] = pending
        snap_json["recovered_from_checkpoint_at"] = utcnow().isoformat()
        rec.state_snapshot_json = snap_json
        rec.version += 1
        rec.updated_at = utcnow()
        emit_operational_alert(
            db,
            tenant_id=tenant_id,
            severity="INFO",
            component="workflow_recovery",
            alert_type="CHECKPOINT_RECOVERED",
            message=f"Recovered workflow {workflow_id} cleanly from durable checkpoint (status={rec.status})",
            metadata={"workflow_id": workflow_id, "status": rec.status},
        )
        db.commit()
        db.refresh(rec)
    return rec
