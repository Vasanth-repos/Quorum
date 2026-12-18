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
from quorum_api.resilience import get_chaos_switchboard, reset_resilience_state

REPO_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"


@pytest.fixture()
def fresh_showcase_db(tmp_path: Path) -> Generator[None, None, None]:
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

    db_file = (tmp_path / "showcase_demo.db").resolve()
    ckpt_file = (tmp_path / "showcase_demo_checkpoints.sqlite").resolve()
    anchor_file = (tmp_path / "showcase_demo_anchors.ndjson").resolve()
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
        get_chaos_switchboard().reset()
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


def _login(client: TestClient, username: str) -> str:
    res = client.post(
        "/api/v1/auth/token",
        json={"username": username, "password": "QuorumDev!2026", "tenant_id": "sandbox-default"},
    )
    assert res.status_code == 200, res.text
    return str(res.json()["access_token"])


def test_only_two_demo_cases_seeded_and_dual_approval_enforced(fresh_showcase_db: None) -> None:
    with TestClient(create_app()) as client:
        cust_tok = _login(client, "priya.nair@example.invalid")
        cust_headers = {"Authorization": f"Bearer {cust_tok}"}

        cases_res = client.get("/api/v1/portal/cases", headers=cust_headers)
        assert cases_res.status_code == 200, cases_res.text
        cases = cases_res.json()
        assert len(cases) == 2
        assert {c["case_id"] for c in cases} == {"QRM-1001", "QRM-1002"}

        # Case 1: QRM-1001 (#8841 damaged laptop replacement -> Verified Resolved + Proof Receipt)
        d1 = client.get("/api/v1/portal/cases/WF-QRM-1001", headers=cust_headers)
        assert d1.status_code == 200, d1.text
        q1 = d1.json()
        assert q1["status"] == "COMPLETED"
        assert q1["order_id"] == "#8841"
        assert "Replacement initiated successfully." in (q1["customer_reply"] or "")
        assert q1["proof_receipt"] is not None
        assert str(q1["proof_receipt"]["receipt_id"]).startswith("RCP-")
        assert len(q1["verified_actions"]) >= 1

        # Case 2: QRM-1002 (#8861 ThunderDock INR 14,900 refund -> Awaiting Dual Approval)
        d2 = client.get("/api/v1/portal/cases/WF-QRM-1002", headers=cust_headers)
        assert d2.status_code == 200, d2.text
        q2 = d2.json()
        assert q2["status"] == "AWAITING_APPROVAL"
        assert q2["order_id"] == "#8861"
        assert q2["approval_summary"]["status"] == "PARTIALLY_APPROVED"
        assert q2["approval_summary"]["requires_dual_approval"] is True
        assert q2["approval_summary"]["approvals_completed"] == 1
        assert q2["approval_summary"]["approvals_required"] == 2
        assert "undergoing the required approval process" in (q2["customer_reply"] or "")
        assert q2["proof_receipt"] is None

        # Finance Approver 1 already signed -> cannot satisfy the 2nd distinct approval
        fin1_tok = _login(client, "finance1@quorum.local")
        fin1_headers = {"Authorization": f"Bearer {fin1_tok}"}
        app_list = client.get("/api/v1/ops/approvals", headers=fin1_headers)
        assert app_list.status_code == 200, app_list.text
        q2_app = next(a for a in app_list.json()["items"] if a["case_id"] == "QRM-1002")
        assert q2_app["status"] == "PARTIALLY_APPROVED"
        assert q2_app["approver_1_user_id"] == "USR-FIN-1"
        assert q2_app["approver_2_user_id"] is None

        same_user_attempt = client.post(
            f"/api/v1/ops/approvals/{q2_app['approval_id']}/review-and-decide",
            headers=fin1_headers,
            json={
                "decision": "approve",
                "confirm_exact_action_reviewed": True,
                "expected_proposed_action": q2_app["proposed_action"],
                "expected_amount_minor": q2_app["amount_minor"],
                "note": "Attempting self co-sign",
                "auto_resume_workflow": True,
            },
        )
        assert same_user_attempt.status_code in (400, 403, 409), same_user_attempt.text

        # Finance Approver 2 (distinct human) completes 2nd approval -> executes MCP refund draft & proof receipt
        fin2_tok = _login(client, "finance2@quorum.local")
        fin2_headers = {"Authorization": f"Bearer {fin2_tok}"}
        second_sign = client.post(
            f"/api/v1/ops/approvals/{q2_app['approval_id']}/review-and-decide",
            headers=fin2_headers,
            json={
                "decision": "approve",
                "confirm_exact_action_reviewed": True,
                "expected_proposed_action": q2_app["proposed_action"],
                "expected_amount_minor": q2_app["amount_minor"],
                "note": "Independent Finance co-sign confirmed",
                "auto_resume_workflow": True,
            },
        )
        assert second_sign.status_code == 200, second_sign.text
        resumed = second_sign.json()
        assert resumed["approval"]["status"] == "APPROVED"
        assert resumed["approval"]["approver_2_user_id"] == "USR-FIN-2"

        # Case 2 reflects verified DRAFT refund (NOT disbursed money) and proof receipt
        d2_after = client.get("/api/v1/portal/cases/WF-QRM-1002", headers=cust_headers)
        assert d2_after.status_code == 200, d2_after.text
        q2_after = d2_after.json()
        assert q2_after["status"] == "PENDING_EXTERNAL_ACTION"
        assert q2_after["proof_receipt"] is not None
        assert len(q2_after["order"]["refund_drafts"]) >= 1
        assert all(rd["funds_released"] is False for rd in q2_after["order"]["refund_drafts"])

        # Audit chain stays valid
        aud_tok = _login(client, "auditor1@quorum.local")
        verify = client.get(
            "/api/v1/audit-ledger/verify",
            headers={"Authorization": f"Bearer {aud_tok}"},
        )
        assert verify.status_code == 200, verify.text
        assert verify.json()["valid"] is True
