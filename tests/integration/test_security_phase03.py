from __future__ import annotations

import json
import logging
from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from quorum_integrations import EICAR_SIGNATURE, S3StorageClient
from sqlalchemy.orm import sessionmaker

from quorum_api import db as api_db
from quorum_api.config import ApiSettings, settings
from quorum_api.db import utcnow
from quorum_api.logging import JsonLogFormatter
from quorum_api.main import create_app
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security import attachments as att_mod
from quorum_api.security.otp import get_default_otp_delivery
from quorum_api.security.pii import redact_pii_text
from quorum_api.security.seed import seed_security_directory
from quorum_api.security_db import OTPChallengeRecord, SecurityAuditEventRecord
from tests.conftest import login_headers


@pytest.fixture()
def phase03_env(tmp_path: Path):
    old_url = settings.quorum_database_url
    db_path = tmp_path / "phase03_sec.db"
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
    get_default_otp_delivery().clear()
    try:
        yield client, sf
    finally:
        get_default_otp_delivery().clear()
        eng.dispose()
        settings.quorum_database_url = old_url


def test_oidc_discovery_jwks_and_no_unauth_bypass(phase03_env):
    client, _sf = phase03_env
    disc = client.get("/.well-known/openid-configuration")
    assert disc.status_code == 200
    assert "RS256" in disc.json()["id_token_signing_alg_values_supported"]

    jwks = client.get("/api/v1/auth/jwks.json")
    assert jwks.status_code == 200
    assert len(jwks.json()["keys"]) == 1

    # No auth bypass exists on protected endpoints
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/sandbox/crm/customers").status_code == 401
    assert client.get("/api/v1/audit/security-events").status_code == 401


