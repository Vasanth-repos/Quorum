from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from quorum_api import db as api_db
from quorum_api.config import settings
from quorum_api.db import utcnow
from quorum_api.main import create_app
from quorum_api.policy_db import ApprovalRequestRecord
from quorum_api.sandbox_db import SandboxOMSOrder, SandboxPaymentRefundDraft
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security.seed import seed_security_directory
from tests.conftest import login_headers


@pytest.fixture()
def phase06_env(tmp_path: Path):
    old_url = settings.quorum_database_url
    db_path = tmp_path / "phase06_policy.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    settings.quorum_database_url = db_url

    alembic_ini = Path(__file__).resolve().parents[2] / "apps" / "api" / "alembic.ini"
    command.upgrade(Config(str(alembic_ini)), "head")

    eng = api_db.create_db_engine(db_url)
    sf = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    api_db.engine = eng
    api_db.SessionLocal = sf

    with sf() as s:
        seed_security_directory(s)
        seed_sandbox_data(s)

    client = TestClient(create_app())
    try:
        yield client, sf
    finally:
        eng.dispose()
        settings.quorum_database_url = old_url


def test_t2_credential_binding_amount_tamper_and_single_use_replay(phase06_env):
    client, _sf = phase06_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")
    sup_hdr = login_headers(client, username="supervisor1@quorum.local")

    # Evaluate T2 damaged laptop replacement (#8841, INR 54,990 = 5,499,000 minor units)
    ev = client.post(
        "/api/v1/policy/evaluate",
        headers=agent_hdr,
        json={
            "case_id": "CASE-8841-REP",
            "ticket_id": "TKT-8841-WEB",
            "intent_category": "damaged_item",
            "action_parameters": {"order_id": "#8841", "reason": "Cracked screen"},
            "facts": {
                "order_id": "#8841",
                "customer_id": "CUST-1001",
                "identity_verified": True,
                "order_status": "delivered",
                "days_since_delivery": 2,
                "item_value_minor": 5499000,
                "amount_minor": 5499000,
                "evidence_status": "COMPLETE",
            },
            "evidence_refs": [
                {
                    "source": "oms",
                    "record_id": "#8841",
                    "provenance": "authoritative_oms",
                    "summary": "Delivered 2 days ago, value 5499000 INR minor",
                }
            ],
            "untrusted_llm_proposal": {"decision": "ALLOW", "risk_tier": "T1"},
        },
    )
    assert ev.status_code == 201, ev.text
    dec = ev.json()
    assert dec["decision"] == "APPROVAL_REQUIRED"
    assert dec["risk_tier"] == "T2"
    assert dec["untrusted_llm_proposal_ignored"] is True
    assert dec["clause_ids"] == ["§4.2"]
    assert dec["expires_at"]

    # Create persistent approval request (with requester = agent1)
    apr = client.post(
        "/api/v1/approvals",
        headers=agent_hdr,
        json={
            "decision_id": dec["decision_id"],
            "order_id": "#8841",
            "amount_minor": 5499000,
            "currency": "INR",
            "action_parameters": {"order_id": "#8841", "reason": "Cracked screen"},
            "before_preview": {"order_status": "DELIVERED", "replacement_count": 0},
            "after_preview": {"order_status": "DELIVERED", "replacement_count": 1},
        },
    )
    assert apr.status_code == 201, apr.text
    apr_id = apr.json()["approval_id"]

    # Unauthorized role (support_agent) cannot approve T2 action
    assert (
        client.post(
            f"/api/v1/approvals/{apr_id}/approve",
            headers=agent_hdr,
            json={"note": "Agent attempt"},
        ).status_code
        == 403
    )

    # Supervisor approves -> single-use bound credential minted
    app_res = client.post(
        f"/api/v1/approvals/{apr_id}/approve",
        headers=sup_hdr,
        json={"note": "Verified #8841 physical panel damage within 7 days"},
    )
    assert app_res.status_code == 200, app_res.text
    token = app_res.json()["issued_credential_token"]
    assert token

    # Tampering approved amount invalidates authorization cleanly (403)
    tampered = client.post(
        f"/api/v1/approvals/{apr_id}/execute",
        headers=agent_hdr,
        json={
            "credential_token": token,
            "proposed_action": "create_replacement_request",
            "amount_minor": 5500000,  # altered!
            "currency": "INR",
            "action_parameters": {"order_id": "#8841", "reason": "Cracked screen"},
        },
    )
    assert tampered.status_code == 403

    # Exact approved parameters execute cleanly
    ok_exec = client.post(
        f"/api/v1/approvals/{apr_id}/execute",
        headers=agent_hdr,
        json={
            "credential_token": token,
            "proposed_action": "create_replacement_request",
            "amount_minor": 5499000,
            "currency": "INR",
            "action_parameters": {"order_id": "#8841", "reason": "Cracked screen"},
        },
    )
    assert ok_exec.status_code == 200, ok_exec.text
    assert ok_exec.json()["status"] == "EXECUTED"
    assert ok_exec.json()["execution_result"]["replacement_status"] == "CREATED"

    # Replaying single-use credential is blocked (409)
    replay = client.post(
        f"/api/v1/approvals/{apr_id}/execute",
        headers=agent_hdr,
        json={
            "credential_token": token,
            "proposed_action": "create_replacement_request",
            "amount_minor": 5499000,
            "currency": "INR",
            "action_parameters": {"order_id": "#8841", "reason": "Cracked screen"},
        },
    )
    assert replay.status_code == 409


