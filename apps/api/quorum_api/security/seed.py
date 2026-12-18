from __future__ import annotations

from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.security.oidc import hash_password
from quorum_api.security_db import TenantMembershipRecord, TenantRecord, UserAccountRecord


def seed_security_directory(db: Session, *, default_password: str = "QuorumDev!2026") -> dict[str, int]:
    """Seed deterministic local development tenants, users, and role memberships."""
    if db.query(TenantRecord).count() > 0:
        return {"tenants": db.query(TenantRecord).count(), "users": db.query(UserAccountRecord).count()}

    tenants = [
        TenantRecord(
            tenant_id=settings.quorum_sandbox_default_tenant, name="Quorum Sandbox Primary", status="ACTIVE"
        ),
        TenantRecord(tenant_id="tenant-beta", name="Quorum Sandbox Beta", status="ACTIVE"),
    ]
    for t in tenants:
        db.add(t)
    db.flush()

    pw_hash = hash_password(default_password)
    users = [
        ("USR-CUST-1001", "sub-cust-1001", "priya.nair@example.invalid", "Priya Nair", "CUST-1001"),
        ("USR-CUST-1002", "sub-cust-1002", "rohan.mehta@example.invalid", "Rohan Mehta", "CUST-1002"),
        ("USR-AGENT-1", "sub-agent-1", "agent1@quorum.local", "Support Agent One", None),
        ("USR-SUP-1", "sub-sup-1", "supervisor1@quorum.local", "Supervisor One", None),
        ("USR-FIN-1", "sub-fin-1", "finance1@quorum.local", "Finance Approver One", None),
        ("USR-FIN-2", "sub-fin-2", "finance2@quorum.local", "Finance Approver Two", None),
        ("USR-ADMIN-1", "sub-admin-1", "admin1@quorum.local", "Tenant Admin One", None),
        ("USR-AUD-1", "sub-aud-1", "auditor1@quorum.local", "Read-Only Auditor One", None),
        ("USR-BETA-1", "sub-beta-1", "beta.admin@quorum.local", "Beta Tenant Admin", None),
    ]
    for uid, sub, email, name, cust_id in users:
        db.add(
            UserAccountRecord(
                user_id=uid,
                subject=sub,
                email=email,
                full_name=name,
                password_hash=pw_hash,
                linked_customer_id=cust_id,
                is_active=True,
            )
        )
    db.flush()

    memberships = [
        (settings.quorum_sandbox_default_tenant, "USR-CUST-1001", "customer"),
        (settings.quorum_sandbox_default_tenant, "USR-CUST-1002", "customer"),
        (settings.quorum_sandbox_default_tenant, "USR-AGENT-1", "support_agent"),
        (settings.quorum_sandbox_default_tenant, "USR-SUP-1", "supervisor"),
        (settings.quorum_sandbox_default_tenant, "USR-FIN-1", "finance_approver"),
        (settings.quorum_sandbox_default_tenant, "USR-FIN-2", "finance_approver"),
        (settings.quorum_sandbox_default_tenant, "USR-ADMIN-1", "tenant_admin"),
        (settings.quorum_sandbox_default_tenant, "USR-AUD-1", "auditor"),
        ("tenant-beta", "USR-BETA-1", "tenant_admin"),
    ]
    for tid, uid, role in memberships:
        db.add(TenantMembershipRecord(tenant_id=tid, user_id=uid, role=role))
    db.commit()
    return {"tenants": len(tenants), "users": len(users)}


DEV_DEMO_ACCOUNT_SPECS: dict[str, tuple[str, str, str, str, str, str | None]] = {
    "customer": (
        "USR-DEMO-CUST",
        "sub-demo-customer",
        "demo.customer@quorum.local",
        "Demo Customer (Priya Nair)",
        "customer",
        "CUST-1001",
    ),
    "supervisor": (
        "USR-DEMO-SUP",
        "sub-demo-supervisor",
        "demo.supervisor@quorum.local",
        "Demo Supervisor",
        "supervisor",
        None,
    ),
    "tenant_admin": (
        "USR-DEMO-ADMIN",
        "sub-demo-admin",
        "demo.admin@quorum.local",
        "Demo Admin",
        "tenant_admin",
        None,
    ),
}


def seed_dev_demo_accounts(
    db: Session,
    *,
    tenant_id: str | None = None,
    default_password: str = "QuorumDev!2026",
) -> dict[str, int]:
    """Seed separate development-only demo accounts for Customer, Supervisor, and Admin."""
    if settings.quorum_env.lower().strip() != "development" or not settings.quorum_sandbox_enabled:
        return {"seeded": 0}

    tid = tenant_id or settings.quorum_sandbox_default_tenant
    tenant = db.query(TenantRecord).filter(TenantRecord.tenant_id == tid).first()
    if tenant is None or tenant.status != "ACTIVE":
        return {"seeded": 0}

    pw_hash = hash_password(default_password)
    created = 0
    for uid, sub, email, full_name, role, cust_id in DEV_DEMO_ACCOUNT_SPECS.values():
        user = db.query(UserAccountRecord).filter(UserAccountRecord.user_id == uid).first()
        if user is None:
            user = UserAccountRecord(
                user_id=uid,
                subject=sub,
                email=email,
                full_name=full_name,
                password_hash=pw_hash,
                linked_customer_id=cust_id,
                is_active=True,
            )
            db.add(user)
            db.flush()
            created += 1

        membership = (
            db.query(TenantMembershipRecord)
            .filter(
                TenantMembershipRecord.tenant_id == tid,
                TenantMembershipRecord.user_id == uid,
            )
            .first()
        )
        if membership is None:
            db.add(TenantMembershipRecord(tenant_id=tid, user_id=uid, role=role))
            db.flush()
            created += 1

    if created > 0:
        db.commit()
    return {"seeded": created}