def test_customer_isolation_cross_tenant_denial_and_rbac_matrix(phase03_env):
    client, sf = phase03_env

    priya_hdr = login_headers(client, username="priya.nair@example.invalid")
    agent_hdr = login_headers(client, username="agent1@quorum.local")
    sup_hdr = login_headers(client, username="supervisor1@quorum.local")
    fin_hdr = login_headers(client, username="finance1@quorum.local")
    aud_hdr = login_headers(client, username="auditor1@quorum.local")
    adm_hdr = login_headers(client, username="admin1@quorum.local")
    beta_hdr = login_headers(client, username="beta.admin@quorum.local", tenant_id="tenant-beta")

    # 1. Customer cannot access another customer's CRM, OMS order, Billing invoice, Carrier, or Ticket
    assert client.get("/api/v1/sandbox/crm/customers/CUST-1001", headers=priya_hdr).status_code == 200
    assert client.get("/api/v1/sandbox/crm/customers/CUST-1002", headers=priya_hdr).status_code == 403
    assert client.get("/api/v1/sandbox/oms/orders/%238842", headers=priya_hdr).status_code == 403
    assert client.get("/api/v1/sandbox/billing/invoices/INV-8842", headers=priya_hdr).status_code == 403
    assert client.get("/api/v1/sandbox/carrier/shipments/TRK-8842", headers=priya_hdr).status_code == 403
    assert client.get("/api/v1/sandbox/ticketing/tickets/TKT-0002", headers=priya_hdr).status_code == 403

    # 2. Cross-tenant access denied (beta tenant admin attempting to access sandbox-default)
    cross_hdr = {**beta_hdr, "X-Tenant-ID": "sandbox-default"}
    assert client.get("/api/v1/sandbox/crm/customers", headers=cross_hdr).status_code == 403
    assert (
        client.get(
            "/api/v1/sandbox/crm/customers",
            headers=beta_hdr,
            params={"tenant_id": "sandbox-default"},
        ).status_code
        == 403
    )

    # 3. Minimal scoped customer view for Support Agent & Auditor (no full email/phone/identity_refs)
    agent_crm = client.get("/api/v1/sandbox/crm/customers/CUST-1001", headers=agent_hdr)
    assert agent_crm.status_code == 200
    agent_body = agent_crm.json()
    assert "email_masked" in agent_body
    assert "identity_refs" not in agent_body
    assert "priya.nair@example.invalid" not in json.dumps(agent_body)

    sup_crm = client.get("/api/v1/sandbox/crm/customers/CUST-1001", headers=sup_hdr)
    assert sup_crm.status_code == 200
    assert sup_crm.json()["email"] == "priya.nair@example.invalid"

    # 4. Unauthorized users cannot approve consequential actions; Auditor is strictly read-only
    draft = client.post(
        "/api/v1/sandbox/payments/refund-drafts",
        headers={**agent_hdr, "Idempotency-Key": "rbac-draft-1"},
        json={
            "order_id": "#8845",
            "invoice_id": "INV-8845",
            "ticket_id": "TKT-0005",
            "customer_id": "CUST-1004",
            "amount_minor": 1850000,
            "currency": "INR",
            "reason": "RBAC approval test",
            "requires_second_approver": False,
        },
    )
    assert draft.status_code == 201
    refund_id = draft.json()["refund_id"]

    # Customer, Support Agent, Supervisor, and Auditor cannot approve payment draft
    for bad_hdr in (priya_hdr, agent_hdr, sup_hdr, aud_hdr):
        resp = client.patch(
            f"/api/v1/sandbox/payments/refund-drafts/{refund_id}/status",
            headers={**bad_hdr, "Idempotency-Key": "rbac-apr-try"},
            json={
                "status": "APPROVED_FOR_EXTERNAL_RELEASE",
                "approver_id": "unauthorized",
                "expected_version": 1,
            },
        )
        assert resp.status_code == 403

    # Auditor cannot mutate tickets either
    assert (
        client.post(
            "/api/v1/sandbox/ticketing/tickets/TKT-8841-WEB/transition",
            headers={**aud_hdr, "Idempotency-Key": "aud-write-1"},
            json={"to_status": "INVESTIGATING", "actor": "auditor", "reason": "test", "expected_version": 1},
        ).status_code
        == 403
    )

    # Finance Approver succeeds
    ok_fin = client.patch(
        f"/api/v1/sandbox/payments/refund-drafts/{refund_id}/status",
        headers={**fin_hdr, "Idempotency-Key": "rbac-apr-fin"},
        json={
            "status": "APPROVED_FOR_EXTERNAL_RELEASE",
            "approver_id": "finance1@quorum.local",
            "expected_version": 1,
        },
    )
    assert ok_fin.status_code == 200
    assert ok_fin.json()["status"] == "APPROVED_FOR_EXTERNAL_RELEASE"

    # Security audit events recorded for logins, denied accesses, and privileged actions
    audit_resp = client.get("/api/v1/audit/security-events", headers=aud_hdr)
    assert audit_resp.status_code == 200
    event_types = {e["event_type"] for e in audit_resp.json()["items"]}
    assert {"LOGIN_SUCCESS", "ACCESS_DENIED", "PRIVILEGED_ACTION"}.issubset(event_types)

    # Tenant Admin can also inspect audit events
    assert client.get("/api/v1/audit/security-events", headers=adm_hdr).status_code == 200
    with sf() as s:
        assert (
            s.query(SecurityAuditEventRecord).filter(SecurityAuditEventRecord.outcome == "DENIED").count()
            >= 3
        )


