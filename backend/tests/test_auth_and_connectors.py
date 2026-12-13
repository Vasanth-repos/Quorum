from __future__ import annotations

import hashlib
import hmac
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException

from app.config import settings
from app.db.session import session_scope
from app.rag.hybrid import compute_dense_vector
from app.services.auth import AuthUser, create_access_token, decode_access_token
from app.services.connectors import (
    ServiceTimeoutError,
    ServiceUnavailableError,
    WebhookRESTConnector,
)
from app.services.enterprise import _simulated_services


def test_jwt_lifecycle_and_tamper_rejection():
    user = AuthUser(user_id="supervisor-1", role="supervisor", name="Supervisor 1", email="s1@quorum.local")
    token = create_access_token(user, ttl_minutes=10)
    decoded = decode_access_token(token)
    assert decoded.user_id == "supervisor-1"
    assert decoded.role == "supervisor"

    tampered = token[:-4] + ("aaaa" if not token.endswith("aaaa") else "bbbb")
    with pytest.raises(HTTPException):
        decode_access_token(tampered)

    expired = create_access_token(user, ttl_minutes=-1)
    with pytest.raises(HTTPException):
        decode_access_token(expired)


def test_rbac_enforcement_and_auth_required_flag(client, monkeypatch):
    # Login as customer, supervisor, and admin
    cust_tok = client.post("/api/auth/login", json={"username": "priya.nair@example.com"}).json()["access_token"]
    sup_tok = client.post("/api/auth/login", json={"username": "supervisor-1"}).json()["access_token"]
    adm_tok = client.post("/api/auth/login", json={"username": "admin-1"}).json()["access_token"]

    cust_hdr = {"Authorization": f"Bearer {cust_tok}"}
    sup_hdr = {"Authorization": f"Bearer {sup_tok}"}
    adm_hdr = {"Authorization": f"Bearer {adm_tok}"}

    # Customer can read own cases, blocked from supervisor/admin routes
    assert client.get("/api/cases", headers=cust_hdr).status_code == 200
    assert client.get("/api/approvals", headers=cust_hdr).status_code == 403
    assert client.get("/api/chaos", headers=cust_hdr).status_code == 403
    assert client.get("/api/eval", headers=cust_hdr).status_code == 403

    # Supervisor can read approvals & audit, blocked from admin-only chaos & eval
    assert client.get("/api/approvals", headers=sup_hdr).status_code == 200
    assert client.get("/api/audit/verify", headers=sup_hdr).status_code == 200
    assert client.get("/api/chaos", headers=sup_hdr).status_code == 403
    assert client.get("/api/eval", headers=sup_hdr).status_code == 403

    # Admin can access chaos & eval
    assert client.get("/api/chaos", headers=adm_hdr).status_code == 200
    assert client.get("/api/eval", headers=adm_hdr).status_code == 200

    # When quorum_auth_required=True, unauthenticated calls get 401
    monkeypatch.setattr(settings, "quorum_auth_required", True)
    assert client.get("/api/cases").status_code == 401
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers=cust_hdr).status_code == 200


def test_webhook_rest_connector_hmac_and_errors():
    seen_headers: dict[str, str] = {}
    seen_body = b""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_body
        seen_headers.update(dict(request.headers))
        seen_body = request.content
        if request.url.path.endswith("/oms/order"):
            return httpx.Response(200, json={"order_id": "#8841", "order_status": "delivered"})
        if request.url.path.endswith("/billing/invoice"):
            return httpx.Response(503, json={"detail": "down"})
        if request.url.path.endswith("/carrier/tracking"):
            raise httpx.ReadTimeout("timed out")
        return httpx.Response(404)

    connector = WebhookRESTConnector(
        base_url="https://erp.example.com/v1",
        api_key="secret-token",
        hmac_secret="hmac-key",
        transport=httpx.MockTransport(handler),
    )

    with session_scope() as db:
        order = connector.oms_get_order(db, order_id="#8841")
        assert order is not None
        assert order["order_id"] == "#8841"
        expected_sig = hmac.new(b"hmac-key", seen_body, hashlib.sha256).hexdigest()
        assert seen_headers.get("authorization") == "Bearer secret-token"
        assert seen_headers.get("x-quorum-signature") == f"sha256={expected_sig}"

        with pytest.raises(ServiceUnavailableError):
            connector.billing_get_invoice(db, order_id="#8841")

        with pytest.raises(ServiceTimeoutError):
            connector.carrier_get_tracking(db, order_id="#8841")

        # Empty base_url falls back cleanly to SimulatedEnterpriseServices
        fallback_conn = WebhookRESTConnector(base_url="", fallback=_simulated_services)
        cust = fallback_conn.crm_get_customer(db, email="priya.nair@example.com")
        assert cust is not None
        assert cust["source_system"] == "CRM"


def test_dense_vector_and_kb_policy_parity():
    v1 = compute_dense_vector("cracked laptop screen replacement policy")
    v2 = compute_dense_vector("cracked laptop screen replacement policy")
    assert len(v1) == 64
    assert v1 == v2
    assert abs(sum(x * x for x in v1) - 1.0) < 1e-4

    root_dir = Path(__file__).resolve().parents[2]
    backend_dir = root_dir / "backend"
    assert (root_dir / "policy_pack" / "quorum_demo.yaml").read_text(encoding="utf-8") == (
        backend_dir / "policy_pack" / "quorum_demo.yaml"
    ).read_text(encoding="utf-8")
    for fname in ("faqs.md", "policy_clauses.md", "product_docs.md"):
        assert (root_dir / "kb" / fname).read_text(encoding="utf-8") == (
            backend_dir / "kb" / fname
        ).read_text(encoding="utf-8")
