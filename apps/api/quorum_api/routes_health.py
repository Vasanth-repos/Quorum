from __future__ import annotations

from fastapi import APIRouter, Response, status
from quorum_contracts import LivenessResponse, ReadinessResponse

from quorum_api.config import settings
from quorum_api.dependencies import (
    check_database_health,
    check_redis_health,
    check_s3_health,
    check_worker_health,
    run_dependency_probes,
)
from quorum_api.worker_client import get_celery_client

router = APIRouter(tags=["health"])


@router.get("/health", response_model=ReadinessResponse)
def health_summary(response: Response) -> ReadinessResponse:
    return readiness(response)


@router.get("/health/live", response_model=LivenessResponse)
def liveness() -> LivenessResponse:
    return LivenessResponse(
        status="alive",
        service=settings.quorum_service_name,
        version=settings.quorum_version,
    )


@router.get("/health/ready", response_model=ReadinessResponse)
def readiness(response: Response) -> ReadinessResponse:
    deps = run_dependency_probes(
        [
            check_database_health,
            check_redis_health,
            check_s3_health,
            lambda: check_worker_health(get_celery_client()),
        ]
    )
    all_up = all(d.status == "up" for d in deps)
    if not all_up:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(
        status="ready" if all_up else "not_ready",
        service=settings.quorum_service_name,
        version=settings.quorum_version,
        dependencies=deps,
    )
