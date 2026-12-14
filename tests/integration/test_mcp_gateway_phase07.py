from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from quorum_api import db as api_db
from quorum_api.config import settings
from quorum_api.main import create_app
from quorum_api.mcp_db import MCPOperationRecord
from quorum_api.sandbox_db import SandboxOMSInventory, SandboxOMSOrder, SandboxOMSReplacement
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security.seed import seed_security_directory
from quorum_api.security_db import SecurityAuditEventRecord
from tests.conftest import login_headers


@pytest.fixture()
def phase07_env(tmp_path: Path):
    old_url = settings.quorum_database_url
    old_gw = settings.quorum_require_mcp_gateway_for_writes
    db_path = tmp_path / "phase07_mcp.db"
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
        settings.quorum_require_mcp_gateway_for_writes = old_gw
        eng.dispose()
        settings.quorum_database_url = old_url


def test_mcp_allowlist_schema_ownership_forbidden_tools_and_redaction(phase07_env):
    client, _sf = phase07_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")
    cust_hdr = login_headers(client, username="priya.nair@example.invalid")

    # 1. Unauthorized agent allow-list check: retrieval CANNOT execute write tools
    denied_write = client.post(
        "/api/v1/mcp/tools/invoke",
        headers=agent_hdr,
        json={
            "agent_id": "retrieval",
            "case_id": "CASE-701",
            "workflow_id": "WF-701",
            "tool_name": "oms_create_replacement_request",
            "arguments": {
                "order_id": "#8841",
                "ticket_id": "TKT-8841-WEB",
                "customer_id": "CUST-1001",
                "sku": "SKU-LAP-Z15",
                "reason": "Broken screen",
            },
            "idempotency_key": "mcp-ret-block-1",
        },
    )
    assert denied_write.status_code == 403

    # 2. Prompt injection trying forbidden/arbitrary tool is blocked (403)
    for bad_tool in ("release_refund", "execute_sql", "run_shell", "http_request"):
        bad = client.post(
            "/api/v1/mcp/tools/invoke",
            headers=agent_hdr,
            json={
                "agent_id": "executor",
                "case_id": "CASE-701",
                "workflow_id": "WF-701",
                "tool_name": bad_tool,
                "arguments": {"cmd": "rm -rf /"},
            },
        )
        assert bad.status_code == 403

    # 3. Invalid schema (injected extra key) rejected 422
    bad_schema = client.post(
        "/api/v1/mcp/tools/invoke",
        headers=agent_hdr,
        json={
            "agent_id": "retrieval",
            "case_id": "CASE-701",
            "workflow_id": "WF-701",
            "tool_name": "crm_get_customer",
            "arguments": {"customer_id": "CUST-1001", "bypass_pii": True},
        },
    )
    assert bad_schema.status_code == 422

    # 4. Customer ownership enforced via MCP read
    cust_cross = client.post(
        "/api/v1/mcp/tools/invoke",
        headers=cust_hdr,
        json={
            "agent_id": "retrieval",
            "case_id": "CASE-701",
            "workflow_id": "WF-701",
            "tool_name": "crm_get_customer",
            "arguments": {"customer_id": "CUST-1002"},
        },
    )
    assert cust_cross.status_code == 403

    # 5. Scoped CRM read for support_agent returns MinimalCustomerView & logs redacted arguments
    crm_ok = client.post(
        "/api/v1/mcp/tools/invoke",
        headers=agent_hdr,
        json={
            "agent_id": "retrieval",
            "case_id": "CASE-701",
            "workflow_id": "WF-701",
            "tool_name": "crm_get_customer",
            "arguments": {"email": "priya.nair@example.invalid"},
        },
    )
    assert crm_ok.status_code == 200
    assert "email_masked" in crm_ok.json()["data"]
    assert "email" not in crm_ok.json()["data"]

    ops = client.get("/api/v1/mcp/operations?case_id=CASE-701&workflow_id=WF-701", headers=agent_hdr).json()
    assert ops["total"] >= 4
    latest_crm = next(i for i in ops["items"] if i["tool_name"] == "crm_get_customer")
    assert latest_crm["redacted_input"]["email"] == "[REDACTED]"


