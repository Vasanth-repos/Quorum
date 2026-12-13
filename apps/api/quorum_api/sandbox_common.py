from __future__ import annotations

import hashlib
import json
from typing import Any

from fastapi import Header, HTTPException, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.sandbox_db import SandboxIdempotencyRecord


def ensure_sandbox_enabled() -> None:
    if settings.quorum_env.lower().strip() == "production" or not settings.quorum_sandbox_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Enterprise sandbox APIs are disabled in production environments.",
        )


def resolve_tenant_id(tenant_id: str | None = Query(default=None, min_length=2, max_length=64)) -> str:
    return (tenant_id or settings.quorum_sandbox_default_tenant).strip()


def require_idempotency_key(
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> str:
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header is required for sandbox write operations.",
        )
    return idempotency_key.strip()


def canonical_request_hash(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def lookup_idempotent_response(
    db: Session,
    *,
    tenant_id: str,
    idempotency_key: str,
    method: str,
    path: str,
    request_hash: str,
) -> JSONResponse | None:
    rec = (
        db.query(SandboxIdempotencyRecord)
        .filter(
            SandboxIdempotencyRecord.tenant_id == tenant_id,
            SandboxIdempotencyRecord.idempotency_key == idempotency_key,
            SandboxIdempotencyRecord.method == method,
            SandboxIdempotencyRecord.path == path,
        )
        .first()
    )
    if not rec:
        return None
    if rec.request_hash != request_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency-Key already used with a different request payload.",
        )
    return JSONResponse(status_code=rec.status_code, content=rec.response_json)


def save_idempotent_response(
    db: Session,
    *,
    tenant_id: str,
    idempotency_key: str,
    method: str,
    path: str,
    request_hash: str,
    status_code: int,
    response_json: dict[str, Any],
) -> None:
    db.add(
        SandboxIdempotencyRecord(
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            method=method,
            path=path,
            request_hash=request_hash,
            status_code=status_code,
            response_json=response_json,
        )
    )
