from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from quorum_api import db as api_db
from quorum_api.config import settings
from quorum_api.intake_db import IntakeTicketRecord
from quorum_api.knowledge import seed_synthetic_kb_pack
from quorum_api.main import create_app
from quorum_api.orchestrator.checkpointer import reset_checkpointer
from quorum_api.sandbox_db import (
    SandboxBillingInvoice,
    SandboxCarrierEvent,
    SandboxCarrierShipment,
    SandboxCRMCustomer,
    SandboxOMSOrder,
    SandboxOMSReplacement,
    SandboxPaymentRefundDraft,
)
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security.seed import seed_security_directory
from tests.conftest import login_headers


@pytest.fixture()
def phase09_env(tmp_path: Path):
    old_url = settings.quorum_database_url
    old_ckpt = settings.quorum_langgraph_checkpoint_path
    old_mode = settings.quorum_llm_mode
    old_pol = settings.quorum_synthetic_policy_pack_path
    old_tok = settings.quorum_workflow_token_budget
    old_tool = settings.quorum_workflow_tool_call_budget

    db_path = tmp_path / "phase09_workflows.db"
    ckpt_path = tmp_path / "phase09_checkpoints.sqlite"
    db_url = f"sqlite:///{db_path.as_posix()}"

    settings.quorum_database_url = db_url
    settings.quorum_langgraph_checkpoint_path = str(ckpt_path)
    settings.quorum_llm_mode = "test_double"
    settings.quorum_workflow_token_budget = 8000
    settings.quorum_workflow_tool_call_budget = 15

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
        yield client, sf, tmp_path
    finally:
        reset_checkpointer()
        eng.dispose()
        settings.quorum_database_url = old_url
        settings.quorum_langgraph_checkpoint_path = old_ckpt
        settings.quorum_llm_mode = old_mode
        settings.quorum_synthetic_policy_pack_path = old_pol
        settings.quorum_workflow_token_budget = old_tok
        settings.quorum_workflow_tool_call_budget = old_tool


def test_workflow_a_damaged_product_positive_missing_evidence_oos_and_expired_window(phase09_env):
    client, sf, _tmp = phase09_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")

    # 1. Positive T1 low-value routine replacement (#8842 = INR 1,499 <= 2,000) -> auto-executes + Read-back Verified
    ok_res = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-A-T1-8842",
            "sender_ref": "rohan.mehta@example.invalid",
            "subject": "Damaged USB-C hub #8842",
            "message": "My USB-C hub from order #8842 arrived with bent connector pins. Please replace it.",
            "order_id": "#8842",
            "identity_verified_override": True,
        },
    )
    assert ok_res.status_code == 201, ok_res.text
    ok = ok_res.json()
    assert ok["status"] == "COMPLETED"
    assert ok["outcome_type"] == "VERIFIED_RESOLUTION"
    assert ok["verification_results"]["matched"] is True
    with sf() as s:
        assert s.query(SandboxOMSReplacement).filter(SandboxOMSReplacement.order_id == "#8842").count() == 1

    # 2. Missing damage evidence pauses at AWAITING_CUSTOMER and resumes when customer supplies evidence
    missing_ev = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-A-EVIDENCE",
            "sender_ref": "priya.nair@example.invalid",
            "subject": "Replacement request for #8841",
            "message": "Please replace my item in order #8841.",
            "order_id": "#8841",
            "require_damage_evidence": True,
            "identity_verified_override": True,
        },
    )
    assert missing_ev.status_code == 201, missing_ev.text
    mev = missing_ev.json()
    assert mev["status"] == "AWAITING_CUSTOMER"
    assert mev["pending_interrupt"]["reason"] == "damage_evidence_required"

    resumed_ev = client.post(
        f"/api/v1/workflows/{mev['workflow_id']}/resume",
        headers=agent_hdr,
        json={
            "resume_type": "customer_clarification",
            "damage_evidence_provided": True,
            "customer_note": "Uploaded photo showing cracked display panel.",
        },
    )
    assert resumed_ev.status_code == 200, resumed_ev.text
    assert resumed_ev.json()["status"] == "AWAITING_APPROVAL"

    # 3. Failure path: Out-of-stock SKU (#8847 SKU-OOS-CAM stock=0) escalates cleanly without replacement mutation
    oos_res = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-A-OOS-8847",
            "sender_ref": "kavya.menon@example.invalid",
            "subject": "Damaged webcam #8847",
            "message": "My webcam in order #8847 arrived with a cracked lens. Please replace it.",
            "order_id": "#8847",
            "identity_verified_override": True,
        },
    )
    assert oos_res.status_code == 201
    oos = oos_res.json()
    assert oos["status"] == "ESCALATED"
    assert oos["outcome_type"] == "ESCALATED"
    assert any(e["event_type"] == "INVENTORY_UNAVAILABLE" for e in oos["operational_events"])
    with sf() as s:
        assert s.query(SandboxOMSReplacement).filter(SandboxOMSReplacement.order_id == "#8847").count() == 0

    # 4. Negative path: Out-of-window delivery (#8844 delivered 18 days ago > 7-day clause §4.2) -> DENY -> ESCALATED
    oow_res = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-A-OOW-8844",
            "sender_ref": "vikram.desai@example.invalid",
            "subject": "Replacement for #8844",
            "message": "My headphones #8844 arrived scratched and need replacement.",
            "order_id": "#8844",
            "identity_verified_override": True,
        },
    )
    assert oow_res.status_code == 201
    assert oow_res.json()["status"] == "ESCALATED"
    assert oow_res.json()["policy_decision"]["decision"] == "DENY"


