from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from quorum_api import db as api_db
from quorum_api.config import settings
from quorum_api.intake_db import IntakeTicketRecord
from quorum_api.knowledge import seed_synthetic_kb_pack
from quorum_api.ledger_db import AuditChainEntryRecord, ResolutionProofReceiptRecord
from quorum_api.main import create_app
from quorum_api.mcp_db import MCPOperationRecord
from quorum_api.orchestrator.checkpointer import reset_checkpointer
from quorum_api.sandbox_db import SandboxOMSReplacement
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security.seed import seed_security_directory
from tests.conftest import login_headers


@pytest.fixture()
def phase10_env(tmp_path: Path):
    old_url = settings.quorum_database_url
    old_ckpt = settings.quorum_langgraph_checkpoint_path
    old_mode = settings.quorum_llm_mode
    old_poll_max = settings.quorum_verification_poll_max_attempts
    old_poll_ms = settings.quorum_verification_poll_interval_ms
    old_chk_int = settings.quorum_audit_checkpoint_interval
    old_anchor = settings.quorum_audit_anchor_path

    db_path = tmp_path / "phase10_proofs.db"
    ckpt_path = tmp_path / "phase10_checkpoints.sqlite"
    db_url = f"sqlite:///{db_path.as_posix()}"

    settings.quorum_database_url = db_url
    settings.quorum_langgraph_checkpoint_path = str(ckpt_path)
    settings.quorum_llm_mode = "test_double"
    settings.quorum_verification_poll_max_attempts = 3
    settings.quorum_verification_poll_interval_ms = 5
    settings.quorum_audit_checkpoint_interval = 2
    settings.quorum_audit_anchor_path = str(tmp_path / "phase10_anchors.ndjson")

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
        settings.quorum_verification_poll_max_attempts = old_poll_max
        settings.quorum_verification_poll_interval_ms = old_poll_ms
        settings.quorum_audit_checkpoint_interval = old_chk_int
        settings.quorum_audit_anchor_path = old_anchor


def test_http_200_missing_record_cannot_close_ticket_and_unknown_external_never_retries(phase10_env):
    client, sf = phase10_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")

    # 1. Executor simulates HTTP 200 without persisting OMS replacement -> VERIFICATION_FAILURE, never RESOLVED!
    fake_200 = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P10-FAKE200",
            "sender_ref": "rohan.mehta@example.invalid",
            "subject": "Damaged USB-C hub #8842",
            "message": "My hub #8842 arrived with bent connector pins.",
            "order_id": "#8842",
            "identity_verified_override": True,
            "simulate_http_200_missing_record": True,
        },
    )
    assert fake_200.status_code == 201, fake_200.text
    f200 = fake_200.json()
    assert f200["verification_outcome"] == "VERIFICATION_FAILURE"
    assert f200["status"] == "ESCALATED"
    assert f200["receipt_id"] is not None
    with sf() as s:
        tkt = s.query(IntakeTicketRecord).filter(IntakeTicketRecord.order_id == "#8842").first()
        assert tkt is not None and tkt.status != "RESOLVED"
        assert s.query(SandboxOMSReplacement).filter(SandboxOMSReplacement.order_id == "#8842").count() == 0

    # 2. Unknown external outcome triggers UNKNOWN_EXTERNAL_OUTCOME and NEVER retries consequential write!
    unc = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P10-UNCERTAIN",
            "sender_ref": "rohan.mehta@example.invalid",
            "subject": "Damaged USB-C hub #8842",
            "message": "My hub #8842 arrived with bent connector pins.",
            "order_id": "#8842",
            "identity_verified_override": True,
            "simulate_unknown_external_outcome": True,
        },
    )
    assert unc.status_code == 201
    ures = unc.json()
    assert ures["verification_outcome"] == "UNKNOWN_EXTERNAL_OUTCOME"
    assert ures["status"] == "ESCALATED"
    assert ures["replan_count"] == 0
    assert len(ures["operation_results"]) == 1  # Strictly never retried write!


def test_eventual_consistency_bounded_polling_and_timeout_no_retry(phase10_env):
    client, sf = phase10_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")

    # 1. Eventual consistency succeeds after 2 lagged polls (within max_attempts=3)
    ok_poll = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P10-POLL-OK",
            "sender_ref": "rohan.mehta@example.invalid",
            "subject": "Damaged hub #8842",
            "message": "My hub #8842 arrived with bent connector pins.",
            "order_id": "#8842",
            "identity_verified_override": True,
            "simulate_eventual_consistency_polls": 2,
        },
    )
    assert ok_poll.status_code == 201, ok_poll.text
    op_json = ok_poll.json()
    assert op_json["status"] == "COMPLETED"
    assert op_json["verification_outcome"] == "VERIFIED_SUCCESS"
    assert op_json["verification_results"]["poll_attempts"] == 3
    assert op_json["receipt_id"] is not None

    # 2. Polling exceeds max_attempts (5 > 3) on #8843 address update -> VERIFICATION_PENDING without retrying write!
    timeout_poll = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P10-POLL-TIMEOUT",
            "sender_ref": "ananya.iyer@example.invalid",
            "subject": "Change shipping address on #8843",
            "message": "Update delivery address for #8843 before dispatch.",
            "order_id": "#8843",
            "new_shipping_address": "101 New Safe Corridor, Bengaluru 560001",
            "identity_verified_override": True,
            "simulate_eventual_consistency_polls": 5,
        },
    )
    assert timeout_poll.status_code == 201, timeout_poll.text
    tp = timeout_poll.json()
    assert tp["verification_outcome"] == "VERIFICATION_PENDING"
    assert tp["replan_count"] == 0
    assert len(tp["operation_results"]) == 1
    assert tp["status"] == "ESCALATED"
    with sf() as s:
        writes = (
            s.query(MCPOperationRecord)
            .filter(
                MCPOperationRecord.case_id == "CASE-P10-POLL-TIMEOUT",
                MCPOperationRecord.tool_name == "oms_update_shipping_address",
            )
            .count()
        )
        assert writes == 1  # Strictly never retried write on verification timeout!


