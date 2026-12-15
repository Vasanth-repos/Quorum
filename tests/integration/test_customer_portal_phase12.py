from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker
from starlette.websockets import WebSocketDisconnect

from quorum_api import db as api_db
from quorum_api.config import settings
from quorum_api.knowledge import seed_synthetic_kb_pack
from quorum_api.main import create_app
from quorum_api.orchestrator.checkpointer import reset_checkpointer
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security.otp import get_default_otp_delivery
from quorum_api.security.seed import seed_security_directory
from tests.conftest import login_headers


@pytest.fixture()
def phase12_env(tmp_path: Path):
    old_url = settings.quorum_database_url
    old_ckpt = settings.quorum_langgraph_checkpoint_path
    old_mode = settings.quorum_llm_mode
    old_anchor = settings.quorum_audit_anchor_path

    db_path = tmp_path / "phase12_portal.db"
    ckpt_path = tmp_path / "phase12_checkpoints.sqlite"
    db_url = f"sqlite:///{db_path.as_posix()}"

    settings.quorum_database_url = db_url
    settings.quorum_langgraph_checkpoint_path = str(ckpt_path)
    settings.quorum_llm_mode = "test_double"
    settings.quorum_audit_anchor_path = str(tmp_path / "phase12_anchors.ndjson")

    reset_checkpointer()
    get_default_otp_delivery().clear()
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
        get_default_otp_delivery().clear()
        reset_checkpointer()
        eng.dispose()
        settings.quorum_database_url = old_url
        settings.quorum_langgraph_checkpoint_path = old_ckpt
        settings.quorum_llm_mode = old_mode
        settings.quorum_audit_anchor_path = old_anchor


