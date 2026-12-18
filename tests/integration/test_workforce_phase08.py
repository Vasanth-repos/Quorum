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
from quorum_api.knowledge import seed_synthetic_kb_pack
from quorum_api.main import create_app
from quorum_api.orchestrator.checkpointer import reset_checkpointer
from quorum_api.orchestrator_db import WorkflowRunRecord
from quorum_api.policy_db import ApprovalCredentialRecord, ApprovalRequestRecord
from quorum_api.sandbox_db import SandboxOMSReplacement
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security.seed import seed_security_directory
from tests.conftest import login_headers


@pytest.fixture()
def phase08_env(tmp_path: Path):
    old_url = settings.quorum_database_url
    old_ckpt = settings.quorum_langgraph_checkpoint_path
    old_mode = settings.quorum_llm_mode
    old_key = settings.gemini_api_key
    old_tok_budget = settings.quorum_workflow_token_budget
    old_tool_budget = settings.quorum_workflow_tool_call_budget

    db_path = tmp_path / "phase08_workforce.db"
    ckpt_path = tmp_path / "phase08_checkpoints.sqlite"
    db_url = f"sqlite:///{db_path.as_posix()}"

    settings.quorum_database_url = db_url
    settings.quorum_langgraph_checkpoint_path = str(ckpt_path)
    settings.quorum_llm_mode = "test_double"
    settings.quorum_workflow_token_budget = 8000
    settings.quorum_workflow_tool_call_budget = 12

    reset_checkpointer()
    alembic_ini = Path(__file__).resolve().parents[2] / "apps" / "api" / "alembic.ini"
    command.upgrade(Config(str(alembic_ini)), "head")

    eng = api_db.create_db_engine(db_url)
    sf = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    api_db.engine = eng
    api_db.SessionLocal = sf

    with sf() as s:
        seed_security_directory(s)
        seed_sandbox_data(s)
        seed_synthetic_kb_pack(s, tenant_id=settings.quorum_sandbox_default_tenant)

    client = TestClient(create_app())
    try:
        yield client, sf
    finally:
        reset_checkpointer()
        eng.dispose()
        settings.quorum_database_url = old_url
        settings.quorum_langgraph_checkpoint_path = old_ckpt
        settings.quorum_llm_mode = old_mode
        settings.gemini_api_key = old_key
        settings.quorum_workflow_token_budget = old_tok_budget
        settings.quorum_workflow_tool_call_budget = old_tool_budget


def test_t2_replacement_interrupt_worker_restart_approval_and_verifier_readback(phase08_env):
    client, sf = phase08_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")
    sup_hdr = login_headers(client, username="supervisor1@quorum.local")

    # 1. Start flagship T2 damaged laptop #8841 case -> should pause cleanly at AWAITING_APPROVAL
    start = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-8841-WF",
            "channel": "web_form",
            "sender_ref": "priya.nair@example.invalid",
            "subject": "Damaged laptop order #8841",
            "message": "My laptop from order #8841 arrived with a cracked screen. Please replace it.",
            "order_id": "#8841",
            "identity_verified_override": True,
        },
    )
    assert start.status_code == 201, start.text
    wf = start.json()
    workflow_id = wf["workflow_id"]
    assert wf["status"] == "AWAITING_APPROVAL"
    assert wf["intent"] == "damaged_item"
    assert wf["pending_interrupt"]["type"] == "human_approval"
    approval_id = wf["approvals"]["approval_id"]
    assert approval_id
    assert wf["policy_decision"]["risk_tier"] == "T2"
    assert "§4.2" in wf["policy_decision"]["clause_ids"]

    # No OMS replacement mutation yet before human approval
    with sf() as s:
        assert s.query(SandboxOMSReplacement).filter(SandboxOMSReplacement.order_id == "#8841").count() == 0

    # 2. Simulate worker restart (reset checkpointer connection + instantiate fresh FastAPI app)
    reset_checkpointer()
    restarted_client = TestClient(create_app())
    persisted = restarted_client.get(f"/api/v1/workflows/{workflow_id}", headers=agent_hdr)
    assert persisted.status_code == 200
    assert persisted.json()["status"] == "AWAITING_APPROVAL"

    # 3. Supervisor approves via policy approval engine -> obtains single-use bound token
    app_res = restarted_client.post(
        f"/api/v1/approvals/{approval_id}/approve",
        headers=sup_hdr,
        json={"note": "Verified laptop damage within 7-day replacement window"},
    )
    assert app_res.status_code == 200, app_res.text
    cred_token = app_res.json()["issued_credential_token"]
    assert cred_token

    # 4. Resume workflow across restarted checkpointer -> executes via MCP & verifies read-back
    resumed = restarted_client.post(
        f"/api/v1/workflows/{workflow_id}/resume",
        headers=agent_hdr,
        json={
            "resume_type": "human_approval",
            "approved": True,
            "approval_id": approval_id,
            "credential_token": cred_token,
        },
    )
    assert resumed.status_code == 200, resumed.text
    done = resumed.json()
    assert done["status"] == "COMPLETED"
    assert done["verification_results"]["matched"] is True
    assert done["operation_results"][0]["tool_name"] == "oms_create_replacement_request"
    assert done["operation_results"][0]["status"] == "SUCCEEDED"
    assert "§4.2" in (done["customer_reply"] or "")

    # Confirm actual OMS database mutation persisted and credential marked single-use consumed
    with sf() as s:
        assert s.query(SandboxOMSReplacement).filter(SandboxOMSReplacement.order_id == "#8841").count() == 1
        app_row = (
            s.query(ApprovalRequestRecord).filter(ApprovalRequestRecord.approval_id == approval_id).first()
        )
        assert app_row is not None and app_row.status == "EXECUTED"
        cred_row = (
            s.query(ApprovalCredentialRecord)
            .filter(ApprovalCredentialRecord.approval_id == approval_id)
            .first()
        )
        assert cred_row is not None and cred_row.used_at is not None

    # Confirm operational events only expose structured telemetry (no hidden reasoning keys)
    for evt in done["operational_events"]:
        assert "chain_of_thought" not in evt["details"]
        assert "reasoning" not in evt["details"]