def test_proof_receipt_customer_safe_views_ledger_export_and_tamper_detection(phase10_env):
    client, sf = phase10_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")
    sup_hdr = login_headers(client, username="supervisor1@quorum.local")
    aud_hdr = login_headers(client, username="auditor1@quorum.local")
    priya_hdr = login_headers(client, username="priya.nair@example.invalid")
    rohan_hdr = login_headers(client, username="rohan.mehta@example.invalid")
    beta_hdr = login_headers(client, username="beta.admin@quorum.local", tenant_id="tenant-beta")

    # 1. Execute flagship T2 #8841 replacement -> generates linked Proof Receipt
    start = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P10-RCP-8841",
            "sender_ref": "priya.nair@example.invalid",
            "subject": "Damaged laptop #8841",
            "message": "Screen is cracked on #8841, replace it please.",
            "order_id": "#8841",
            "identity_verified_override": True,
        },
    ).json()
    app_id = start["approvals"]["approval_id"]
    cred = client.post(
        f"/api/v1/approvals/{app_id}/approve",
        headers=sup_hdr,
        json={"note": "Verified damage photo"},
    ).json()["issued_credential_token"]
    done = client.post(
        f"/api/v1/workflows/{start['workflow_id']}/resume",
        headers=agent_hdr,
        json={
            "resume_type": "human_approval",
            "approved": True,
            "approval_id": app_id,
            "credential_token": cred,
        },
    ).json()
    assert done["status"] == "COMPLETED"
    receipt_id = done["receipt_id"]
    assert receipt_id

    # Staff/Auditor full receipt reflects real operation & approval IDs and redacted state
    full_rcp = client.get(f"/api/v1/proofs/receipts/{receipt_id}", headers=aud_hdr)
    assert full_rcp.status_code == 200
    fr = full_rcp.json()
    assert fr["case_id"] == "CASE-P10-RCP-8841"
    assert fr["action_id"] == done["operation_results"][0]["operation_id"]
    assert fr["approval_references"]["approval_id"] == app_id
    assert fr["approval_references"]["approver_1_user_id"] == "USR-SUP-1"
    assert fr["clause_ids"] == ["§4.2"]
    assert fr["redacted_before_state"]["shipping_address"] == "[REDACTED]"

    # Customer gets ONLY customer-safe view (no internal approver user IDs or raw addresses!)
    cust_rcp = client.get(f"/api/v1/proofs/receipts/{receipt_id}", headers=priya_hdr)
    assert cust_rcp.status_code == 200
    cr = cust_rcp.json()
    assert cr["receipt_id"] == receipt_id
    assert cr["human_approved"] is True
    assert "approval_references" not in cr
    assert "USR-SUP-1" not in str(cr)

    # Cross-customer & cross-tenant access strictly denied
    assert client.get(f"/api/v1/proofs/receipts/{receipt_id}", headers=rohan_hdr).status_code == 403
    assert client.get(f"/api/v1/proofs/receipts/{receipt_id}", headers=beta_hdr).status_code == 404

    # Every verified closed case has a persisted receipt
    with sf() as s:
        rec = (
            s.query(ResolutionProofReceiptRecord)
            .filter(ResolutionProofReceiptRecord.receipt_id == receipt_id)
            .first()
        )
        assert rec is not None and rec.audit_seq_id >= 1

    # Partial completion multi-intent case also emits receipt preserving unresolved dependencies
    partial = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-P10-PARTIAL",
            "sender_ref": "ananya.iyer@example.invalid",
            "subject": "Track order #8843 shipment TRK-0008843 and refund inquiry",
            "message": "Where is order #8843 TRK-0008843 tracking? Also refund if possible.",
            "order_id": "#8843",
            "identity_verified_override": True,
        },
    ).json()
    assert partial["verification_outcome"] == "PARTIAL_COMPLETION"
    assert partial["receipt_id"]
    pr = client.get(f"/api/v1/proofs/receipts/{partial['receipt_id']}", headers=aud_hdr).json()
    assert len(pr["unresolved_dependencies"]) >= 1

    # 2. Signed Checkpoint, Export & Tamper Detection against Checkpoint
    chk = client.post("/api/v1/audit-ledger/checkpoints", headers=aud_hdr)
    assert chk.status_code == 201
    ver = client.get("/api/v1/audit-ledger/verify", headers=aud_hdr)
    assert ver.status_code == 200
    v_json = ver.json()
    assert v_json["valid"] is True
    assert "not inherently immutable" in v_json["limitations_notice"].lower()

    exp = client.get("/api/v1/audit-ledger/export", headers=aud_hdr)
    assert exp.status_code == 200
    assert len(exp.json()["entries"]) >= 2
    assert len(exp.json()["checkpoints"]) >= 1

    # Tamper with DB row directly -> verify endpoint catches tampering
    with sf() as s:
        row = s.query(AuditChainEntryRecord).order_by(AuditChainEntryRecord.seq_id.asc()).first()
        assert row is not None
        row.payload_redacted_json = {"tampered": "modified_in_db"}
        s.commit()

    broken = client.get("/api/v1/audit-ledger/verify", headers=aud_hdr)
    assert broken.status_code == 200
    assert broken.json()["valid"] is False
    assert broken.json()["broken_at_seq_id"] is not None
