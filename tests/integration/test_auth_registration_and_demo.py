from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from starlette.testclient import TestClient

from quorum_api import db as api_db
from quorum_api.config import settings
from quorum_api.main import create_app
from quorum_api.orchestrator.checkpointer import reset_checkpointer
from quorum_api.resilience import reset_resilience_state
from quorum_api.routes_security import reset_auth_rate_limiter
from quorum_api.security_db import TenantMembershipRecord, UserAccountRecord

REPO_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"


@pytest.fixture()
def auth_test_db(tmp_path: Path) -> Generator[None, None, None]:
    old_env_url = os.environ.get("QUORUM_DATABASE_URL")
    old_url = settings.quorum_database_url
    old_ckpt = settings.quorum_langgraph_checkpoint_path
    old_anchor = settings.quorum_audit_anchor_path
    old_env = settings.quorum_env
    old_sandbox = settings.quorum_sandbox_enabled
    old_oidc = settings.quorum_oidc_mode
    old_llm = settings.quorum_llm_mode
    old_chaos = settings.quorum_chaos_switchboard_enabled
    old_eager = settings.quorum_celery_always_eager
    old_engine = api_db.engine

    db_file = (tmp_path / "auth_reg_demo.db").resolve()
    ckpt_file = (tmp_path / "auth_reg_demo_ckpt.sqlite").resolve()
    anchor_file = (tmp_path / "auth_reg_demo_anchors.ndjson").resolve()
    db_url = f"sqlite:///{db_file.as_posix()}"

    os.environ["QUORUM_DATABASE_URL"] = db_url
    settings.quorum_database_url = db_url
    settings.quorum_langgraph_checkpoint_path = ckpt_file.as_posix()
    settings.quorum_audit_anchor_path = anchor_file.as_posix()
    settings.quorum_env = "development"
    settings.quorum_sandbox_enabled = True
    settings.quorum_oidc_mode = "local_dev"
    settings.quorum_llm_mode = "test_double"
    settings.quorum_chaos_switchboard_enabled = True
    settings.quorum_celery_always_eager = True

    reset_auth_rate_limiter()
    reset_checkpointer()
    reset_resilience_state()
    new_engine = api_db.create_db_engine(db_url)
    api_db.engine = new_engine
    api_db.SessionLocal.configure(bind=new_engine)

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(REPO_ROOT / "apps" / "api" / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    try:
        yield
    finally:
        reset_auth_rate_limiter()
        reset_resilience_state()
        reset_checkpointer()
        api_db.engine = old_engine
        api_db.SessionLocal.configure(bind=old_engine)
        new_engine.dispose()
        if old_env_url is None:
            os.environ.pop("QUORUM_DATABASE_URL", None)
        else:
            os.environ["QUORUM_DATABASE_URL"] = old_env_url
        settings.quorum_database_url = old_url
        settings.quorum_langgraph_checkpoint_path = old_ckpt
        settings.quorum_audit_anchor_path = old_anchor
        settings.quorum_env = old_env
        settings.quorum_sandbox_enabled = old_sandbox
        settings.quorum_oidc_mode = old_oidc
        settings.quorum_llm_mode = old_llm
        settings.quorum_chaos_switchboard_enabled = old_chaos
        settings.quorum_celery_always_eager = old_eager


def test_customer_registration_validation_hash_isolation_login_logout_and_rate_limit(
    auth_test_db: None,
) -> None:
    with TestClient(create_app()) as client:
        # 1. Weak passwords must fail 422
        weak = client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "Alex Rivera",
                "email": "alex.rivera@example.com",
                "password": "password",
            },
        )
        assert weak.status_code == 422, weak.text

        # 2. Public users cannot register as Supervisor or Admin (extra="forbid" -> 422)
        for elevated in ("supervisor", "tenant_admin"):
            priv_attempt = client.post(
                "/api/v1/auth/register",
                json={
                    "full_name": "Elevated Attacker",
                    "email": "priv@example.com",
                    "password": "StrongPassword!99",
                    "role": elevated,
                },
            )
            assert priv_attempt.status_code == 422, priv_attempt.text

        # 3. Valid registration succeeds, hashes password, creates customer CRM link, and issues JWT + cookie
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "Alex Rivera",
                "email": "Alex.Rivera@Example.com",
                "password": "StrongPassword!99",
                "tenant_id": "sandbox-default",
                "issue_cookie": True,
            },
        )
        assert reg.status_code == 201, reg.text
        reg_json = reg.json()
        assert reg_json["role"] == "customer"
        assert settings.quorum_session_cookie_name in reg.cookies
        token = reg_json["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Verify persisted password hash is scrypt salted (never plaintext) & role strictly customer
        with api_db.SessionLocal() as db:
            user = (
                db.query(UserAccountRecord)
                .filter(UserAccountRecord.email == "alex.rivera@example.com")
                .first()
            )
            assert user is not None
            assert user.password_hash is not None
            assert user.password_hash.startswith("scrypt$")
            assert "StrongPassword!99" not in user.password_hash
            membership = (
                db.query(TenantMembershipRecord)
                .filter(TenantMembershipRecord.user_id == user.user_id)
                .first()
            )
            assert membership is not None
            assert membership.role == "customer"

        # Verify /auth/me & customer portal access + customer isolation against CUST-1001 & ops routes
        me = client.get("/api/v1/auth/me", headers=headers)
        assert me.status_code == 200, me.text
        assert me.json()["role"] == "customer"
        assert me.json()["customer_id"]

        acct = client.get("/api/v1/portal/account", headers=headers)
        assert acct.status_code == 200, acct.text
        assert acct.json()["full_name"] == "Alex Rivera"
        assert client.get("/api/v1/portal/orders", headers=headers).status_code == 200
        assert client.get("/api/v1/portal/cases", headers=headers).json() == []
        assert client.get("/api/v1/portal/cases/WF-QRM-1001", headers=headers).status_code == 403
        assert client.get("/api/v1/ops/overview", headers=headers).status_code == 403

        # 4. Duplicate email rejection (case-insensitive) -> 409 Conflict
        dup = client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "Alex Duplicate",
                "email": "alex.rivera@example.com",
                "password": "AnotherStrong!99",
            },
        )
        assert dup.status_code == 409, dup.text

        # 5. Logout revokes session so token cannot be reused
        logout = client.post("/api/v1/auth/logout", headers=headers)
        assert logout.status_code == 200
        assert client.get("/api/v1/auth/me", headers=headers).status_code == 401

        # 6. Wrong password & unknown email return identical generic error; repeated failures trigger 429
        bad_unknown = client.post(
            "/api/v1/auth/token",
            json={
                "username": "nobody.here@example.com",
                "password": "WrongPassword!1",
                "tenant_id": "sandbox-default",
            },
        )
        assert bad_unknown.status_code == 401
        assert bad_unknown.json()["error"]["message"] == "Invalid email or password."

        for _ in range(8):
            bad_login = client.post(
                "/api/v1/auth/token",
                json={
                    "username": "alex.rivera@example.com",
                    "password": "WrongPassword!1",
                    "tenant_id": "sandbox-default",
                },
            )
            assert bad_login.status_code == 401
            assert bad_login.json()["error"]["message"] == "Invalid email or password."

        throttled = client.post(
            "/api/v1/auth/token",
            json={
                "username": "alex.rivera@example.com",
                "password": "StrongPassword!99",
                "tenant_id": "sandbox-default",
            },
        )
        assert throttled.status_code == 429

        reset_auth_rate_limiter()
        good_login = client.post(
            "/api/v1/auth/token",
            json={
                "username": "alex.rivera@example.com",
                "password": "StrongPassword!99",
                "tenant_id": "sandbox-default",
            },
        )
        assert good_login.status_code == 200, good_login.text
        assert good_login.json()["role"] == "customer"

        # 7. Forgot password anti-enumeration + tenants endpoint
        tenants_res = client.get("/api/v1/auth/tenants")
        assert tenants_res.status_code == 200
        assert any(t["tenant_id"] == "sandbox-default" for t in tenants_res.json())

        fp_known = client.post(
            "/api/v1/auth/forgot-password",
            json={"email": "alex.rivera@example.com", "tenant_id": "sandbox-default"},
        )
        fp_unknown = client.post(
            "/api/v1/auth/forgot-password",
            json={"email": "nonexistent@example.com", "tenant_id": "sandbox-default"},
        )
        assert fp_known.status_code == 200
        assert fp_unknown.status_code == 200
        assert fp_known.json() == fp_unknown.json()
        assert "if this email exists, we sent a reset link." in fp_known.json()["message"].lower()