def test_portal_customer_journey_clarification_attachment_approval_receipt_feedback_reopen(
    phase12_env,
) -> None:
    client, _sf = phase12_env
    priya_hdr = login_headers(client, username="priya.nair@example.invalid")
    rohan_hdr = login_headers(client, username="rohan.mehta@example.invalid")
    sup_hdr = login_headers(client, username="supervisor1@quorum.local")
    admin_hdr = login_headers(client, username="admin1@quorum.local")

    # 1. Account & Orders strictly scoped to Priya (CUST-1001)
    acct = client.get("/api/v1/portal/account", headers=priya_hdr)
    assert acct.status_code == 200
    assert acct.json()["customer_id"] == "CUST-1001"

    orders = client.get("/api/v1/portal/orders", headers=priya_hdr)
    assert orders.status_code == 200
    order_ids = {o["order_id"] for o in orders.json()}
    assert "#8841" in order_ids
    assert "#8842" not in order_ids  # Rohan's order is isolated

    # 2. OTP Verification via CRM contact on file (plaintext never exposed over API)
    otp_ch = client.post(
        "/api/v1/identity/otp/challenge",
        headers=priya_hdr,
        json={"customer_id": "CUST-1001", "channel": "email"},
    )
    assert otp_ch.status_code == 201
    assert "otp_code" not in otp_ch.json()
    sent_otp = get_default_otp_delivery().sent_messages[-1]["otp_code"]
    otp_ver = client.post(
        "/api/v1/identity/otp/verify",
        headers=priya_hdr,
        json={"challenge_id": otp_ch.json()["challenge_id"], "otp_code": sent_otp},
    )
    assert otp_ver.status_code == 200
    assert otp_ver.json()["verified"] is True

    # 3. Customer cannot submit another customer's order ID
    cross = client.post(
        "/api/v1/portal/cases",
        headers=priya_hdr,
        json={
            "order_id": "#8842",
            "category": "damaged_item",
            "subject": "Wrong order test",
            "message": "Trying to access another customer's order.",
            "channel": "web_form",
        },
    )
    assert cross.status_code == 403

    # 4. Priya submits damaged laptop case for #8841 without damage details -> AWAITING_CUSTOMER clarification
    created = client.post(
        "/api/v1/portal/cases",
        headers=priya_hdr,
        json={
            "order_id": "#8841",
            "category": "damaged_item",
            "subject": "Damaged laptop in #8841",
            "message": "My order #8841 arrived damaged and I need a replacement.",
            "channel": "web_form",
        },
    )
    assert created.status_code == 201, created.text
    c_data = created.json()
    wf_id = c_data["workflow_id"]
    assert c_data["status"] == "AWAITING_CUSTOMER"
    assert c_data["can_submit_clarification"] is True
    assert c_data["clarification_question"]

    # Rohan cannot view Priya's portal case
    assert client.get(f"/api/v1/portal/cases/{wf_id}", headers=rohan_hdr).status_code == 403

    # 5. Secure attachment upload: valid PNG passes scan -> CLEAN; malware payload rejected -> 422
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"clean-photo-evidence"
    att_ok = client.post(
        f"/api/v1/portal/cases/{wf_id}/attachments",
        headers=priya_hdr,
        files={"file": ("damage.png", png_bytes, "image/png")},
    )
    assert att_ok.status_code == 201, att_ok.text
    assert att_ok.json()["scan_status"] == "CLEAN"

    eicar_txt = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
    att_bad = client.post(
        f"/api/v1/portal/cases/{wf_id}/attachments",
        headers=priya_hdr,
        files={"file": ("bad.txt", eicar_txt, "text/plain")},
    )
    assert att_bad.status_code == 422

    # 6. Priya submits clarification response -> transitions to AWAITING_APPROVAL (customer-safe banner)
    clarified = client.post(
        f"/api/v1/portal/cases/{wf_id}/clarify",
        headers=priya_hdr,
        json={"message": "The screen is cracked and hinge is bent as shown in the photo."},
    )
    assert clarified.status_code == 200, clarified.text
    clar_data = clarified.json()
    assert clar_data["status"] == "AWAITING_APPROVAL"
    assert clar_data["approval_pending"] is True
    assert clar_data["approval_summary"]["status"] == "AWAITING_APPROVAL"
    # Never expose internal credentials, prompts, or agent plan internals
    raw_text = clarified.text
    assert "credential_token" not in raw_text
    assert "proposed_plan" not in raw_text
    assert "parameters_hash" not in raw_text

    # 7. Specialist (Supervisor) inspects & approves internal workflow -> Verifier creates Replacement + Proof Receipt
    staff_wf = client.get(f"/api/v1/workflows/{wf_id}", headers=sup_hdr)
    assert staff_wf.status_code == 200
    app_id = staff_wf.json()["approvals"]["approval_id"]
    ap1 = client.post(
        f"/api/v1/approvals/{app_id}/approve",
        headers=sup_hdr,
        json={"note": "Supervisor verified damage photo"},
    )
    assert ap1.status_code == 200
    cred = ap1.json().get("issued_credential_token")
    if not cred:
        ap2 = client.post(
            f"/api/v1/approvals/{app_id}/approve",
            headers=admin_hdr,
            json={"note": "Admin co-approve"},
        )
        assert ap2.status_code == 200
        cred = ap2.json()["issued_credential_token"]

    resumed = client.post(
        f"/api/v1/workflows/{wf_id}/resume",
        headers=sup_hdr,
        json={
            "resume_type": "human_approval",
            "approved": True,
            "approval_id": app_id,
            "credential_token": cred,
        },
    )
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "COMPLETED"

    # 8. Priya views verified action summary + customer-safe proof receipt
    done = client.get(f"/api/v1/portal/cases/{wf_id}", headers=priya_hdr)
    assert done.status_code == 200
    done_data = done.json()
    assert done_data["status"] == "COMPLETED"
    assert done_data["has_proof_receipt"] is True
    assert done_data["proof_receipt"]["receipt_id"].startswith("RCP-")
    assert done_data["verified_actions"][0]["reference_id"].startswith("REP-")
    assert "approver_1_user_id" not in done.text

    # 9. Customer feedback + Case reopening
    fb = client.post(
        f"/api/v1/portal/cases/{wf_id}/feedback",
        headers=priya_hdr,
        json={"rating": 5, "resolved_confirmed": True, "comment": "Replacement approved smoothly."},
    )
    assert fb.status_code == 201
    assert fb.json()["rating"] == 5

    reopened = client.post(
        f"/api/v1/portal/cases/{wf_id}/reopen",
        headers=priya_hdr,
        json={"reason": "Replacement tracking status has not updated yet, checking delivery ETA."},
    )
    assert reopened.status_code == 200
    assert reopened.json()["reopened_count"] >= 1


def test_portal_websocket_authentication_and_heartbeat(phase12_env) -> None:
    client, _sf = phase12_env
    priya_token = login_headers(client, username="priya.nair@example.invalid")["Authorization"].split(" ", 1)[
        1
    ]

    # Missing/invalid token must be rejected
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/v1/portal/ws?token=invalid-jwt"):
            pass

    # Valid customer token connects cleanly and supports ping/pong
    with client.websocket_connect(f"/api/v1/portal/ws?token={priya_token}") as ws:
        conn_msg = ws.receive_json()
        assert conn_msg["type"] == "connected"
        assert conn_msg["customer_id"] == "CUST-1001"
        ws.send_json({"type": "ping"})
        pong_msg = ws.receive_json()
        assert pong_msg["type"] == "pong"
