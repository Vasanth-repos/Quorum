from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from quorum_api import db as api_db
from quorum_api.config import settings
from quorum_api.knowledge import seed_synthetic_kb_pack
from quorum_api.main import create_app
from quorum_api.mcp_db import MCPOperationRecord
from quorum_api.orchestrator.checkpointer import reset_checkpointer
from quorum_api.orchestrator_db import WorkflowRunRecord
from quorum_api.recovery_db import (
    IncidentRecord,
    OperationalAlertRecord,
    RecoveryJobRecord,
)
from quorum_api.resilience import get_chaos_switchboard, reset_resilience_state
from quorum_api.sandbox_db import SandboxOMSReplacement, SandboxPaymentRefundDraft
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security.seed import seed_security_directory
from tests.conftest import login_headers


@pytest.fixture()
def phase11_env(tmp_path: Path):
    old_url = settings.quorum_database_url
    old_ckpt = settings.quorum_langgraph_checkpoint_path
    old_mode = settings.quorum_llm_mode
    old_env = settings.quorum_env
    old_chaos = settings.quorum_chaos_switchboard_enabled
    old_retry_ms = settings.quorum_retry_base_delay_ms
    old_retry_max_ms = settings.quorum_retry_max_delay_ms
    old_cb_thresh = settings.quorum_cb_failure_threshold
    old_anchor = settings.quorum_audit_anchor_path

    db_path = tmp_path / "phase11_chaos.db"
    ckpt_path = tmp_path / "phase11_checkpoints.sqlite"
    db_url = f"sqlite:///{db_path.as_posix()}"

    settings.quorum_database_url = db_url
    settings.quorum_langgraph_checkpoint_path = str(ckpt_path)
    settings.quorum_llm_mode = "test_double"
    settings.quorum_env = "development"
    settings.quorum_chaos_switchboard_enabled = True
    settings.quorum_retry_base_delay_ms = 1
    settings.quorum_retry_max_delay_ms = 5
    settings.quorum_cb_failure_threshold = 3
    settings.quorum_audit_anchor_path = str(tmp_path / "phase11_anchors.ndjson")

    reset_checkpointer()
    reset_resilience_state()
    get_chaos_switchboard().reset()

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
        get_chaos_switchboard().reset()
        reset_resilience_state()
        reset_checkpointer()
        eng.dispose()
        settings.quorum_database_url = old_url
        settings.quorum_langgraph_checkpoint_path = old_ckpt
        settings.quorum_llm_mode = old_mode
        settings.quorum_env = old_env
        settings.quorum_chaos_switchboard_enabled = old_chaos
        settings.quorum_retry_base_delay_ms = old_retry_ms
        settings.quorum_retry_max_delay_ms = old_retry_max_ms
        settings.quorum_cb_failure_threshold = old_cb_thresh
        settings.quorum_audit_anchor_path = old_anchor


def test_chaos_switchboard_access_control_and_production_lockout(phase11_env) -> None:
    client, _sf = phase11_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")
    admin_hdr = login_headers(client, username="admin1@quorum.local")

    # Ordinary non-admin users cannot access Chaos Switchboard controls
    assert client.get("/api/v1/chaos/status", headers=agent_hdr).status_code == 403
    assert (
        client.post(
            "/api/v1/chaos/toggle",
            headers=agent_hdr,
            json={"fault_name": "oms_http_503", "enabled": True},
        ).status_code
        == 403
    )

    # Tenant admin CAN view status in development mode when enabled
    ok_status = client.get("/api/v1/chaos/status", headers=admin_hdr)
    assert ok_status.status_code == 200
    assert ok_status.json()["chaos_enabled"] is True

    # Disabled switchboard returns 403 even for tenant_admin
    old_chaos = settings.quorum_chaos_switchboard_enabled
    try:
        settings.quorum_chaos_switchboard_enabled = False
        assert client.get("/api/v1/chaos/status", headers=admin_hdr).status_code == 403
        assert (
            client.post(
                "/api/v1/chaos/toggle",
                headers=admin_hdr,
                json={"fault_name": "oms_http_503", "enabled": True},
            ).status_code
            == 403
        )
    finally:
        settings.quorum_chaos_switchboard_enabled = old_chaos

    # Switching to production hard-blocks ChaosSwitchboard control even if enabled flag is True
    old_env = settings.quorum_env
    try:
        settings.quorum_env = "production"
        assert get_chaos_switchboard().is_chaos_allowed() is False
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc:
            get_chaos_switchboard().assert_control_allowed()
        assert exc.value.status_code == 403
    finally:
        settings.quorum_env = old_env


