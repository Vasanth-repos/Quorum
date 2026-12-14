from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from typing import Callable

from fastapi import Depends, HTTPException, Request, status
from quorum_contracts import QuorumRole
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import get_db, utcnow
from quorum_api.security.audit import record_security_event
from quorum_api.security.oidc import verify_oidc_jwt
from quorum_api.security_db import TenantMembershipRecord, TenantRecord, UserAccountRecord, UserSessionRecord

ROLE_PERMISSIONS: dict[QuorumRole, frozenset[str]] = {
    "customer": frozenset(
        {
            "crm:read_own",
            "oms:read_own",
            "billing:read_own",
            "carrier:read_own",
            "ticketing:read_own",
            "ticketing:write_own",
            "otp:challenge",
            "attachments:upload",
            "kb:read_public",
            "mcp:read",
            "mcp:invoke_own",
        }
    ),
    "support_agent": frozenset(
        {
            "crm:read_minimal",
            "oms:read",
            "oms:write_address",
            "oms:write_replacement",
            "billing:read",
            "carrier:read",
            "carrier:write_event",
            "ticketing:read",
            "ticketing:write",
            "payments:read_eligibility",
            "payments:stage_draft",
            "otp:challenge",
            "attachments:upload",
            "attachments:read",
            "kb:read",
            "retrieval:run",
            "policy:evaluate",
            "approvals:create",
            "approvals:read",
            "approvals:execute",
            "mcp:read",
            "mcp:invoke",
        }
    ),
    "supervisor": frozenset(
        {
            "crm:read_full",
            "crm:write_status",
            "oms:read",
            "oms:write_address",
            "oms:write_replacement",
            "billing:read",
            "billing:write_status",
            "carrier:read",
            "carrier:write_event",
            "ticketing:read",
            "ticketing:write",
            "payments:read_eligibility",
            "payments:stage_draft",
            "approvals:create",
            "approvals:read",
            "approvals:decide",
            "approvals:execute",
            "audit:read",
            "otp:challenge",
            "attachments:upload",
            "attachments:read",
            "kb:read",
            "kb:write",
            "kb:admin",
            "retrieval:run",
            "policy:evaluate",
            "mcp:read",
            "mcp:invoke",
        }
    ),
    "finance_approver": frozenset(
        {
            "crm:read_minimal",
            "oms:read",
            "billing:read",
            "billing:write_status",
            "payments:read_eligibility",
            "payments:stage_draft",
            "payments:approve_draft",
            "approvals:read",
            "approvals:decide",
            "approvals:execute",
            "audit:read",
            "kb:read",
            "retrieval:run",
            "policy:evaluate",
            "mcp:read",
            "mcp:invoke",
        }
    ),
    "tenant_admin": frozenset(
        {
            "crm:read_full",
            "crm:write_status",
            "oms:read",
            "oms:write_address",
            "oms:write_replacement",
            "billing:read",
            "billing:write_status",
            "carrier:read",
            "carrier:write_event",
            "ticketing:read",
            "ticketing:write",
            "payments:read_eligibility",
            "payments:stage_draft",
            "payments:approve_draft",
            "approvals:create",
            "approvals:read",
            "approvals:decide",
            "approvals:execute",
            "audit:read",
            "tenants:manage",
            "users:manage",
            "attachments:upload",
            "attachments:read",
            "sandbox:seed",
            "kb:read",
            "kb:write",
            "kb:admin",
            "retrieval:run",
            "policy:evaluate",
            "mcp:read",
            "mcp:invoke",
        }
    ),
    "auditor": frozenset(
        {
            "crm:read_minimal",
            "oms:read",
            "billing:read",
            "carrier:read",
            "ticketing:read",
            "payments:read_eligibility",
            "approvals:read",
            "audit:read",
            "attachments:read",
            "kb:read",
            "retrieval:run",
            "mcp:read",
        }
    ),
}

UNSAFE_HTTP_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def hash_csrf_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Principal:
    user_id: str
    subject: str
    tenant_id: str
    role: QuorumRole
    email: str
    customer_id: str | None
    permissions: frozenset[str]
    auth_method: str  # bearer | cookie


def _deny_and_audit(
    db: Session,
    *,
    tenant_id: str,
    event_type: str,
    resource_type: str,
    resource_id: str | None,
    detail: str,
    status_code: int,
    actor_user_id: str | None = None,
    actor_role: str | None = None,
) -> None:
    record_security_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        event_type=event_type,
        resource_type=resource_type,
        resource_id=resource_id,
        outcome="DENIED",
        metadata={"reason": detail},
    )
    db.commit()
    raise HTTPException(status_code=status_code, detail=detail)