def test_workflow_b_order_tracking_positive_missing_delivery_investigation_and_conflict(phase09_env):
    client, sf, _tmp = phase09_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")

    # 1. Positive routine tracking (#8843 LABEL_CREATED) -> VERIFIED_RESOLUTION with verified tracking ID
    trk_ok = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-B-TRK-8843",
            "sender_ref": "ananya.iyer@example.invalid",
            "subject": "Track order #8843",
            "message": "Where is my order #8843 shipment?",
            "order_id": "#8843",
            "identity_verified_override": True,
        },
    )
    assert trk_ok.status_code == 201, trk_ok.text
    t1 = trk_ok.json()
    assert t1["status"] == "COMPLETED"
    assert t1["outcome_type"] == "VERIFIED_RESOLUTION"
    assert "TRK-" in (t1["customer_reply"] or "")

    # 2. Missing delivery (#8846 LOST_SUSPECTED) -> T1 carrier_open_investigation -> PENDING_EXTERNAL_ACTION (NOT RESOLVED!)
    lost_res = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-B-LOST-8846",
            "sender_ref": "ananya.iyer@example.invalid",
            "subject": "Missing delivery for order #8846",
            "message": "Order #8846 tracking is stuck and seems missing in transit.",
            "order_id": "#8846",
            "identity_verified_override": True,
        },
    )
    assert lost_res.status_code == 201, lost_res.text
    lost = lost_res.json()
    assert lost["status"] == "PENDING_EXTERNAL_ACTION"
    assert lost["outcome_type"] == "PENDING_EXTERNAL_ACTION"
    assert lost["verification_results"]["matched"] is True
    assert lost["operation_results"][0]["tool_name"] == "carrier_open_investigation"
    with sf() as s:
        shp = s.query(SandboxCarrierShipment).filter(SandboxCarrierShipment.order_id == "#8846").first()
        assert shp is not None and shp.exception_code == "INVESTIGATION_OPEN"
        inv_events = (
            s.query(SandboxCarrierEvent)
            .filter(
                SandboxCarrierEvent.tracking_id == shp.tracking_id, SandboxCarrierEvent.status == "EXCEPTION"
            )
            .count()
        )
        assert inv_events >= 1
        tkt = (
            s.query(IntakeTicketRecord)
            .filter(
                IntakeTicketRecord.order_id == "#8846",
                IntakeTicketRecord.subject == "Missing delivery for order #8846",
            )
            .first()
        )
        assert tkt is not None and tkt.status != "RESOLVED"

    # 3. Failure path: Material conflict (OMS DELIVERED while Carrier LOST_SUSPECTED on #8846) -> ESCALATED
    with sf() as s:
        oms8846 = s.query(SandboxOMSOrder).filter(SandboxOMSOrder.order_id == "#8846").first()
        assert oms8846 is not None
        oms8846.order_status = "DELIVERED"
        s.commit()

    conf_res = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-B-CONFLICT-8846",
            "sender_ref": "ananya.iyer@example.invalid",
            "subject": "Tracking contradiction on #8846",
            "message": "Why does order #8846 show delivered when courier says lost?",
            "order_id": "#8846",
            "identity_verified_override": True,
        },
    )
    assert conf_res.status_code == 201
    assert conf_res.json()["status"] == "ESCALATED"
    assert conf_res.json()["outcome_type"] == "ESCALATED"