def test_dev_only_demo_login_restricted_to_customer_and_supervisor_and_admin_login_preserved(
    auth_test_db: None,
) -> None:
    with TestClient(create_app()) as client:
        # 1. Options endpoint exposes ONLY Customer & Supervisor (never Admin, never passwords/tokens)
        opts = client.get("/api/v1/auth/demo-options")
        assert opts.status_code == 200, opts.text
        opts_json = opts.json()
        assert opts_json["enabled"] is True
        assert {r["role"] for r in opts_json["roles"]} == {"customer", "supervisor"}

        # 2. Authenticate Customer & Supervisor demo roles via backend session
        for role_key, expected_me_check in (
            ("customer", lambda me: me["role"] == "customer" and me["customer_id"] == "CUST-1001"),
            (
                "supervisor",
                lambda me: me["role"] == "supervisor" and me["email"] == "demo.supervisor@quorum.local",
            ),
        ):
            res = client.post("/api/v1/auth/demo-login", json={"role": role_key})
            assert res.status_code == 200, res.text
            tok = res.json()["access_token"]
            me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})
            assert me.status_code == 200, me.text
            assert expected_me_check(me.json())

        # 3. Admin demo login is disabled/rejected (admin remains available via normal credential login)
        admin_demo = client.post("/api/v1/auth/demo-login", json={"role": "tenant_admin"})
        assert admin_demo.status_code == 422

        admin_real = client.post(
            "/api/v1/auth/token",
            json={
                "username": "admin1@quorum.local",
                "password": "QuorumDev!2026",
                "tenant_id": "sandbox-default",
            },
        )
        assert admin_real.status_code == 200, admin_real.text
        assert admin_real.json()["role"] == "tenant_admin"

        # 4. Outside development / sandbox disabled, demo-options disabled & demo-login returns 403
        settings.quorum_sandbox_enabled = False
        try:
            opts_off = client.get("/api/v1/auth/demo-options")
            assert opts_off.status_code == 200
            assert opts_off.json()["enabled"] is False
            assert opts_off.json()["roles"] == []

            demo_blocked = client.post("/api/v1/auth/demo-login", json={"role": "customer"})
            assert demo_blocked.status_code == 403
        finally:
            settings.quorum_sandbox_enabled = True