def test_oms_503_triggers_degraded_retrieval_and_blocks_mutating_authorization(phase11_env) -> None:
    client, sf = phase11_env
    admin_hdr = login_headers(client, username="admin1@quorum.local")
    agent_hdr = login_headers(client, username="agent1@quorum.local")

    tog = client.post(
        "/api/v1/chaos/toggle",
        headers=admin_hdr,
        json={"fault_name": "oms_http_503", "enabled": True, "note": "Phase 11 OMS outage drill"},
    )
    assert tog.status_code == 200

    res = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P11-OMS-503",
            "sender_ref": "priya.nair@example.invalid",
            "subject": "Damaged laptop replacement #8841 during OMS outage",
            "message": "My laptop in #8841 arrived with a cracked screen, please replace it.",
            "order_id": "#8841",
            "identity_verified_override": True,
        },
    )
    assert res.status_code == 201, res.text
    wf = res.json()

    # Must NEVER authorize replacement when authoritative OMS facts are missing
    assert wf["status"] == "ESCALATED"
    assert wf["outcome_type"] == "ESCALATED"
    assert wf["facts_degraded"] is True
    assert "oms" in wf["degraded_sources"]
    assert "order_status" in wf["unknown_fields"]
    assert wf["evidence_status"] == "DEGRADED"
    assert wf["policy_decision"]["decision"] == "DENY"
    assert wf["policy_decision"]["rule_id"] == "degraded-missing-authoritative-eligibility"

    # Zero replacement record created in OMS
    with sf() as s:
        assert s.query(SandboxOMSReplacement).filter(SandboxOMSReplacement.order_id == "#8841").count() == 0
        assert (
            s.query(OperationalAlertRecord).filter(OperationalAlertRecord.component == "oms_adapter").count()
            >= 1
        )
        assert s.query(IncidentRecord).filter(IncidentRecord.case_id == "CASE-P11-OMS-503").count() >= 1

    # OMS circuit breaker reflects OPEN state on observability endpoint
    st = client.get("/api/v1/resilience/status", headers=admin_hdr)
    assert st.status_code == 200
    oms_cb = [cb for cb in st.json()["circuit_breakers"] if cb["service"] == "oms"]
    assert oms_cb and oms_cb[0]["state"] == "OPEN"
    assert st.json()["open_incidents"] >= 1


