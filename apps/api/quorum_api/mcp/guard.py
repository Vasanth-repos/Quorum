from __future__ import annotations

import hashlib
import hmac
import time

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import get_db
from quorum_api.security.audit import record_security_event
from quorum_api.security.rbac import Principal, get_current_principal


def mint_gateway_write_proof(*, tenant_id: str, user_id: str, method: str, path: str) -> str:
    """Mint a short-lived HMAC proof showing a write originated inside MCPToolGateway."""
    ts = str(int(time.time()))
    msg = f"{tenant_id}|{user_id}|{method.upper()}|{path}|{ts}".encode("utf-8")
    sig = hmac.new(
        settings.quorum_mcp_gateway_hmac_secret.encode("utf-8"),
        msg,
        hashlib.sha256,
    ).hexdigest()
    return f"{ts}.{sig}"


def verify_gateway_write_proof(
    *, proof: str, tenant_id: str, user_id: str, method: str, path: str, max_age_seconds: int = 60
) -> bool:
    if "." not in proof:
        return False
    ts_str, provided_sig = proof.split(".", 1)
    if not ts_str.isdigit():
        return False
    age = abs(int(time.time()) - int(ts_str))
    if age > max_age_seconds:
        return False
    msg = f"{tenant_id}|{user_id}|{method.upper()}|{path}|{ts_str}".encode("utf-8")
    expected = hmac.new(
        settings.quorum_mcp_gateway_hmac_secret.encode("utf-8"),
        msg,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(provided_sig, expected)


def enforce_enterprise_write_guard(
    request: Request,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> Principal:
    """
    Block direct agent bypass of MCPToolGateway on enterprise write APIs.
    Any caller identifying as an agent (or all callers when quorum_require_mcp_gateway_for_writes=true)
    must carry a valid cryptographic X-MCP-Gateway-Proof header.
    """
    agent_hdr = request.headers.get("X-Quorum-Agent-ID", "").strip()
    is_agent_caller = bool(agent_hdr) or principal.subject.startswith("agent:")
    must_verify_proof = is_agent_caller or settings.quorum_require_mcp_gateway_for_writes

    if not must_verify_proof:
        return principal

    proof = request.headers.get("X-MCP-Gateway-Proof", "").strip()
    if not verify_gateway_write_proof(
        proof=proof,
        tenant_id=principal.tenant_id,
        user_id=principal.user_id,
        method=request.method,
        path=request.url.path,
    ):
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="DIRECT_AGENT_BYPASS_DENIED",
            resource_type="enterprise_write_api",
            resource_id=request.url.path,
            outcome="DENIED",
            metadata={"agent_header": agent_hdr or "none", "method": request.method},
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Direct agent write access denied; enterprise mutations must execute through MCPToolGateway.",
        )
    return principal
