from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from quorum_contracts import CRMCustomerOut, CRMCustomerStatusUpdate, MinimalCustomerView, PaginatedResponse
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from quorum_api.db import get_db, utcnow
from quorum_api.mcp.guard import enforce_enterprise_write_guard
from quorum_api.sandbox_common import (
    canonical_request_hash,
    ensure_sandbox_enabled,
    lookup_idempotent_response,
    require_idempotency_key,
    save_idempotent_response,
)
from quorum_api.sandbox_db import SandboxCRMCustomer
from quorum_api.security.audit import record_security_event
from quorum_api.security.pii import mask_email, mask_phone
from quorum_api.security.rbac import Principal, require_any_permission, require_permission

router = APIRouter(
    prefix="/api/v1/sandbox/crm",
    tags=["sandbox-crm"],
    dependencies=[Depends(ensure_sandbox_enabled)],
)

VALID_ACCOUNT_TRANSITIONS: dict[str, set[str]] = {
    "ACTIVE": {"SUSPENDED", "LOCKED", "CLOSED"},
    "SUSPENDED": {"ACTIVE", "LOCKED", "CLOSED"},
    "LOCKED": {"ACTIVE", "CLOSED"},
    "CLOSED": set(),
}


def _to_out(row: SandboxCRMCustomer) -> CRMCustomerOut:
    return CRMCustomerOut(
        customer_id=row.customer_id,
        tenant_id=row.tenant_id,
        full_name=row.full_name,
        email=row.email,
        phone=row.phone,
        account_status=row.account_status,  # type: ignore[arg-type]
        tier=row.tier,
        verified_contacts=row.verified_contacts,
        identity_refs=row.identity_refs,
        version=row.version,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_minimal(row: SandboxCRMCustomer) -> MinimalCustomerView:
    verified = row.verified_contacts or {}
    return MinimalCustomerView(
        customer_id=row.customer_id,
        tenant_id=row.tenant_id,
        account_status=row.account_status,
        tier=row.tier,
        email_masked=mask_email(row.email),
        phone_masked=mask_phone(row.phone),
        email_verified=bool(verified.get("email_verified")),
        phone_verified=bool(verified.get("phone_verified")),
    )


@router.get("/customers", response_model=PaginatedResponse[CRMCustomerOut | MinimalCustomerView])
def list_customers(
    email: str | None = Query(default=None),
    phone: str | None = Query(default=None),
    account_status: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(
        require_any_permission("crm:read_full", "crm:read_minimal", "crm:read_own")
    ),
    db: Session = Depends(get_db),
) -> PaginatedResponse[CRMCustomerOut | MinimalCustomerView]:
    q = db.query(SandboxCRMCustomer).filter(SandboxCRMCustomer.tenant_id == principal.tenant_id)
    if principal.role == "customer":
        q = q.filter(SandboxCRMCustomer.customer_id == (principal.customer_id or "__none__"))
    if email:
        q = q.filter(SandboxCRMCustomer.email == email.lower().strip())
    if phone:
        q = q.filter(SandboxCRMCustomer.phone == phone.strip())
    if account_status:
        q = q.filter(SandboxCRMCustomer.account_status == account_status.upper().strip())
    total = q.count()
    rows = q.order_by(SandboxCRMCustomer.customer_id.asc()).offset(offset).limit(limit).all()

    full_access = principal.role == "customer" or "crm:read_full" in principal.permissions
    items: list[CRMCustomerOut | MinimalCustomerView] = [
        _to_out(r) if full_access else _to_minimal(r) for r in rows
    ]
    return PaginatedResponse[CRMCustomerOut | MinimalCustomerView](
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/customers/{customer_id}", response_model=CRMCustomerOut | MinimalCustomerView)
def get_customer(
    customer_id: str,
    principal: Principal = Depends(
        require_any_permission("crm:read_full", "crm:read_minimal", "crm:read_own")
    ),
    db: Session = Depends(get_db),
) -> CRMCustomerOut | MinimalCustomerView:
    if principal.role == "customer" and principal.customer_id != customer_id:
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="ACCESS_DENIED",
            resource_type="crm_customer",
            resource_id=customer_id,
            outcome="DENIED",
            metadata={"reason": "Customer cannot access another customer's CRM record"},
        )
        db.commit()
        raise HTTPException(status_code=403, detail="Cannot access another customer's CRM record")

    row = (
        db.query(SandboxCRMCustomer)
        .filter(
            SandboxCRMCustomer.tenant_id == principal.tenant_id,
            SandboxCRMCustomer.customer_id == customer_id,
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail=f"Customer '{customer_id}' not found")
    full_access = principal.role == "customer" or "crm:read_full" in principal.permissions
    return _to_out(row) if full_access else _to_minimal(row)


@router.patch(
    "/customers/{customer_id}/status",
    response_model=CRMCustomerOut,
    dependencies=[Depends(enforce_enterprise_write_guard)],
)
def update_customer_status(
    customer_id: str,
    body: CRMCustomerStatusUpdate,
    request: Request,
    principal: Principal = Depends(require_permission("crm:write_status")),
    idempotency_key: str = Depends(require_idempotency_key),
    db: Session = Depends(get_db),
) -> CRMCustomerOut | JSONResponse:
    tenant_id = principal.tenant_id
    req_hash = canonical_request_hash(body.model_dump(mode="json"))
    cached = lookup_idempotent_response(
        db,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        method=request.method,
        path=request.url.path,
        request_hash=req_hash,
    )
    if cached is not None:
        return cached

    row = (
        db.query(SandboxCRMCustomer)
        .filter(
            SandboxCRMCustomer.tenant_id == tenant_id,
            SandboxCRMCustomer.customer_id == customer_id,
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail=f"Customer '{customer_id}' not found")

    if row.account_status == body.account_status:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Customer account is already in status '{row.account_status}'.",
        )
    allowed = VALID_ACCOUNT_TRANSITIONS.get(row.account_status, set())
    if body.account_status not in allowed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invalid account transition '{row.account_status}' -> '{body.account_status}'.",
        )

    res = db.execute(
        update(SandboxCRMCustomer)
        .where(
            SandboxCRMCustomer.tenant_id == tenant_id,
            SandboxCRMCustomer.customer_id == customer_id,
            SandboxCRMCustomer.version == body.expected_version,
        )
        .values(
            account_status=body.account_status,
            version=body.expected_version + 1,
            updated_at=utcnow(),
        )
    )
    if res.rowcount == 0:  # type: ignore[attr-defined]
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Optimistic concurrency conflict on customer record.",
        )

    db.expire_all()
    updated = (
        db.query(SandboxCRMCustomer)
        .filter(
            SandboxCRMCustomer.tenant_id == tenant_id,
            SandboxCRMCustomer.customer_id == customer_id,
        )
        .one()
    )
    out = _to_out(updated)
    save_idempotent_response(
        db,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        method=request.method,
        path=request.url.path,
        request_hash=req_hash,
        status_code=200,
        response_json=out.model_dump(mode="json"),
    )
    record_security_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="PRIVILEGED_ACTION",
        resource_type="crm_customer",
        resource_id=customer_id,
        outcome="ALLOWED",
        metadata={"new_status": body.account_status},
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        replay = lookup_idempotent_response(
            db,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            method=request.method,
            path=request.url.path,
            request_hash=req_hash,
        )
        if replay is not None:
            return replay
        raise HTTPException(status_code=409, detail="Concurrent update conflict") from exc
    return out