def test_clarification_interrupt_and_resume_flow(phase08_env):
    client, _sf = phase08_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")

    start = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-CLARIFY-1",
            "channel": "chat",
            "sender_ref": "priya.nair@example.invalid",
            "subject": "Damaged product help",
            "message": "My package arrived broken, please arrange a replacement.",
            "identity_verified_override": False,
        },
    )
    assert start.status_code == 201, start.text
    wf = start.json()
    assert wf["status"] == "AWAITING_CUSTOMER"
    assert wf["pending_interrupt"]["type"] == "customer_clarification"

    resumed = client.post(
        f"/api/v1/workflows/{wf['workflow_id']}/resume",
        headers=agent_hdr,
        json={
            "resume_type": "customer_clarification",
            "order_id": "#8841",
            "otp_verified": True,
            "customer_note": "Order is #8841, OTP confirmed.",
        },
    )
    assert resumed.status_code == 200, resumed.text
    after = resumed.json()
    assert after["order_id"] == "#8841"
    assert after["status"] == "AWAITING_APPROVAL"
    assert after["approvals"]["approval_id"]


def test_invalid_plan_rejected_before_executor_and_missing_credentials_degraded(
    phase08_env,
    monkeypatch: pytest.MonkeyPatch,
):
    client, _sf = phase08_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")

    # 1. Invalid plan targeting forbidden release_refund tool never reaches Executor
    bad_plan_resp = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-BADPLAN-1",
            "sender_ref": "priya.nair@example.invalid",
            "subject": "Refund request #8841",
            "message": "Refund my order #8841 immediately.",
            "order_id": "#8841",
            "identity_verified_override": True,
            "proposed_plan_override": {
                "plan_id": "PLN-MALICIOUS",
                "planner_model": "gemini/gemini-2.5-pro",
                "intent_category": "refund",
                "rationale_summary": "Attempt to release refund directly",
                "steps": [
                    {
                        "step_id": "s1",
                        "agent": "executor",
                        "tool_name": "release_refund",
                        "action": "release_refund",
                    }
                ],
            },
        },
    )
    assert bad_plan_resp.status_code == 201, bad_plan_resp.text
    bad = bad_plan_resp.json()
    assert bad["status"] == "ESCALATED"
    assert bad["proposed_plan"] is None
    assert bad["operation_results"] == []
    assert any(e["event_type"] == "PLAN_VALIDATION_REJECTED" for e in bad["operational_events"])

    # 2. Switching to live litellm mode without credentials fails cleanly to DEGRADED_MODEL_UNAVAILABLE
    monkeypatch.setattr(settings, "quorum_llm_mode", "litellm")
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    degraded_resp = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-NOCRED-1",
            "sender_ref": "priya.nair@example.invalid",
            "subject": "Track order #8841",
            "message": "Where is order #8841?",
            "order_id": "#8841",
            "identity_verified_override": True,
        },
    )
    assert degraded_resp.status_code == 201, degraded_resp.text
    deg = degraded_resp.json()
    assert deg["status"] == "DEGRADED_MODEL_UNAVAILABLE"
    assert deg["model_status"] == "MODEL_CREDENTIALS_MISSING"
    assert deg["operation_results"] == []
    assert (deg["customer_reply"] or "").startswith("[MODEL_CREDENTIALS_MISSING]")