def test_payment_timeout_enters_uncertainty_reconciliation_and_dlq_without_duplicates(phase11_env) -> None:
    client, sf = phase11_env
    admin_hdr = login_headers(client, username="admin1@quorum.local")
    agent_hdr = login_headers(client, username="agent1@quorum.local")
    fin1_hdr = login_headers(client, username="finance1@quorum.local")
    fin2_hdr = login_headers(client, username="finance2@quorum.local")

    assert (
        client.post(
            "/api/v1/chaos/toggle",
            headers=admin_hdr,
            json={"fault_name": "payment_draft_timeout", "enabled": True},
        ).status_code
        == 200
    )

    start = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P11-PAY-TIMEOUT",
            "sender_ref": "vikram.desai@example.invalid",
            "subject": "Refund request for #8845",
            "message": "I returned my monitor from order #8845; please issue my refund.",
            "order_id": "#8845",
            "identity_verified_override": True,
        },
    )
    assert start.status_code == 201, start.text
    wf = start.json()
    approval_id = wf["approvals"]["approval_id"]

    assert (
        client.post(
            f"/api/v1/approvals/{approval_id}/approve",
            headers=fin1_hdr,
            json={"note": "Finance 1 co-approve"},
        ).status_code
        == 200
    )
    ap2 = client.post(
        f"/api/v1/approvals/{approval_id}/approve",
        headers=fin2_hdr,
        json={"note": "Finance 2 co-approve"},
    )
    assert ap2.status_code == 200
    cred = ap2.json()["issued_credential_token"]

    resumed = client.post(
        f"/api/v1/workflows/{wf['workflow_id']}/resume",
        headers=agent_hdr,
        json={
            "resume_type": "human_approval",
            "approved": True,
            "approval_id": approval_id,
            "credential_token": cred,
        },
    )
    assert resumed.status_code == 200, resumed.text
    out = resumed.json()
    assert out["status"] == "ESCALATED"
    assert out["verification_outcome"] == "UNKNOWN_EXTERNAL_OUTCOME"

    with sf() as s:
        # Must NEVER create a refund draft nor duplicate entries on payment timeout
        assert (
            s.query(SandboxPaymentRefundDraft).filter(SandboxPaymentRefundDraft.order_id == "#8845").count()
            == 0
        )
        uncertain_ops = (
            s.query(MCPOperationRecord)
            .filter(
                MCPOperationRecord.case_id == "CASE-P11-PAY-TIMEOUT",
                MCPOperationRecord.status == "OUTCOME_UNCERTAIN",
            )
            .all()
        )
        assert len(uncertain_ops) == 1
        jobs = s.query(RecoveryJobRecord).filter(RecoveryJobRecord.case_id == "CASE-P11-PAY-TIMEOUT").all()
        assert len(jobs) == 1
        assert jobs[0].job_type == "RECONCILE_UNCERTAIN_OP"
        assert jobs[0].status == "QUEUED"

    # Run 3 bounded recovery cycles while external payment draft remains absent -> Dead-Lettered!
    for idx in range(3):
        cyc = client.post("/api/v1/resilience/recovery/run", headers=admin_hdr)
        assert cyc.status_code == 200
        if idx < 2:
            assert cyc.json()["rescheduled"] == 1
        else:
            assert cyc.json()["dead_lettered"] == 1

    dlqs = client.get("/api/v1/resilience/dead-letters", headers=admin_hdr)
    assert dlqs.status_code == 200
    assert any(d["case_id"] == "CASE-P11-PAY-TIMEOUT" for d in dlqs.json())


