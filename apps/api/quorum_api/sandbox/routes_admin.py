from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from quorum_api.db import get_db
from quorum_api.sandbox_common import ensure_sandbox_enabled
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security.audit import record_security_event
from quorum_api.security.rbac import Principal, require_permission

router = APIRouter(
    prefix="/api/v1/sandbox/admin",
    tags=["sandbox-admin"],
    dependencies=[Depends(ensure_sandbox_enabled)],
)


@router.post("/seed")
def trigger_sandbox_seed(
    principal: Principal = Depends(require_permission("sandbox:seed")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    res = seed_sandbox_data(db, tenant_id=principal.tenant_id)
    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="PRIVILEGED_ACTION",
        resource_type="sandbox_seed",
        resource_id=principal.tenant_id,
        outcome="ALLOWED",
        metadata={"seeded": res.get("seeded")},
    )
    db.commit()
    return res