def test_dual_approval_refund_draft_self_approval_and_no_fund_release(phase06_env):
    client, sf = phase06_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")
    fin1_hdr = login_headers(client, username="finance1@quorum.local")
    fin2_hdr = login_headers(client, username="finance2@quorum.local")

    ev = client.post(
        "/api/v1/policy/evaluate",
        headers=agent_hdr,
        json={
            "case_id": "CASE-8841-REF",
            "intent_category": "refund",
            "action_parameters": {"order_id": "#8841"},
            "facts": {
                "order_id": "#8841",
                "customer_id": "CUST-1001",
                "identity_verified": True,
                "order_status": "delivered",
                "amount_minor": 5499000,
                "item_value_minor": 5499000,
                "evidence_status": "COMPLETE",
            },
        },
    ).json()
    assert ev["requires_dual_approval"] is True

    apr_id = client.post(
        "/api/v1/approvals",
        headers=agent_hdr,
        json={
            "decision_id": ev["decision_id"],
            "order_id": "#8841",
            "amount_minor": 5499000,
            "currency": "INR",
            "action_parameters": {"order_id": "#8841"},
        },
    ).json()["approval_id"]

    # First finance approver -> PARTIALLY_APPROVED, no token yet
    p1 = client.post(
        f"/api/v1/approvals/{apr_id}/approve",
        headers=fin1_hdr,
        json={"note": "First approval"},
    )
    assert p1.status_code == 200
    assert p1.json()["status"] == "PARTIALLY_APPROVED"
    assert p1.json()["issued_credential_token"] is None

    # Same user CANNOT satisfy second approval!
    same_user = client.post(
        f"/api/v1/approvals/{apr_id}/approve",
        headers=fin1_hdr,
        json={"note": "Attempt second approval by same user"},
    )
    assert same_user.status_code == 409

    # Self-approval prevention test: finance1 submits an approval request -> cannot self-approve it
    ev_self = client.post(
        "/api/v1/policy/evaluate",
        headers=fin1_hdr,
        json={
            "case_id": "CASE-SELF",
            "intent_category": "refund",
            "facts": {
                "identity_verified": True,
                "order_status": "delivered",
                "amount_minor": 500000,
                "evidence_status": "COMPLETE",
            },
        },
    ).json()
    # admin/supervisor can create, or finance1 cannot create if not approvals:create; use admin1 self-approve check:
    admin_hdr = login_headers(client, username="admin1@quorum.local")
    self_req_id = client.post(
        "/api/v1/approvals",
        headers=admin_hdr,
        json={"decision_id": ev_self["decision_id"], "amount_minor": 500000, "currency": "INR"},
    ).json()["approval_id"]
    assert (
        client.post(
            f"/api/v1/approvals/{self_req_id}/approve",
            headers=admin_hdr,
            json={"note": "Self approve attempt"},
        ).status_code
        == 403
    )

    # Distinct second finance approver completes dual approval
    p2 = client.post(
        f"/api/v1/approvals/{apr_id}/approve",
        headers=fin2_hdr,
        json={"note": "Second distinct finance approval"},
    )
    assert p2.status_code == 200
    assert p2.json()["status"] == "APPROVED"
    token = p2.json()["issued_credential_token"]
    assert token

    # Execution stages a DRAFT refund only; never releases real money
    exec_r = client.post(
        f"/api/v1/approvals/{apr_id}/execute",
        headers=agent_hdr,
        json={
            "credential_token": token,
            "proposed_action": "stage_refund_draft",
            "amount_minor": 5499000,
            "currency": "INR",
            "action_parameters": {"order_id": "#8841"},
        },
    )
    assert exec_r.status_code == 200, exec_r.text
    res_data = exec_r.json()
    assert res_data["execution_result"]["draft_status"] == "DRAFT"
    assert res_data["execution_result"]["funds_released"] is False

    with sf() as s:
        draft = (
            s.query(SandboxPaymentRefundDraft)
            .filter(SandboxPaymentRefundDraft.refund_id == res_data["execution_result"]["refund_draft_id"])
            .first()
        )
        assert draft is not None
        assert draft.status == "DRAFT"