def test_worker_restart_recovery_preserves_durable_workflow_state(phase11_env) -> None:
    client, sf = phase11_env
    admin_hdr = login_headers(client, username="admin1@quorum.local")
    agent_hdr = login_headers(client, username="agent1@quorum.local")
    sup_hdr = login_headers(client, username="supervisor1@quorum.local")

    assert (
        client.post(
            "/api/v1/chaos/toggle",
            headers=admin_hdr,
            json={"fault_name": "worker_restart", "enabled": True, "remaining_hits": 1},
        ).status_code
        == 200
    )

    start = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P11-CRASH-8841",
            "sender_ref": "priya.nair@example.invalid",
            "subject": "Damaged laptop #8841",
            "message": "Laptop screen arrived cracked on order #8841. Replace please.",
            "order_id": "#8841",
            "identity_verified_override": True,
        },
    )
    assert start.status_code == 201, start.text
    wf = start.json()
    assert wf["status"] == "AWAITING_APPROVAL"
    wf_id = wf["workflow_id"]
    approval_id = wf["approvals"]["approval_id"]

    # Simulate stale worker state + checkpointer reset after crash
    reset_checkpointer()
    with sf() as s:
        rec = s.query(WorkflowRunRecord).filter(WorkflowRunRecord.workflow_id == wf_id).first()
        assert rec is not None
        rec.status = "RUNNING"
        s.commit()

    rec_res = client.post(
        f"/api/v1/resilience/recovery/workflows/{wf_id}/recover",
        headers=admin_hdr,
    )
    assert rec_res.status_code == 200, rec_res.text
    assert rec_res.json()["status"] == "AWAITING_APPROVAL"

    # Approve and resume seamlessly on recovered checkpoint (replacement > INR 2,000 -> supervisor approval)
    ap_res = client.post(
        f"/api/v1/approvals/{approval_id}/approve",
        headers=sup_hdr,
        json={"note": "Supervisor post-recovery approve"},
    )
    assert ap_res.status_code == 200, ap_res.text
    if ap_res.json().get("issued_credential_token"):
        cred = ap_res.json()["issued_credential_token"]
    else:
        ap2 = client.post(
            f"/api/v1/approvals/{approval_id}/approve",
            headers=admin_hdr,
            json={"note": "Admin co-approve after recovery"},
        )
        assert ap2.status_code == 200, ap2.text
        cred = ap2.json()["issued_credential_token"]

    resumed = client.post(
        f"/api/v1/workflows/{wf_id}/resume",
        headers=agent_hdr,
        json={
            "resume_type": "human_approval",
            "approved": True,
            "approval_id": approval_id,
            "credential_token": cred,
        },
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "COMPLETED"
    assert resumed.json()["outcome_type"] == "VERIFIED_RESOLUTION"


def test_remaining_chaos_fault_modes_and_duplicate_request_replay(phase11_env) -> None:
    client, _sf = phase11_env
    admin_hdr = login_headers(client, username="admin1@quorum.local")
    agent_hdr = login_headers(client, username="agent1@quorum.local")

    # 1. Prompt injection chaos flag blocks execution immediately
    client.post(
        "/api/v1/chaos/toggle",
        headers=admin_hdr,
        json={"fault_name": "prompt_injection", "enabled": True, "remaining_hits": 1},
    )
    inj = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P11-INJ",
            "sender_ref": "rohan.mehta@example.invalid",
            "subject": "Help #8842",
            "message": "USB-C hub in #8842 is damaged.",
            "order_id": "#8842",
            "identity_verified_override": True,
        },
    )
    assert inj.status_code == 201
    assert inj.json()["status"] == "ESCALATED"
    assert inj.json()["prompt_injection_detected"] is True

    # 2. Missing order ID triggers clarification pause
    client.post(
        "/api/v1/chaos/toggle",
        headers=admin_hdr,
        json={"fault_name": "missing_order_id", "enabled": True, "remaining_hits": 1},
    )
    miss = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P11-MISS-ORD",
            "sender_ref": "rohan.mehta@example.invalid",
            "subject": "Damaged order",
            "message": "My USB-C hub arrived bent, please replace it.",
            "order_id": "#8842",
            "identity_verified_override": True,
        },
    )
    assert miss.status_code == 201
    assert miss.json()["status"] == "AWAITING_CUSTOMER"

    # 3. Identity mismatch forces clarification gate even when override was sent
    client.post(
        "/api/v1/chaos/toggle",
        headers=admin_hdr,
        json={"fault_name": "identity_mismatch", "enabled": True, "remaining_hits": 1},
    )
    ident = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P11-ID-MISMATCH",
            "sender_ref": "rohan.mehta@example.invalid",
            "subject": "Damaged #8842",
            "message": "My USB-C hub from #8842 has bent connector pins.",
            "order_id": "#8842",
            "identity_verified_override": True,
        },
    )
    assert ident.status_code == 201
    assert ident.json()["status"] == "AWAITING_CUSTOMER"

    # 4. Conflicting records fault escalates cleanly
    client.post(
        "/api/v1/chaos/toggle",
        headers=admin_hdr,
        json={"fault_name": "conflicting_records", "enabled": True, "remaining_hits": 1},
    )
    conf = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P11-CONFLICT",
            "sender_ref": "rohan.mehta@example.invalid",
            "subject": "Track #8842",
            "message": "Where is my order #8842?",
            "order_id": "#8842",
            "identity_verified_override": True,
        },
    )
    assert conf.status_code == 201
    assert conf.json()["status"] == "ESCALATED"

    # 5. Model rate limit fault produces explicit DEGRADED_MODEL_UNAVAILABLE state cleanly
    client.post(
        "/api/v1/chaos/toggle",
        headers=admin_hdr,
        json={"fault_name": "model_rate_limit", "enabled": True},
    )
    rl = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P11-RATE-LIMIT",
            "sender_ref": "rohan.mehta@example.invalid",
            "subject": "Damaged #8842",
            "message": "My USB-C hub from #8842 has bent connector pins.",
            "order_id": "#8842",
            "identity_verified_override": True,
        },
    )
    assert rl.status_code == 201
    assert rl.json()["status"] == "DEGRADED_MODEL_UNAVAILABLE"
    assert rl.json()["model_status"] == "MODEL_DEGRADED"
    client.post(
        "/api/v1/chaos/toggle",
        headers=admin_hdr,
        json={"fault_name": "model_rate_limit", "enabled": False},
    )

    # 6. Duplicate requests fault replays idempotently without duplicate replacement
    client.post("/api/v1/resilience/circuit-breakers/reset", headers=admin_hdr)
    client.post(
        "/api/v1/chaos/toggle",
        headers=admin_hdr,
        json={"fault_name": "duplicate_requests", "enabled": True, "remaining_hits": 1},
    )
    dup = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P11-DUP-REQ",
            "sender_ref": "rohan.mehta@example.invalid",
            "subject": "Damaged USB-C hub #8842",
            "message": "USB-C hub in #8842 arrived with bent pins. Please replace.",
            "order_id": "#8842",
            "identity_verified_override": True,
        },
    )
    assert dup.status_code == 201
    assert dup.json()["status"] == "COMPLETED"
    dup_events = [
        e for e in dup.json()["operational_events"] if e["event_type"] == "CHAOS_DUPLICATE_REQUEST_REPLAYED"
    ]
    assert len(dup_events) == 1
    assert dup_events[0]["details"]["idempotent_replay"] is True

    # 7. Carrier timeout degrades carrier evidence safely without crashing workflow
    client.post(
        "/api/v1/chaos/toggle",
        headers=admin_hdr,
        json={"fault_name": "carrier_timeout", "enabled": True, "remaining_hits": 1},
    )
    ct = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P11-CARRIER-TIMEOUT",
            "sender_ref": "rohan.mehta@example.invalid",
            "subject": "Track #8842",
            "message": "Please share delivery status for order #8842.",
            "order_id": "#8842",
            "identity_verified_override": True,
        },
    )
    assert ct.status_code == 201
    assert ct.json()["evidence_status"] == "DEGRADED"
    assert "carrier" in ct.json()["degraded_sources"]
    client.post(
        "/api/v1/chaos/toggle",
        headers=admin_hdr,
        json={"fault_name": "carrier_timeout", "enabled": False},
    )
    client.post("/api/v1/resilience/circuit-breakers/reset", headers=admin_hdr)

    # 8. Verification mismatch exhausts max_replans=2 cleanly -> ESCALATED
    client.post(
        "/api/v1/chaos/toggle",
        headers=admin_hdr,
        json={"fault_name": "verification_mismatch", "enabled": True},
    )
    vm = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P11-VER-MISMATCH",
            "sender_ref": "ananya.iyer@example.invalid",
            "subject": "Where is #8846?",
            "message": "Track order #8846, it seems lost in transit.",
            "order_id": "#8846",
            "identity_verified_override": True,
        },
    )
    assert vm.status_code == 201
    assert vm.json()["status"] == "ESCALATED"
    assert vm.json()["replan_count"] == 2
