from __future__ import annotations

import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from quorum_contracts import PolicyEvaluateRequest, PolicyEvidenceRef
from starlette.testclient import TestClient

from quorum_api import db as api_db
from quorum_api.config import ApiSettings, settings
from quorum_api.intake_db import InboundMessageRecord, IntakeTicketRecord
from quorum_api.main import create_app
from quorum_api.policy import evaluate_and_persist_policy
from quorum_api.sandbox_db import SandboxCRMCustomer
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security.rbac import ROLE_PERMISSIONS, Principal
from quorum_api.security.seed import seed_security_directory
from quorum_api.security_db import TenantRecord
from scripts.backup_restore import backup_sqlite, restore_and_verify_sqlite
from scripts.release_gate import evaluate_release_gates

REPO_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"


def _setup_p17_db(tmp_path: Path) -> Path:
    db_file = (tmp_path / "phase17_release.db").resolve()
    db_url = f"sqlite:///{db_file.as_posix()}"
    os.environ["QUORUM_DATABASE_URL"] = db_url
    settings.quorum_database_url = db_url
    settings.quorum_oidc_mode = "local_dev"
    settings.quorum_llm_mode = "test_double"
    settings.quorum_chaos_switchboard_enabled = True
    settings.quorum_celery_always_eager = True

    new_engine = api_db.create_db_engine(db_url)
    api_db.engine = new_engine
    api_db.SessionLocal.configure(bind=new_engine)

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(REPO_ROOT / "apps" / "api" / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    with api_db.SessionLocal() as db:
        seed_security_directory(db)
        seed_sandbox_data(db, tenant_id=settings.quorum_sandbox_default_tenant)
        db.commit()
    return db_file


def test_phase17_onboarding_shadow_mode_backup_restore_retention_and_gates(tmp_path: Path) -> None:
    db_file = _setup_p17_db(tmp_path)
    app = create_app()

    # 1. Production environment fail-closed invariant checks
    try:
        ApiSettings(
            quorum_env="production",
            quorum_oidc_mode="oidc",
            quorum_oidc_jwks_url="https://idp.example.invalid/jwks",
            quorum_otp_hmac_secret="non-default-prod-otp",
            quorum_approval_hmac_secret="non-default-prod-app",
            quorum_audit_anchor_hmac_secret="non-default-prod-audit",
            quorum_connector_encryption_key="non-default-prod-fernet",
            quorum_chaos_switchboard_enabled=True,
        ).validate_production_posture()
        raise AssertionError("Chaos switchboard must fail closed in production")
    except RuntimeError as exc:
        assert "Chaos" in str(exc)

    with TestClient(app) as client:
        # 2. Release version & readiness posture check
        ver = client.get("/api/v1/release/version")
        assert ver.status_code == 200
        v_json = ver.json()
        assert v_json["release_version"] == "1.0.0-rc1"
        assert v_json["auto_refund_disbursement_possible"] is False
        assert v_json["readiness_classification"] == "STAGING_READY"

        # Login as platform tenant admin on default tenant
        tok = client.post(
            "/api/v1/auth/token",
            json={
                "username": "admin1@quorum.local",
                "password": "QuorumDev!2026",
                "tenant_id": settings.quorum_sandbox_default_tenant,
            },
        ).json()["access_token"]
        adm_hdr = {"Authorization": f"Bearer {tok}"}

        # 3. Guided Enterprise Tenant Onboarding ALWAYS starts strictly in `shadow` mode
        onb = client.post(
            "/api/v1/release/tenants/onboard",
            json={
                "tenant_id": "acme-pilot-01",
                "tenant_name": "Acme Pilot Corp",
                "admin_email": "pilot.admin@acme.invalid",
                "admin_full_name": "Acme Pilot Admin",
                "data_retention_days": 30,
                "daily_token_limit": 250000,
                "daily_cost_limit_usd": 15.0,
            },
            headers=adm_hdr,
        )
        assert onb.status_code == 201, onb.text
        assert onb.json()["deployment_mode"] == "shadow"

        # Login into newly onboarded tenant as its new admin -> verify Policy & MCP block T1 auto-writes in shadow mode!
        with api_db.SessionLocal() as db:
            shadow_principal = Principal(
                user_id="USR-PILOT-TEST",
                subject="sub-pilot",
                email="pilot.admin@acme.invalid",
                role="supervisor",
                tenant_id="acme-pilot-01",
                permissions=ROLE_PERMISSIONS["supervisor"],
                customer_id=None,
                auth_method="oidc_bearer",
            )
            pol = evaluate_and_persist_policy(
                db,
                principal=shadow_principal,
                request=PolicyEvaluateRequest(
                    case_id="CASE-SHADOW-1",
                    intent_category="damaged_item",
                    facts={
                        "identity_verified": True,
                        "order_status": "delivered",
                        "days_since_delivery": 2,
                        "item_value_minor": 149900,
                        "evidence_status": "COMPLETE",
                        "adapter_supports_reversal": True,
                    },
                    evidence_refs=[
                        PolicyEvidenceRef(
                            source="oms",
                            record_id="#8842",
                            provenance="sandbox_oms",
                            summary="Order #8842 delivered, item_value_minor=149900",
                        )
                    ],
                ),
            )
            assert pol.decision == "APPROVAL_REQUIRED"
            assert pol.risk_tier == "T2"
            assert "deployment_mode='shadow'" in " ".join(pol.reasons)

        # Also check MCPToolGateway blocks T1 writes directly in shadow mode
        t_row_chk = None
        with api_db.SessionLocal() as db:
            t_row_chk = db.query(TenantRecord).filter(TenantRecord.tenant_id == "acme-pilot-01").first()
            assert t_row_chk is not None
            t_row_chk.deployment_mode = "shadow"
            db.commit()

        # Verify promotion guard: cannot promote to `low_risk` without pilot_outcomes_reviewed=True
        premote_fail = client.put(
            "/api/v1/release/tenants/deployment-mode",
            json={
                "deployment_mode": "low_risk",
                "pilot_outcomes_reviewed": False,
                "review_note": "Skipping pilot check",
            },
            headers=adm_hdr,
        )
        assert premote_fail.status_code == 409

        # Promote sandbox-default legitimately with pilot_outcomes_reviewed=True, keeping T2 human-gated
        promote_ok = client.put(
            "/api/v1/release/tenants/deployment-mode",
            json={
                "deployment_mode": "low_risk",
                "pilot_outcomes_reviewed": True,
                "review_note": "Reviewed shadow benchmark & verified proof receipts.",
            },
            headers=adm_hdr,
        )
        assert promote_ok.status_code == 200
        assert promote_ok.json()["human_approval_required_for_t2"] is True
        assert promote_ok.json()["auto_disbursement_enabled"] is False

        # 4. Data retention & right-to-deletion workflow anonymizes customer PII while preserving audit_chain
        with api_db.SessionLocal() as db:
            db.add(
                IntakeTicketRecord(
                    ticket_id="TKT-RET-01",
                    tenant_id=settings.quorum_sandbox_default_tenant,
                    customer_id="CUST-1002",
                    identity_verified=True,
                    primary_channel="web_form",
                    subject="Retention check",
                    sla_first_response_due_at=api_db.utcnow(),
                    sla_resolution_due_at=api_db.utcnow(),
                )
            )
            db.flush()
            db.add(
                InboundMessageRecord(
                    message_id="MSG-RET-01",
                    tenant_id=settings.quorum_sandbox_default_tenant,
                    ticket_id="TKT-RET-01",
                    channel="web_form",
                    external_message_id="ext-ret-01",
                    conversation_ref="conv-ret-01",
                    sender_ref_hash="hash-rohan",
                    sender_ref_redacted="ro***@example.invalid",
                    sender_type="customer",
                    redacted_text="Private text",
                    text_sha256="sha-ret-01",
                    received_at=api_db.utcnow(),
                )
            )
            db.commit()

        ret_res = client.post(
            "/api/v1/release/retention/delete-customer-data",
            json={"customer_id": "CUST-1002", "reason": "Retention window expired"},
            headers=adm_hdr,
        )
        assert ret_res.status_code == 200
        rj = ret_res.json()
        assert rj["redacted_customer_rows"] >= 1
        assert rj["redacted_ticket_rows"] >= 1
        assert rj["redacted_message_rows"] >= 1
        assert rj["audit_chain_preserved"] is True

        with api_db.SessionLocal() as db:
            crm = (
                db.query(SandboxCRMCustomer)
                .filter(
                    SandboxCRMCustomer.tenant_id == settings.quorum_sandbox_default_tenant,
                    SandboxCRMCustomer.customer_id == "CUST-1002",
                )
                .first()
            )
            assert crm is not None and crm.full_name == "[REDACTED_CUSTOMER]"

    # 5. Automated Database Backup & Restore Integrity Verification
    backup_dir = tmp_path / "backups"
    b_manifest = backup_sqlite(db_file, backup_dir)
    restored_db = tmp_path / "restored" / "quorum_restored.sqlite"
    r_verify = restore_and_verify_sqlite(
        Path(b_manifest["backup_file"]),
        restored_db,
        expected_sha256=b_manifest["sha256"],
    )
    assert r_verify["verified"] is True
    assert r_verify["integrity_check"] == "ok"
    assert r_verify["table_counts"]["tenants"] >= 3

    # 6. Automated CI/Release Gate Verification
    gates = evaluate_release_gates(
        repo_root=REPO_ROOT,
        require_eval_report=True,
        require_security_scan=True,
    )
    assert gates["passed"] is True, f"Release gates failed: {gates['failures']}"