def test_workflow_c_refund_dual_approval_pending_external_rejection_and_previous_refund(phase09_env):
    client, sf, _tmp = phase09_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")
    fin1_hdr = login_headers(client, username="finance1@quorum.local")
    fin2_hdr = login_headers(client, username="finance2@quorum.local")

    # 1. Positive Dual-Approval Refund Draft (#8845 INR 18,500 > 10,000) -> PENDING_EXTERNAL_ACTION, NEVER completed payment!
    start = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-C-RFD-8845",
            "sender_ref": "vikram.desai@example.invalid",
            "subject": "Full refund request for returned monitor #8845",
            "message": "I returned my monitor from order #8845; please issue my refund.",
            "order_id": "#8845",
            "identity_verified_override": True,
        },
    )
    assert start.status_code == 201, start.text
    wf = start.json()
    assert wf["status"] == "AWAITING_APPROVAL"
    approval_id = wf["approvals"]["approval_id"]
    assert wf["approvals"]["requires_dual_approval"] is True

    # Two distinct finance approvers required
    ap1 = client.post(
        f"/api/v1/approvals/{approval_id}/approve",
        headers=fin1_hdr,
        json={"note": "Finance 1 verified returned monitor receipt"},
    )
    assert ap1.status_code == 200
    assert ap1.json()["status"] == "PARTIALLY_APPROVED"
    assert ap1.json()["issued_credential_token"] is None

    ap2 = client.post(
        f"/api/v1/approvals/{approval_id}/approve",
        headers=fin2_hdr,
        json={"note": "Finance 2 co-approved refund draft > INR 10,000"},
    )
    assert ap2.status_code == 200
    cred = ap2.json()["issued_credential_token"]
    assert cred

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
    done = resumed.json()
    # Critical check: NEVER claim completed payment & NEVER close ticket prematurely!
    assert done["status"] == "PENDING_EXTERNAL_ACTION"
    assert done["outcome_type"] == "PENDING_EXTERNAL_ACTION"
    assert "NOT disbursed" in (done["customer_reply"] or "")
    with sf() as s:
        draft = (
            s.query(SandboxPaymentRefundDraft).filter(SandboxPaymentRefundDraft.order_id == "#8845").first()
        )
        assert draft is not None and draft.status == "DRAFT"
        tkt = (
            s.query(IntakeTicketRecord)
            .filter(
                IntakeTicketRecord.order_id == "#8845",
                IntakeTicketRecord.subject == "Full refund request for returned monitor #8845",
            )
            .first()
        )
        assert tkt is not None and tkt.status != "RESOLVED"

    # Follow-up retains PENDING_EXTERNAL_ACTION without closing prematurely
    fup = client.post(
        f"/api/v1/workflows/{wf['workflow_id']}/followup",
        headers=agent_hdr,
        json={"channel": "chat", "message": "Has the money arrived in my bank yet?"},
    )
    assert fup.status_code == 200
    assert fup.json()["status"] == "PENDING_EXTERNAL_ACTION"

    # 2. Previous draft reuse (same #8845) must NOT duplicate DB draft and stays PENDING_EXTERNAL_ACTION
    dup_req = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-C-PREV-DRAFT",
            "sender_ref": "vikram.desai@example.invalid",
            "subject": "Second refund request #8845",
            "message": "Submitting another refund check for order #8845.",
            "order_id": "#8845",
            "identity_verified_override": True,
        },
    )
    assert dup_req.status_code == 201
    assert dup_req.json()["status"] == "PENDING_EXTERNAL_ACTION"
    assert dup_req.json()["operation_results"] == []

    # 3. Rejected approval escalates cleanly with zero draft created (#8841)
    rej_start = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-C-REJECT-8841",
            "sender_ref": "priya.nair@example.invalid",
            "subject": "Refund laptop #8841",
            "message": "I want a full refund on order #8841.",
            "order_id": "#8841",
            "identity_verified_override": True,
        },
    ).json()
    rej_app_id = rej_start["approvals"]["approval_id"]
    client.post(
        f"/api/v1/approvals/{rej_app_id}/reject",
        headers=fin1_hdr,
        json={"note": "Item replacement preferred; refund rejected"},
    )
    rej_res = client.post(
        f"/api/v1/workflows/{rej_start['workflow_id']}/resume",
        headers=agent_hdr,
        json={"resume_type": "human_approval", "approved": False, "approval_id": rej_app_id},
    )
    assert rej_res.status_code == 200
    assert rej_res.json()["status"] == "ESCALATED"
    with sf() as s:
        assert (
            s.query(SandboxPaymentRefundDraft).filter(SandboxPaymentRefundDraft.order_id == "#8841").count()
            == 0
        )

    # 4. Already REFUNDED invoice in Billing is deterministically blocked
    with sf() as s:
        inv = s.query(SandboxBillingInvoice).filter(SandboxBillingInvoice.order_id == "#8842").first()
        assert inv is not None
        inv.payment_status = "REFUNDED"
        s.commit()
    prev_ref = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-C-ALREADY-REFUNDED",
            "sender_ref": "rohan.mehta@example.invalid",
            "subject": "Refund #8842",
            "message": "Please refund order #8842.",
            "order_id": "#8842",
            "identity_verified_override": True,
        },
    )
    assert prev_ref.status_code == 201
    assert prev_ref.json()["status"] == "ESCALATED"


