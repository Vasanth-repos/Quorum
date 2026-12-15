from __future__ import annotations

import platform
import sys
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from quorum_contracts import (
    DependencyHealth,
    SystemInfoResponse,
    WorkerJobCreateRequest,
    WorkerJobStatusResponse,
)
from sqlalchemy.orm import Session

from policies.loader import load_policy_pack
from quorum_api.config import settings
from quorum_api.db import SystemEventRecord, WorkerJobRecord, get_db, utcnow
from quorum_api.dependencies import (
    check_database_health,
    check_redis_health,
    check_s3_health,
    check_worker_health,
    run_dependency_probes,
)
from quorum_api.logging import correlation_id_var
from quorum_api.security.rbac import Principal, require_any_permission
from quorum_api.worker_client import get_celery_client

router = APIRouter(prefix="/api/v1", tags=["v1"])


@router.get("/system/info", response_model=SystemInfoResponse)
def system_info() -> SystemInfoResponse:
    return SystemInfoResponse(
        service=settings.quorum_service_name,
        version=settings.quorum_version,
        environment=settings.quorum_env,
        api_prefix="/api/v1",
        python_version=sys.version.split()[0],
        platform=platform.platform(),
    )


@router.get("/system/dependencies", response_model=list[DependencyHealth])
def system_dependencies() -> list[DependencyHealth]:
    return run_dependency_probes(
        [
            check_database_health,
            check_redis_health,
            check_s3_health,
            lambda: check_worker_health(get_celery_client()),
        ]
    )


@router.get("/system/policies")
def system_policies_meta() -> dict[str, Any]:
    pack = load_policy_pack(settings.quorum_policy_pack_path)
    return {
        "policy_pack": pack.policy_pack,
        "version": pack.version,
        "rule_count": len(pack.rules),
        "rule_ids": [r.id for r in pack.rules],
    }


@router.post("/system/worker-jobs", response_model=WorkerJobStatusResponse, status_code=202)
def enqueue_worker_test_job(
    body: WorkerJobCreateRequest,
    request: Request,
    _principal: Principal = Depends(require_any_permission("ticketing:write", "tenants:manage")),
    db: Session = Depends(get_db),
) -> WorkerJobStatusResponse:
    """Enqueue an infrastructure connectivity test job to Celery without business logic."""
    job_id = f"JOB-{uuid.uuid4().hex[:10].upper()}"
    correlation_id = getattr(request.state, "correlation_id", None) or correlation_id_var.get("-")
    now = utcnow()

    record = WorkerJobRecord(
        job_id=job_id,
        task_id="pending",
        job_type=body.job_type,
        status="QUEUED",
        correlation_id=correlation_id,
        payload_json=body.payload,
        created_at=now,
        updated_at=now,
    )
    db.add(record)
    db.add(
        SystemEventRecord(
            event_id=f"EVT-{uuid.uuid4().hex[:10].upper()}",
            event_type="worker_job_enqueued",
            source=settings.quorum_service_name,
            correlation_id=correlation_id,
            payload_json={"job_id": job_id, "job_type": body.job_type},
            created_at=now,
        )
    )
    db.commit()

    celery_app = get_celery_client()
    if settings.quorum_celery_always_eager:
        from quorum_worker.celery_app import execute_test_job

        async_res = execute_test_job.apply_async(
            kwargs={
                "job_id": job_id,
                "job_type": body.job_type,
                "payload": body.payload,
                "correlation_id": correlation_id,
            },
            headers={"correlation_id": correlation_id},
        )
    else:
        async_res = celery_app.send_task(
            "quorum.worker.execute_test_job",
            kwargs={
                "job_id": job_id,
                "job_type": body.job_type,
                "payload": body.payload,
                "correlation_id": correlation_id,
            },
            headers={"correlation_id": correlation_id},
        )
    record.task_id = str(async_res.id)
    if settings.quorum_celery_always_eager and async_res.successful():
        record.status = "SUCCEEDED"
        record.result_json = async_res.result
    db.commit()
    db.refresh(record)

    return WorkerJobStatusResponse(
        job_id=record.job_id,
        task_id=record.task_id,
        job_type=record.job_type,
        status=record.status,  # type: ignore[arg-type]
        correlation_id=record.correlation_id,
        result=record.result_json,
        error=record.error,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


@router.get("/system/worker-jobs/{job_id}", response_model=WorkerJobStatusResponse)
def get_worker_test_job(
    job_id: str,
    _principal: Principal = Depends(require_any_permission("ticketing:read", "audit:read")),
    db: Session = Depends(get_db),
) -> WorkerJobStatusResponse:
    record = db.query(WorkerJobRecord).filter(WorkerJobRecord.job_id == job_id).first()
    if not record:
        raise HTTPException(status_code=404, detail=f"Worker job '{job_id}' not found")

    if record.status in ("QUEUED", "RUNNING") and record.task_id != "pending":
        res = get_celery_client().AsyncResult(record.task_id)
        if res.ready():
            if res.successful():
                record.status = "SUCCEEDED"
                record.result_json = res.result
            else:
                record.status = "FAILED"
                record.error = str(res.result)
            record.updated_at = utcnow()
            db.commit()
            db.refresh(record)

    return WorkerJobStatusResponse(
        job_id=record.job_id,
        task_id=record.task_id,
        job_type=record.job_type,
        status=record.status,  # type: ignore[arg-type]
        correlation_id=record.correlation_id,
        result=record.result_json,
        error=record.error,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )
