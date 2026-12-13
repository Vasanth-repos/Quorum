from __future__ import annotations

import uuid
from typing import Any, Literal

from sqlalchemy.orm import Session

from quorum_api.db import utcnow
from quorum_api.logging import correlation_id_var, request_id_var
from quorum_api.security.pii import redact_pii_dict
from quorum_api.security_db import SecurityAuditEventRecord


def record_security_event(
    db: Session,
    *,
    tenant_id: str,
    event_type: str,
    resource_type: str,
    outcome: Literal["ALLOWED", "DENIED", "ESCALATED"],
    actor_user_id: str | None = None,
    actor_role: str | None = None,
    resource_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> SecurityAuditEventRecord:
    """Persist a PII-scrubbed security audit event linked to correlation and request IDs."""
    safe_meta = redact_pii_dict(metadata or {})
    rec = SecurityAuditEventRecord(
        event_id=f"SEC-{uuid.uuid4().hex[:10].upper()}",
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        event_type=event_type,
        resource_type=resource_type,
        resource_id=resource_id,
        outcome=outcome,
        correlation_id=correlation_id_var.get("-"),
        request_id=request_id_var.get("-"),
        metadata_json=safe_meta,
        created_at=utcnow(),
    )
    db.add(rec)
    db.flush()
    return rec