def test_otp_crm_contact_expiration_replay_rate_limit_and_max_attempts(phase03_env):
    client, sf = phase03_env
    priya_hdr = login_headers(client, username="priya.nair@example.invalid")
    agent_hdr = login_headers(client, username="agent1@quorum.local")
    sink = get_default_otp_delivery()

    # Unverified phone on CUST-1005 (idx=4 has phone_verified=False) must be rejected
    unverified = client.post(
        "/api/v1/identity/otp/challenge",
        headers=agent_hdr,
        json={"customer_id": "CUST-1005", "channel": "sms"},
    )
    assert unverified.status_code == 409

    # Customer cannot issue OTP for another customer
    assert (
        client.post(
            "/api/v1/identity/otp/challenge",
            headers=priya_hdr,
            json={"customer_id": "CUST-1002", "channel": "email"},
        ).status_code
        == 403
    )

    # 1. Valid OTP issue -> delivered strictly to CRM email on file -> verify -> replay prevented
    ch1 = client.post(
        "/api/v1/identity/otp/challenge",
        headers=priya_hdr,
        json={"customer_id": "CUST-1001", "channel": "email"},
    )
    assert ch1.status_code == 201
    ch1_id = ch1.json()["challenge_id"]
    sent_code = sink.sent_messages[-1]["otp_code"]
    assert sink.sent_messages[-1]["destination"] == "priya.nair@example.invalid"

    v_ok = client.post(
        "/api/v1/identity/otp/verify",
        headers=priya_hdr,
        json={"challenge_id": ch1_id, "otp_code": sent_code},
    )
    assert v_ok.status_code == 200
    assert v_ok.json()["verified"] is True

    # Replay of consumed challenge -> 409
    v_replay = client.post(
        "/api/v1/identity/otp/verify",
        headers=priya_hdr,
        json={"challenge_id": ch1_id, "otp_code": sent_code},
    )
    assert v_replay.status_code == 409

    # 2. Max 3 failed attempts -> locks and sets escalated=True
    ch2 = client.post(
        "/api/v1/identity/otp/challenge",
        headers=priya_hdr,
        json={"customer_id": "CUST-1001", "channel": "email"},
    )
    assert ch2.status_code == 201
    ch2_id = ch2.json()["challenge_id"]

    for idx in range(3):
        attempt = client.post(
            "/api/v1/identity/otp/verify",
            headers=priya_hdr,
            json={"challenge_id": ch2_id, "otp_code": "000000"},
        )
        assert attempt.status_code == 200
        assert attempt.json()["verified"] is False
        if idx == 2:
            assert attempt.json()["escalated"] is True
            assert attempt.json()["remaining_attempts"] == 0

    locked = client.post(
        "/api/v1/identity/otp/verify",
        headers=priya_hdr,
        json={"challenge_id": ch2_id, "otp_code": sink.sent_messages[-1]["otp_code"]},
    )
    assert locked.status_code == 423

    # 3. Expiration check
    ch3 = client.post(
        "/api/v1/identity/otp/challenge",
        headers=priya_hdr,
        json={"customer_id": "CUST-1001", "channel": "email"},
    )
    assert ch3.status_code == 201
    ch3_id = ch3.json()["challenge_id"]
    with sf() as s:
        rec = s.query(OTPChallengeRecord).filter(OTPChallengeRecord.challenge_id == ch3_id).one()
        rec.expires_at = utcnow() - timedelta(seconds=10)
        s.commit()

    expired = client.post(
        "/api/v1/identity/otp/verify",
        headers=priya_hdr,
        json={"challenge_id": ch3_id, "otp_code": sink.sent_messages[-1]["otp_code"]},
    )
    assert expired.status_code == 410

    # 4. Rate limit check (4th challenge in window -> 429)
    ch4 = client.post(
        "/api/v1/identity/otp/challenge",
        headers=priya_hdr,
        json={"customer_id": "CUST-1001", "channel": "email"},
    )
    assert ch4.status_code == 429


def test_presidio_pii_redaction_and_log_scrubbing(phase03_env):
    client, _sf = phase03_env
    hdr = login_headers(client, username="agent1@quorum.local")

    raw = "Contact priya.nair@example.invalid or +91-90000-01001; PAN ABCDE1234F token qrm_tok_secretvalue123"
    redacted = redact_pii_text(raw)
    assert "priya.nair@example.invalid" not in redacted
    assert "90000-01001" not in redacted
    assert "ABCDE1234F" not in redacted
    assert "qrm_tok_secretvalue123" not in redacted

    api_red = client.post("/api/v1/privacy/redact", headers=hdr, json={"text": raw})
    assert api_red.status_code == 200
    assert "priya.nair@example.invalid" not in api_red.json()["redacted_text"]

    # Ordinary JSON logs must scrub PII and secret fields automatically
    formatter = JsonLogFormatter(service_name="quorum-api")
    log_rec = logging.LogRecord(
        name="quorum.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="User email priya.nair@example.invalid phone +91-90000-01001",
        args=(),
        exc_info=None,
    )
    log_rec.extra_fields = {"otp_code": "123456", "note": "Reach priya.nair@example.invalid"}  # type: ignore[attr-defined]
    rendered = formatter.format(log_rec)
    parsed = json.loads(rendered)
    assert "priya.nair@example.invalid" not in rendered
    assert "123456" not in rendered
    assert parsed["otp_code"] == "[REDACTED]"