def test_pre_execution_reevaluation_invalidates_stale_and_cross_tenant_workflows(phase06_env):
    client, sf = phase06_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")
    sup_hdr = login_headers(client, username="supervisor1@quorum.local")
    beta_hdr = login_headers(client, username="beta.admin@quorum.local", tenant_id="tenant-beta")

    ev = client.post(
        "/api/v1/policy/evaluate",
        headers=agent_hdr,
        json={
            "case_id": "CASE-REEVAL",
            "intent_category": "damaged_item",
            "action_parameters": {"order_id": "#8841"},
            "facts": {
                "order_id": "#8841",
                "customer_id": "CUST-1001",
                "identity_verified": True,
                "order_status": "delivered",
                "days_since_delivery": 2,
                "item_value_minor": 5499000,
                "amount_minor": 5499000,
                "evidence_status": "COMPLETE",
            },
        },
    ).json()

    apr_id = client.post(
        "/api/v1/approvals",
        headers=agent_hdr,
        json={
            "decision_id": ev["decision_id"],
            "order_id": "#8841",
            "amount_minor": 5499000,
            "currency": "INR",
            "action_parameters": {"order_id": "#8841"},
        },
    ).json()["approval_id"]

    # Cross-tenant inspect/approve denied
    assert client.get(f"/api/v1/approvals/{apr_id}", headers=beta_hdr).status_code == 403
    assert (
        client.post(
            f"/api/v1/approvals/{apr_id}/approve",
            headers=beta_hdr,
            json={"note": "Cross-tenant spoof"},
        ).status_code
        == 403
    )

    # Request more info workflow -> then approve
    info = client.post(
        f"/api/v1/approvals/{apr_id}/request-info",
        headers=sup_hdr,
        json={"question": "Please confirm serial number matches photo"},
    )
    assert info.status_code == 200
    assert info.json()["status"] == "INFO_REQUESTED"

    tok = client.post(
        f"/api/v1/approvals/{apr_id}/approve",
        headers=sup_hdr,
        json={"note": "Serial confirmed; approved"},
    ).json()["issued_credential_token"]

    # Simulate material change in OMS source state BEFORE execution (order gets CANCELLED)
    with sf() as s:
        oms = s.query(SandboxOMSOrder).filter(SandboxOMSOrder.order_id == "#8841").first()
        assert oms is not None
        oms.order_status = "CANCELLED"
        s.commit()

    stale_exec = client.post(
        f"/api/v1/approvals/{apr_id}/execute",
        headers=agent_hdr,
        json={
            "credential_token": tok,
            "proposed_action": "create_replacement_request",
            "amount_minor": 5499000,
            "currency": "INR",
            "action_parameters": {"order_id": "#8841"},
        },
    )
    assert stale_exec.status_code == 409
    assert "invalidated" in stale_exec.json()["error"]["message"].lower()

    with sf() as s:
        row = s.query(ApprovalRequestRecord).filter(ApprovalRequestRecord.approval_id == apr_id).first()
        assert row is not None
        assert row.status == "INVALIDATED"

    # Reject + Expiration workflows
    ev2 = client.post(
        "/api/v1/policy/evaluate",
        headers=agent_hdr,
        json={
            "case_id": "CASE-EXP",
            "intent_category": "damaged_item",
            "facts": {
                "identity_verified": True,
                "order_status": "delivered",
                "days_since_delivery": 2,
                "item_value_minor": 5499000,
                "evidence_status": "COMPLETE",
            },
        },
    ).json()
    apr_exp_id = client.post(
        "/api/v1/approvals",
        headers=agent_hdr,
        json={"decision_id": ev2["decision_id"], "amount_minor": 5499000, "currency": "INR"},
    ).json()["approval_id"]

    with sf() as s:
        r_exp = s.query(ApprovalRequestRecord).filter(ApprovalRequestRecord.approval_id == apr_exp_id).first()
        assert r_exp is not None
        r_exp.expires_at = utcnow() - timedelta(minutes=5)
        s.commit()

    exp_res = client.post("/api/v1/approvals/expire-stale", headers=sup_hdr)
    assert exp_res.status_code == 200
    assert exp_res.json()["expired_count"] >= 1
    assert client.get(f"/api/v1/approvals/{apr_exp_id}", headers=sup_hdr).json()["status"] == "EXPIRED"