def test_workflow_d_account_access_security_secrets_and_authorized_unlock(phase09_env):
    client, sf, _tmp = phase09_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")
    sup_hdr = login_headers(client, username="supervisor1@quorum.local")

    with sf() as s:
        cust = s.query(SandboxCRMCustomer).filter(SandboxCRMCustomer.customer_id == "CUST-1002").first()
        assert cust is not None
        cust.account_status = "LOCKED"
        s.commit()

    # 1. Negative: Unverified requester pauses at AWAITING_CUSTOMER / IDENTITY_REQUIRED
    unver = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-D-LOCKED-1",
            "sender_ref": "rohan.mehta@example.invalid",
            "subject": "Locked account help",
            "message": "I am locked out of my account and cannot login.",
            "account_operation": "unlock_account",
            "identity_verified_override": False,
        },
    )
    assert unver.status_code == 201, unver.text
    wf = unver.json()
    assert wf["status"] == "AWAITING_CUSTOMER"
    assert wf["pending_interrupt"]["type"] == "customer_clarification"

    # 2. Resume after approved OTP verification -> requires T2 approval under §6.4
    verified = client.post(
        f"/api/v1/workflows/{wf['workflow_id']}/resume",
        headers=agent_hdr,
        json={
            "resume_type": "customer_clarification",
            "otp_verified": True,
            "customer_note": "OTP verified on registered contact.",
        },
    )
    assert verified.status_code == 200, verified.text
    v_wf = verified.json()
    assert v_wf["status"] == "AWAITING_APPROVAL"
    app_id = v_wf["approvals"]["approval_id"]

    # 3. Supervisor approves and resumes (support_agent lacks crm:write_status!)
    ap = client.post(
        f"/api/v1/approvals/{app_id}/approve",
        headers=sup_hdr,
        json={"note": "OTP identity confirmed; unlock account authorized"},
    )
    assert ap.status_code == 200
    cred = ap.json()["issued_credential_token"]

    # First verify negative RBAC: support_agent attempting unlock resumes into MCP 403 -> ESCALATED!
    rbac_neg = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-D-RBAC-NEG",
            "sender_ref": "ananya.iyer@example.invalid",
            "subject": "Account unlock test",
            "message": "Please unlock my locked out account access.",
            "account_operation": "unlock_account",
            "identity_verified_override": True,
        },
    ).json()
    assert rbac_neg["status"] == "AWAITING_APPROVAL"
    neg_app = rbac_neg["approvals"]["approval_id"]
    neg_cred = client.post(
        f"/api/v1/approvals/{neg_app}/approve",
        headers=sup_hdr,
        json={"note": "Supervisor approved, testing agent1 unauthorized execution"},
    ).json()["issued_credential_token"]
    denied_exec = client.post(
        f"/api/v1/workflows/{rbac_neg['workflow_id']}/resume",
        headers=agent_hdr,
        json={
            "resume_type": "human_approval",
            "approved": True,
            "approval_id": neg_app,
            "credential_token": neg_cred,
        },
    )
    assert denied_exec.status_code == 200
    assert denied_exec.json()["status"] == "ESCALATED"
    assert any(e["event_type"] == "MCP_ACTION_FAILED" for e in denied_exec.json()["operational_events"])

    # Now run authorized supervisor resume cleanly on positive path:
    sup_done = client.post(
        f"/api/v1/workflows/{wf['workflow_id']}/resume",
        headers=sup_hdr,
        json={
            "resume_type": "human_approval",
            "approved": True,
            "approval_id": app_id,
            "credential_token": cred,
        },
    )
    assert sup_done.status_code == 200, sup_done.text
    done = sup_done.json()
    assert done["status"] == "COMPLETED"
    assert done["outcome_type"] == "VERIFIED_RESOLUTION"
    assert done["verification_results"]["matched"] is True
    reply_lower = (done["customer_reply"] or "").lower()
    assert "no passwords, otp codes, or recovery secrets" in reply_lower
    assert "secret" not in str(done["operation_results"][0]["data"].get("secrets_exposed"))

    with sf() as s:
        cust = s.query(SandboxCRMCustomer).filter(SandboxCRMCustomer.customer_id == "CUST-1002").first()
        assert cust is not None and cust.account_status == "ACTIVE"