def get_current_principal(
    request: Request,
    db: Session = Depends(get_db),
) -> Principal:
    """Authenticate caller strictly via Bearer OIDC JWT or secure session cookie + CSRF."""
    auth_header = request.headers.get("Authorization", "").strip()
    cookie_token = request.cookies.get(settings.quorum_session_cookie_name, "").strip()

    if auth_header:
        if not auth_header.lower().startswith("bearer "):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Expected Bearer token")
        raw_token = auth_header[7:].strip()
        auth_method = "bearer"
    elif cookie_token:
        raw_token = cookie_token
        auth_method = "cookie"
    else:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")

    claims = verify_oidc_jwt(raw_token)
    subject = str(claims.get("sub") or "")
    token_tenant_id = str(claims.get("tenant_id") or "")
    session_id = str(claims.get("sid") or "")

    user = db.query(UserAccountRecord).filter(UserAccountRecord.subject == subject).first()
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Inactive or unknown user account"
        )

    if session_id:
        sess = (
            db.query(UserSessionRecord)
            .filter(UserSessionRecord.session_id == session_id, UserSessionRecord.user_id == user.user_id)
            .first()
        )
        if not sess or sess.revoked:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session revoked or invalid")
        exp = sess.expires_at
        now = utcnow()
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=now.tzinfo)
        if exp < now:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired")

        if auth_method == "cookie" and request.method.upper() in UNSAFE_HTTP_METHODS:
            csrf_hdr = request.headers.get("X-CSRF-Token", "").strip()
            if not csrf_hdr or not hmac.compare_digest(hash_csrf_token(csrf_hdr), sess.csrf_token_hash):
                _deny_and_audit(
                    db,
                    tenant_id=token_tenant_id or settings.quorum_sandbox_default_tenant,
                    event_type="ACCESS_DENIED",
                    resource_type="session_csrf",
                    resource_id=request.url.path,
                    detail="CSRF token validation failed",
                    status_code=status.HTTP_403_FORBIDDEN,
                    actor_user_id=user.user_id,
                )

    requested_tenant = (
        request.headers.get("X-Tenant-ID") or request.query_params.get("tenant_id") or token_tenant_id
    ).strip()
    if not requested_tenant:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tenant context required")

    if token_tenant_id and requested_tenant != token_tenant_id:
        _deny_and_audit(
            db,
            tenant_id=token_tenant_id,
            event_type="ACCESS_DENIED",
            resource_type="tenant_boundary",
            resource_id=requested_tenant,
            detail="Cross-tenant access denied",
            status_code=status.HTTP_403_FORBIDDEN,
            actor_user_id=user.user_id,
        )

    tenant = db.query(TenantRecord).filter(TenantRecord.tenant_id == requested_tenant).first()
    if not tenant or tenant.status != "ACTIVE":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tenant is missing or suspended")

    membership = (
        db.query(TenantMembershipRecord)
        .filter(
            TenantMembershipRecord.tenant_id == requested_tenant,
            TenantMembershipRecord.user_id == user.user_id,
        )
        .first()
    )
    if not membership:
        _deny_and_audit(
            db,
            tenant_id=requested_tenant,
            event_type="ACCESS_DENIED",
            resource_type="tenant_membership",
            resource_id=requested_tenant,
            detail="User is not a member of the requested tenant",
            status_code=status.HTTP_403_FORBIDDEN,
            actor_user_id=user.user_id,
        )

    assert membership is not None
    role: QuorumRole = membership.role  # type: ignore[assignment]
    perms = ROLE_PERMISSIONS[role]
    return Principal(
        user_id=user.user_id,
        subject=user.subject,
        tenant_id=requested_tenant,
        role=role,
        email=user.email,
        customer_id=user.linked_customer_id,
        permissions=perms,
        auth_method=auth_method,
    )


def require_permission(permission: str) -> Callable[[Principal, Session], Principal]:
    def _dep(
        principal: Principal = Depends(get_current_principal),
        db: Session = Depends(get_db),
    ) -> Principal:
        if permission not in principal.permissions:
            _deny_and_audit(
                db,
                tenant_id=principal.tenant_id,
                event_type="ACCESS_DENIED",
                resource_type="permission",
                resource_id=permission,
                detail=f"Role '{principal.role}' lacks required permission '{permission}'",
                status_code=status.HTTP_403_FORBIDDEN,
                actor_user_id=principal.user_id,
                actor_role=principal.role,
            )
        return principal

    return _dep


def require_any_permission(*permissions: str) -> Callable[[Principal, Session], Principal]:
    def _dep(
        principal: Principal = Depends(get_current_principal),
        db: Session = Depends(get_db),
    ) -> Principal:
        if not any(p in principal.permissions for p in permissions):
            _deny_and_audit(
                db,
                tenant_id=principal.tenant_id,
                event_type="ACCESS_DENIED",
                resource_type="permission",
                resource_id=",".join(permissions),
                detail=f"Role '{principal.role}' lacks any of permissions: {', '.join(permissions)}",
                status_code=status.HTTP_403_FORBIDDEN,
                actor_user_id=principal.user_id,
                actor_role=principal.role,
            )
        return principal

    return _dep