def test_mcp_t2_approval_replay_rejection_and_refund_draft(phase07_env):
    client, _sf = phase07_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")
    fin1_hdr = login_headers(client, username="finance1@quorum.local")
    fin2_hdr = login_headers(client, username="finance2@quorum.local")

    # Calling T2 refund draft tool without approval fails 403
    no_apr = client.post(
        "/api/v1/mcp/tools/invoke",
        headers=agent_hdr,
        json={
            "agent_id": "executor",
            "case_id": "CASE-702",
            "workflow_id": "WF-702",
            "tool_name": "payments_stage_refund_draft",
            "arguments": {
                "order_id": "#8841",
                "ticket_id": "TKT-8841-WEB",
                "amount_minor": 5499000,
                "currency": "INR",
                "reason": "Cracked laptop",
            },
            "idempotency_key": "mcp-rfd-unauth",
        },
    )
    assert no_apr.status_code == 403

    # Obtain dual-approved T2 credential via Phase 06 engine
    dec = client.post(
        "/api/v1/policy/evaluate",
        headers=agent_hdr,
        json={
            "case_id": "CASE-702",
            "ticket_id": "TKT-8841-WEB",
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

    apr_id = client.post(
        "/api/v1/approvals",
        headers=agent_hdr,
        json={
            "decision_id": dec["decision_id"],
            "order_id": "#8841",
            "amount_minor": 5499000,
            "currency": "INR",
            "action_parameters": {"order_id": "#8841"},
        },
    ).json()["approval_id"]

    client.post(f"/api/v1/approvals/{apr_id}/approve", headers=fin1_hdr, json={"note": "Finance 1"})
    cred_token = client.post(
        f"/api/v1/approvals/{apr_id}/approve", headers=fin2_hdr, json={"note": "Finance 2"}
    ).json()["issued_credential_token"]

    # Execute via MCP gateway -> succeeds, stages DRAFT only
    ok = client.post(
        "/api/v1/mcp/tools/invoke",
        headers=agent_hdr,
        json={
            "agent_id": "executor",
            "case_id": "CASE-702",
            "workflow_id": "WF-702",
            "tool_name": "payments_stage_refund_draft",
            "arguments": {
                "order_id": "#8841",
                "ticket_id": "TKT-8841-WEB",
                "amount_minor": 5499000,
                "currency": "INR",
                "reason": "Dual-approved refund draft",
            },
            "idempotency_key": "mcp-rfd-1",
            "policy_decision_id": dec["decision_id"],
            "approval_id": apr_id,
            "credential_token": cred_token,
        },
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["data"]["status"] == "DRAFT"
    assert ok.json()["data"]["funds_released"] is False

    # Replaying the consumed credential with a new idempotency key fails (409)
    replay_cred = client.post(
        "/api/v1/mcp/tools/invoke",
        headers=agent_hdr,
        json={
            "agent_id": "executor",
            "case_id": "CASE-702",
            "workflow_id": "WF-702",
            "tool_name": "payments_stage_refund_draft",
            "arguments": {
                "order_id": "#8841",
                "ticket_id": "TKT-8841-WEB",
                "amount_minor": 5499000,
                "currency": "INR",
                "reason": "Credential replay attempt",
            },
            "idempotency_key": "mcp-rfd-2",
            "policy_decision_id": dec["decision_id"],
            "approval_id": apr_id,
            "credential_token": cred_token,
        },
    )
    assert replay_cred.status_code == 409


def test_mcp_concurrency_idempotency_uncertain_reconcile_and_bypass_guard(phase07_env):
    client, sf = phase07_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")

    # Pick a low-value delivered order (<= INR 2,000 T1 reversible replacement) for concurrency test
    with sf() as s:
        s.add(
            SandboxOMSInventory(
                sku="SKU-ACC-CBL",
                tenant_id="sandbox-default",
                product_name="USB-C Cable 2m",
                stock_on_hand=50,
                reserved_qty=0,
                unit_price_minor=79900,
                currency="INR",
            )
        )
        s.add(
            SandboxOMSOrder(
                order_id="#T1-777",
                tenant_id="sandbox-default",
                customer_id="CUST-1001",
                order_status="DELIVERED",
                shipping_address="42 Indiranagar, Bengaluru",
                total_minor=79900,
                currency="INR",
                delivered_at=datetime.now(timezone.utc) - timedelta(days=1),
            )
        )
        s.commit()

    # Concurrent duplicate replacement requests with distinct keys -> DB uniqueness allows AT MOST ONE
    def _fire(idx: int) -> int:
        r = client.post(
            "/api/v1/mcp/tools/invoke",
            headers=agent_hdr,
            json={
                "agent_id": "executor",
                "case_id": "CASE-777",
                "workflow_id": "WF-777",
                "tool_name": "oms_create_replacement_request",
                "arguments": {
                    "order_id": "#T1-777",
                    "ticket_id": "TKT-777",
                    "customer_id": "CUST-1001",
                    "sku": "SKU-ACC-CBL",
                    "quantity": 1,
                    "reason": "Damaged cable",
                },
                "idempotency_key": f"conc-rep-{idx}",
            },
        )
        return r.status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(_fire, range(4)))
    assert codes.count(200) == 1
    assert all(c in {200, 409} for c in codes)

    with sf() as s:
        reps = s.query(SandboxOMSReplacement).filter(SandboxOMSReplacement.order_id == "#T1-777").all()
        assert len(reps) == 1
        rep_id = reps[0].replacement_id

    # Distinct idempotency key for same (order_id, sku) hits DB uniqueness conflict (409)
    diff_key_dup = client.post(
        "/api/v1/mcp/tools/invoke",
        headers=agent_hdr,
        json={
            "agent_id": "executor",
            "case_id": "CASE-777",
            "workflow_id": "WF-777",
            "tool_name": "oms_create_replacement_request",
            "arguments": {
                "order_id": "#T1-777",
                "ticket_id": "TKT-777",
                "customer_id": "CUST-1001",
                "sku": "SKU-ACC-CBL",
                "quantity": 1,
                "reason": "Damaged cable",
            },
            "idempotency_key": "conc-rep-replay",
        },
    )
    assert diff_key_dup.status_code == 409
    with sf() as s:
        ok_op = (
            s.query(MCPOperationRecord)
            .filter(MCPOperationRecord.case_id == "CASE-777", MCPOperationRecord.status == "SUCCEEDED")
            .first()
        )
        assert ok_op is not None
        ok_key = ok_op.idempotency_key

    replay_same_key = client.post(
        "/api/v1/mcp/tools/invoke",
        headers=agent_hdr,
        json={
            "agent_id": "executor",
            "case_id": "CASE-777",
            "workflow_id": "WF-777",
            "tool_name": "oms_create_replacement_request",
            "arguments": {
                "order_id": "#T1-777",
                "ticket_id": "TKT-777",
                "customer_id": "CUST-1001",
                "sku": "SKU-ACC-CBL",
                "quantity": 1,
                "reason": "Damaged cable",
            },
            "idempotency_key": ok_key,
        },
    )
    assert replay_same_key.status_code == 200
    assert replay_same_key.json()["idempotent_replay"] is True

    # Remote uncertain outcome test: never blindly repeats non-idempotent write; reconciles via read-back
    unc_first = client.post(
        "/api/v1/mcp/tools/invoke",
        headers=agent_hdr,
        json={
            "agent_id": "executor",
            "case_id": "CASE-777",
            "workflow_id": "WF-777-UNC",
            "tool_name": "oms_create_replacement_request",
            "arguments": {
                "order_id": "#T1-777",
                "ticket_id": "TKT-777",
                "customer_id": "CUST-1001",
                "sku": "SKU-ACC-CBL",
                "quantity": 1,
                "reason": "Damaged cable",
            },
            "idempotency_key": "uncertain-key-1",
            "simulate_uncertain_remote_outcome": True,
        },
    )
    assert unc_first.status_code == 504

    reconcile = client.post(
        "/api/v1/mcp/tools/invoke",
        headers=agent_hdr,
        json={
            "agent_id": "executor",
            "case_id": "CASE-777",
            "workflow_id": "WF-777-UNC",
            "tool_name": "oms_create_replacement_request",
            "arguments": {
                "order_id": "#T1-777",
                "ticket_id": "TKT-777",
                "customer_id": "CUST-1001",
                "sku": "SKU-ACC-CBL",
                "quantity": 1,
                "reason": "Damaged cable",
            },
            "idempotency_key": "uncertain-key-1",
        },
    )
    assert reconcile.status_code == 200
    assert reconcile.json()["status"] == "RECONCILED"
    assert reconcile.json()["data"]["replacement_id"] == rep_id

    # Reversible cancellation works cleanly
    cancel_r = client.post(
        "/api/v1/mcp/tools/invoke",
        headers=agent_hdr,
        json={
            "agent_id": "executor",
            "case_id": "CASE-777",
            "workflow_id": "WF-777",
            "tool_name": "oms_cancel_replacement_request",
            "arguments": {"replacement_id": rep_id, "reason": "Customer requested cancellation"},
            "idempotency_key": "cancel-777",
        },
    )
    assert cancel_r.status_code == 200
    assert cancel_r.json()["data"]["status"] == "CANCELLED"

    # Direct agent bypass against enterprise write APIs is BLOCKED (403 + audit event)
    bypass = client.post(
        "/api/v1/sandbox/oms/replacements",
        headers={
            **agent_hdr,
            "Idempotency-Key": "bypass-attempt-1",
            "X-Quorum-Agent-ID": "executor",
            "X-MCP-Gateway-Proof": "0000.forgedsignature",
        },
        json={
            "order_id": "#8841",
            "ticket_id": "TKT-8841-WEB",
            "customer_id": "CUST-1001",
            "sku": "SKU-LAP-Z15",
            "quantity": 1,
            "reason": "Direct agent bypass",
        },
    )
    assert bypass.status_code == 403

    settings.quorum_require_mcp_gateway_for_writes = True
    strict_bypass = client.post(
        "/api/v1/sandbox/oms/replacements",
        headers={**agent_hdr, "Idempotency-Key": "strict-bypass-1"},
        json={
            "order_id": "#8841",
            "ticket_id": "TKT-8841-WEB",
            "customer_id": "CUST-1001",
            "sku": "SKU-LAP-Z15",
            "quantity": 1,
            "reason": "Strict gateway mode bypass attempt",
        },
    )
    assert strict_bypass.status_code == 403

    with sf() as s:
        audit = (
            s.query(SecurityAuditEventRecord)
            .filter(SecurityAuditEventRecord.event_type == "DIRECT_AGENT_BYPASS_DENIED")
            .first()
        )
        assert audit is not None