def test_attachment_validation_malware_quarantine_and_s3_storage(phase03_env, monkeypatch):
    client, _sf = phase03_env
    priya_hdr = login_headers(client, username="priya.nair@example.invalid")
    stored_objects: dict[str, bytes] = {}

    class _MemoryS3(S3StorageClient):
        def __init__(self) -> None:
            pass

        def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
            stored_objects[key] = data
            return key

    monkeypatch.setattr(att_mod, "_default_s3_client", lambda: _MemoryS3())

    # Valid PNG upload on own ticket TKT-8841-WEB
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake_png_body"
    ok_up = client.post(
        "/api/v1/attachments",
        headers=priya_hdr,
        data={"ticket_id": "TKT-8841-WEB"},
        files={"file": ("evidence.png", png_bytes, "image/png")},
    )
    assert ok_up.status_code == 201
    assert ok_up.json()["scan_status"] == "CLEAN"
    assert ok_up.json()["s3_key"].startswith("tenants/sandbox-default/tickets/TKT-8841-WEB/")

    # Customer cannot upload to another customer's ticket
    assert (
        client.post(
            "/api/v1/attachments",
            headers=priya_hdr,
            data={"ticket_id": "TKT-0002"},
            files={"file": ("evidence.png", png_bytes, "image/png")},
        ).status_code
        == 403
    )

    # Unsupported MIME rejected (415)
    assert (
        client.post(
            "/api/v1/attachments",
            headers=priya_hdr,
            data={"ticket_id": "TKT-8841-WEB"},
            files={"file": ("script.sh", b"#!/bin/sh\nid", "application/x-sh")},
        ).status_code
        == 415
    )

    # EICAR test signature quarantined (201 with QUARANTINED status + quarantine S3 prefix)
    eicar_up = client.post(
        "/api/v1/attachments",
        headers=priya_hdr,
        data={"ticket_id": "TKT-8841-WEB"},
        files={"file": ("suspicious.txt", EICAR_SIGNATURE, "text/plain")},
    )
    assert eicar_up.status_code == 201
    assert eicar_up.json()["scan_status"] == "QUARANTINED"
    assert eicar_up.json()["s3_key"].startswith("quarantine/tenants/sandbox-default/")

    # Spoofed magic bytes (EXE header inside .png) quarantined
    spoof_up = client.post(
        "/api/v1/attachments",
        headers=priya_hdr,
        data={"ticket_id": "TKT-8841-WEB"},
        files={"file": ("spoof.png", b"MZ\x90\x00not_a_png", "image/png")},
    )
    assert spoof_up.status_code == 201
    assert spoof_up.json()["scan_status"] == "QUARANTINED"


def test_cookie_session_csrf_protection_and_production_posture(phase03_env):
    client, _sf = phase03_env

    # Login requesting HttpOnly cookie + CSRF token
    login = client.post(
        "/api/v1/auth/token",
        json={
            "username": "agent1@quorum.local",
            "password": "QuorumDev!2026",
            "tenant_id": "sandbox-default",
            "issue_cookie": True,
        },
    )
    assert login.status_code == 200
    csrf = login.json()["csrf_token"]
    assert csrf

    # Unsafe POST using cookie without X-CSRF-Token is blocked (403)
    no_csrf = client.post(
        "/api/v1/sandbox/ticketing/tickets",
        headers={"Idempotency-Key": "csrf-test-1"},
        json={"subject": "CSRF check", "message": "hello"},
    )
    assert no_csrf.status_code == 403

    # With valid X-CSRF-Token it succeeds
    with_csrf = client.post(
        "/api/v1/sandbox/ticketing/tickets",
        headers={"Idempotency-Key": "csrf-test-2", "X-CSRF-Token": csrf},
        json={"subject": "CSRF check", "message": "hello"},
    )
    assert with_csrf.status_code == 201

    # Logout revokes session
    out = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert out.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401

    # Production posture guard rejects local_dev OIDC / wildcard CORS / insecure cookies
    bad_prod = ApiSettings(quorum_env="production")
    with pytest.raises(RuntimeError):
        bad_prod.validate_production_posture()