def test_workflow_e_troubleshooting_confirmation_escalation_multi_intent_and_expired_policy(phase09_env):
    client, _sf, tmp_path = phase09_env
    agent_hdr = login_headers(client, username="agent1@quorum.local")

    # 1. Positive Troubleshooting: cites KB §PM-101, pauses AWAITING_CUSTOMER for confirmation, resolves on confirmed fix
    ts_start = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-E-TS-OK",
            "sender_ref": "priya.nair@example.invalid",
            "subject": "ProBook battery drain & calibration",
            "message": "My ProBook laptop has battery drain and won't charge properly.",
            "identity_verified_override": True,
        },
    )
    assert ts_start.status_code == 201, ts_start.text
    ts = ts_start.json()
    assert ts["status"] == "AWAITING_CUSTOMER"
    assert ts["pending_interrupt"]["reason"] == "troubleshooting_confirmation"
    assert len(ts["pending_interrupt"]["cited_steps"]) >= 1

    ts_done = client.post(
        f"/api/v1/workflows/{ts['workflow_id']}/resume",
        headers=agent_hdr,
        json={
            "resume_type": "customer_clarification",
            "troubleshooting_resolved": True,
            "customer_note": "Battery calibration worked; it charges normally now.",
        },
    )
    assert ts_done.status_code == 200, ts_done.text
    assert ts_done.json()["status"] == "COMPLETED"
    assert ts_done.json()["outcome_type"] == "VERIFIED_RESOLUTION"

    # 2. Failure / Escalation Troubleshooting: unresolved hardware fault escalates cleanly -> ESCALATED (NOT RESOLVED!)
    ts_fail_start = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-E-TS-HW",
            "sender_ref": "priya.nair@example.invalid",
            "subject": "Laptop display flickering issue",
            "message": "My laptop screen is flickering intermittently, how do I troubleshoot?",
            "order_id": "#8841",
            "identity_verified_override": True,
        },
    ).json()
    ts_fail_done = client.post(
        f"/api/v1/workflows/{ts_fail_start['workflow_id']}/resume",
        headers=agent_hdr,
        json={
            "resume_type": "customer_clarification",
            "hardware_fault_confirmed": True,
            "customer_note": "External HDMI works fine while built-in LCD still flickers.",
        },
    )
    assert ts_fail_done.status_code == 200, ts_fail_done.text
    assert ts_fail_done.json()["status"] == "ESCALATED"
    assert ts_fail_done.json()["outcome_type"] == "ESCALATED"

    # 3. Multi-intent ticket: order_tracking succeeds while refund secondary sub-issue stays unresolved -> VERIFIED_PARTIAL_COMPLETION!
    multi = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-MULTI-1",
            "sender_ref": "ananya.iyer@example.invalid",
            "subject": "Track order #8843 shipment TRK-0008843 and refund inquiry",
            "message": "Where is my order #8843 shipment TRK-0008843 tracking status? Also I might ask for a refund if delayed.",
            "order_id": "#8843",
            "identity_verified_override": True,
        },
    )
    assert multi.status_code == 201, multi.text
    m = multi.json()
    assert m["intent"] == "order_tracking"
    assert "refund" in m["secondary_intents"]
    assert m["status"] == "VERIFIED_PARTIAL_COMPLETION"
    assert m["outcome_type"] == "VERIFIED_PARTIAL_COMPLETION"
    assert len(m["sub_issues"]) >= 1
    assert any(s["intent"] == "refund" and s["status"] != "RESOLVED" for s in m["sub_issues"])

    # 4. Expired policy pack fails closed deterministically -> ESCALATED
    exp_yaml = tmp_path / "expired_policy.yaml"
    with open(
        Path(__file__).resolve().parents[2] / "policies" / "quorum_synthetic_v1.yaml", encoding="utf-8"
    ) as f:
        raw_pack = yaml.safe_load(f)
    raw_pack["expires_at"] = "2024-01-01T00:00:00Z"
    exp_yaml.write_text(yaml.safe_dump(raw_pack), encoding="utf-8")

    settings.quorum_synthetic_policy_pack_path = str(exp_yaml)
    exp_res = client.post(
        "/api/v1/workflows/cases",
        headers=agent_hdr,
        json={
            "case_id": "CASE-EXP-PACK-1",
            "sender_ref": "ananya.iyer@example.invalid",
            "subject": "Track order #8843",
            "message": "Where is my order #8843?",
            "order_id": "#8843",
            "identity_verified_override": True,
        },
    )
    assert exp_res.status_code == 201
    assert exp_res.json()["status"] == "ESCALATED"
    assert exp_res.json()["policy_decision"]["rule_id"] == "policy-pack-expired"