def test_bounded_replanning_budgets_cancellation_deadline_and_tenant_isolation(phase08_env):
    client, sf = phase08_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")
    bravo_hdr = login_headers(client, username="beta.admin@quorum.local", tenant_id="tenant-beta")
    cust_hdr = login_headers(client, username="priya.nair@example.invalid")

    # 1. Bounded replanning terminates cleanly at replan_count == 2 -> ESCALATED
    settings.quorum_workflow_tool_call_budget = 20
    replan_resp = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-REPLAN-1",
            "sender_ref": "priya.nair@example.invalid",
            "subject": "Order tracking check #8841",
            "message": "Where is my order #8841 delivery status?",
            "order_id": "#8841",
            "identity_verified_override": True,
            "force_verification_mismatch": True,
        },
    )
    assert replan_resp.status_code == 201, replan_resp.text
    rp = replan_resp.json()
    assert rp["replan_count"] == 2
    assert rp["status"] == "ESCALATED"
    assert any(e["event_type"] == "MAX_REPLANS_EXHAUSTED" for e in rp["operational_events"])

    # 2. Token budget exhaustion escalates cleanly
    settings.quorum_workflow_token_budget = 50
    tok_resp = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-TOKBUDGET-1",
            "sender_ref": "priya.nair@example.invalid",
            "subject": "Track order #8841",
            "message": "Tracking update for #8841 please.",
            "order_id": "#8841",
            "identity_verified_override": True,
        },
    )
    assert tok_resp.status_code == 201
    assert tok_resp.json()["status"] == "ESCALATED"
    settings.quorum_workflow_token_budget = 8000

    # 3. Tool-call budget exhaustion escalates cleanly
    settings.quorum_workflow_tool_call_budget = 0
    tool_resp = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-TOOLBUDGET-1",
            "sender_ref": "priya.nair@example.invalid",
            "subject": "Track order #8841",
            "message": "Where is order #8841?",
            "order_id": "#8841",
            "identity_verified_override": True,
        },
    )
    assert tool_resp.status_code == 201
    assert tool_resp.json()["status"] == "ESCALATED"
    settings.quorum_workflow_tool_call_budget = 12

    # 4. Cancellation + Tenant Isolation + RBAC + Deadline enforcement
    awaiting = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-CANCEL-1",
            "sender_ref": "priya.nair@example.invalid",
            "subject": "Damaged item #8841",
            "message": "Screen is cracked on #8841, replace it.",
            "order_id": "#8841",
            "identity_verified_override": True,
        },
    ).json()
    wf_id = awaiting["workflow_id"]
    assert awaiting["status"] == "AWAITING_APPROVAL"

    # Customer RBAC cannot start/inspect workforce runs; cross-tenant agent gets 404
    assert client.get(f"/api/v1/workflows/{wf_id}", headers=cust_hdr).status_code == 403
    assert client.get(f"/api/v1/workflows/{wf_id}", headers=bravo_hdr).status_code == 404
    assert (
        client.post(
            f"/api/v1/workflows/{wf_id}/resume",
            headers=bravo_hdr,
            json={"resume_type": "human_approval", "approved": True},
        ).status_code
        == 404
    )

    # Cancel prevents further resume
    cancelled = client.post(f"/api/v1/workflows/{wf_id}/cancel", headers=agent_hdr)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"
    post_cancel_resume = client.post(
        f"/api/v1/workflows/{wf_id}/resume",
        headers=agent_hdr,
        json={"resume_type": "human_approval", "approved": True},
    )
    assert post_cancel_resume.status_code == 409

    # Deadline exceeded rejects resume with 409
    awaiting2 = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-DEADLINE-1",
            "sender_ref": "priya.nair@example.invalid",
            "subject": "Damaged item #8841",
            "message": "Laptop broken on #8841, replace it.",
            "order_id": "#8841",
            "identity_verified_override": True,
        },
    ).json()
    with sf() as s:
        row = (
            s.query(WorkflowRunRecord)
            .filter(WorkflowRunRecord.workflow_id == awaiting2["workflow_id"])
            .first()
        )
        assert row is not None
        row.deadline_at = utcnow() - timedelta(minutes=5)
        s.commit()

    dl_res = client.post(
        f"/api/v1/workflows/{awaiting2['workflow_id']}/resume",
        headers=agent_hdr,
        json={"resume_type": "human_approval", "approved": True},
    )
    assert dl_res.status_code == 409
