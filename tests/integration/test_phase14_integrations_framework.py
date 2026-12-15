from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from quorum_api import db as api_db
from quorum_api.config import settings
from quorum_api.integrations_db import ConnectorConfigRecord
from quorum_api.integrations_service import (
    clear_connector_transports,
    register_connector_transport,
)
from quorum_api.knowledge import seed_synthetic_kb_pack
from quorum_api.main import create_app
from quorum_api.orchestrator.checkpointer import reset_checkpointer
from quorum_api.resilience import reset_resilience_state
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security.seed import seed_security_directory
from quorum_api.security_db import TenantMembershipRecord


def _auth(client: TestClient, email: str, tenant_id: str = "sandbox-default") -> str:
    r = client.post(
        "/api/v1/auth/token",
        json={
            "grant_type": "password",
            "username": email,
            "password": "QuorumDev!2026",
            "tenant_id": tenant_id,
        },
    )
    assert r.status_code == 200, r.text
    return str(r.json()["access_token"])


@pytest.fixture()
def phase14_client(tmp_path: Path):
    old_url = settings.quorum_database_url
    old_ckpt = settings.quorum_langgraph_checkpoint_path
    old_mode = settings.quorum_llm_mode
    old_anchor = settings.quorum_audit_anchor_path

    db_path = tmp_path / "phase14_integrations.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    settings.quorum_database_url = db_url
    settings.quorum_langgraph_checkpoint_path = str(tmp_path / "phase14_ckpt.sqlite")
    settings.quorum_llm_mode = "test_double"
    settings.quorum_audit_anchor_path = str(tmp_path / "phase14_anchors.ndjson")

    reset_checkpointer()
    reset_resilience_state()
    clear_connector_transports()
    alembic_ini = Path(__file__).resolve().parents[2] / "apps" / "api" / "alembic.ini"
    command.upgrade(Config(str(alembic_ini)), "head")

    eng = api_db.create_db_engine(db_url)
    sf = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    api_db.engine = eng
    api_db.SessionLocal = sf

    with sf() as db:
        seed_security_directory(db)
        seed_sandbox_data(db)
        seed_synthetic_kb_pack(db, tenant_id="sandbox-default")
        seed_synthetic_kb_pack(db, tenant_id="tenant-beta")
        if (
            db.query(TenantMembershipRecord).filter_by(tenant_id="tenant-beta", user_id="USR-SUP-1").first()
            is None
        ):
            db.add(
                TenantMembershipRecord(
                    tenant_id="tenant-beta",
                    user_id="USR-SUP-1",
                    role="supervisor",
                )
            )
            db.commit()

    client = TestClient(create_app())
    try:
        yield client, sf
    finally:
        clear_connector_transports()
        reset_checkpointer()
        eng.dispose()
        settings.quorum_database_url = old_url
        settings.quorum_langgraph_checkpoint_path = old_ckpt
        settings.quorum_llm_mode = old_mode
        settings.quorum_audit_anchor_path = old_anchor


def test_phase14_connector_lifecycle_webhooks_isolation_and_capability_enforcement(
    phase14_client,
) -> None:
    client, sf = phase14_client
    with client:
        beta_admin_tok = _auth(client, "beta.admin@quorum.local", tenant_id="tenant-beta")
        cust_tok = _auth(client, "priya.nair@example.invalid", tenant_id="sandbox-default")
        sup_tok = _auth(client, "supervisor1@quorum.local", tenant_id="sandbox-default")
        admin_tok = _auth(client, "admin1@quorum.local", tenant_id="sandbox-default")

        # 1. RBAC & Environment Isolation
        r_cust = client.get(
            "/api/v1/integrations/connectors",
            headers={"Authorization": f"Bearer {cust_tok}"},
        )
        assert r_cust.status_code == 403

        r_sup_write = client.post(
            "/api/v1/integrations/connectors",
            headers={"Authorization": f"Bearer {sup_tok}"},
            json={
                "domain": "ticketing",
                "provider": "zendesk",
                "environment_mode": "sandbox",
                "base_url": "https://demo.zendesk.com",
                "credentials": {"access_token": "zd_tok_123"},
            },
        )
        assert r_sup_write.status_code == 403

        # Sandbox-default cannot configure production credentials
        r_prod_iso = client.post(
            "/api/v1/integrations/connectors",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={
                "domain": "payments",
                "provider": "stripe",
                "environment_mode": "production",
                "base_url": "https://api.stripe.com",
                "credentials": {"restricted_api_key": "rk_live_blocked"},
            },
        )
        assert r_prod_iso.status_code == 403

        # Sandbox mode rejects live Stripe key prefix
        r_live_in_sb = client.post(
            "/api/v1/integrations/connectors",
            headers={"Authorization": f"Bearer {beta_admin_tok}"},
            json={
                "domain": "payments",
                "provider": "stripe",
                "environment_mode": "sandbox",
                "base_url": "https://api.stripe.com",
                "credentials": {"restricted_api_key": "rk_live_not_allowed"},
            },
        )
        assert r_live_in_sb.status_code == 400

        # 2. Register Zendesk, Shopify, HubSpot, EasyPost in tenant-beta sandbox with MockTransport
        zd_secret = "zd_webhook_secret_beta"

        def zd_mock(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v2/tickets.json" and request.method == "GET":
                cursor = request.url.params.get("page[after]")
                if cursor == "page2":
                    return httpx.Response(
                        200,
                        json={
                            "tickets": [
                                {
                                    "id": 7002,
                                    "subject": "Zendesk synced laptop damage #BETA-101",
                                    "status": "open",
                                    "priority": "high",
                                    "requester_id": "CUST-EXT-2",
                                    "tags": ["order:#BETA-101"],
                                    "created_at": "2026-12-14T11:00:00Z",
                                    "updated_at": "2026-12-14T11:30:00Z",
                                }
                            ],
                            "meta": {"has_more": False, "after_cursor": "end"},
                        },
                    )
                return httpx.Response(
                    200,
                    json={
                        "tickets": [
                            {
                                "id": 7001,
                                "subject": "Zendesk page1 tracking issue",
                                "status": "open",
                                "priority": "normal",
                                "requester_id": "CUST-EXT-1",
                                "tags": [],
                                "created_at": "2026-12-14T10:00:00Z",
                                "updated_at": "2026-12-14T10:30:00Z",
                            }
                        ],
                        "meta": {"has_more": True, "after_cursor": "page2"},
                    },
                )
            return httpx.Response(404)

        def shop_mock(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode())
            q = body["query"]
            if "shop {" in q:
                return httpx.Response(200, json={"data": {"shop": {"id": "1", "name": "Beta Dev Shop"}}})
            if "ListOrders" in q:
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "orders": {
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                                "nodes": [
                                    {
                                        "id": "gid://shopify/Order/9911",
                                        "name": "#SHP-9911",
                                        "createdAt": "2026-12-13T10:00:00Z",
                                        "updatedAt": "2026-12-14T10:00:00Z",
                                        "closedAt": "2026-12-14T10:00:00Z",
                                        "displayFulfillmentStatus": "FULFILLED",
                                        "totalPriceSet": {
                                            "shopMoney": {"amount": "199.50", "currencyCode": "USD"}
                                        },
                                        "customer": {"id": "gid://shopify/Customer/42"},
                                        "shippingAddress": {
                                            "address1": "10 Market St",
                                            "city": "SF",
                                            "zip": "94105",
                                            "country": "US",
                                        },
                                        "lineItems": {
                                            "nodes": [
                                                {
                                                    "id": "li-9",
                                                    "title": "USB-C Dock",
                                                    "sku": "SKU-SHP-1",
                                                    "quantity": 1,
                                                    "originalUnitPriceSet": {
                                                        "shopMoney": {
                                                            "amount": "199.50",
                                                            "currencyCode": "USD",
                                                        }
                                                    },
                                                }
                                            ]
                                        },
                                    }
                                ],
                            }
                        }
                    },
                )
            if "FindDraft" in q:
                return httpx.Response(200, json={"data": {"draftOrders": {"nodes": []}}})
            if "DraftOrderCreate" in q:
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "draftOrderCreate": {
                                "draftOrder": {
                                    "id": "gid://shopify/DraftOrder/301",
                                    "name": "#D301",
                                    "status": "OPEN",
                                    "createdAt": "2026-12-14T12:00:00Z",
                                    "updatedAt": "2026-12-14T12:00:00Z",
                                },
                                "userErrors": [],
                            }
                        }
                    },
                )
            return httpx.Response(404)

        def hs_mock(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "hs-42",
                            "properties": {
                                "email": "beta.cust@example.invalid",
                                "firstname": "Beta",
                                "lastname": "User",
                            },
                            "createdAt": "2026-12-01T00:00:00Z",
                            "updatedAt": "2026-12-14T00:00:00Z",
                        }
                    ]
                },
            )

        register_connector_transport("tenant-beta", "zendesk", httpx.MockTransport(zd_mock))
        register_connector_transport("tenant-beta", "shopify", httpx.MockTransport(shop_mock))
        register_connector_transport("tenant-beta", "hubspot", httpx.MockTransport(hs_mock))

        r_zd = client.post(
            "/api/v1/integrations/connectors",
            headers={"Authorization": f"Bearer {beta_admin_tok}"},
            json={
                "domain": "ticketing",
                "provider": "zendesk",
                "environment_mode": "sandbox",
                "base_url": "https://betadev.zendesk.com",
                "activate_for_domain": True,
                "granted_scopes": ["tickets:read", "tickets:write"],
                "credentials": {"access_token": "zd_tok_beta_9999", "webhook_secret": zd_secret},
            },
        )
        assert r_zd.status_code == 201, r_zd.text
        zd_id = r_zd.json()["connector_id"]
        assert "zd_tok_beta_9999" not in json.dumps(r_zd.json())
        assert r_zd.json()["credential_hints"]["access_token"] == "zd_***9999"

        # Verify Fernet encryption stored at rest in DB
        with sf() as db:
            db_rec = db.query(ConnectorConfigRecord).filter_by(connector_id=zd_id).one()
            assert db_rec.encrypted_credentials is not None
            assert db_rec.encrypted_credentials.startswith("enc:v1:")
            assert "zd_tok_beta_9999" not in db_rec.encrypted_credentials

        # Test connection + paginated incremental sync -> creates real Quorum tickets
        r_test_zd = client.post(
            f"/api/v1/integrations/connectors/{zd_id}/test",
            headers={"Authorization": f"Bearer {beta_admin_tok}"},
        )
        assert r_test_zd.status_code == 200 and r_test_zd.json()["healthy"] is True

        r_sync_zd = client.post(
            f"/api/v1/integrations/connectors/{zd_id}/sync",
            headers={"Authorization": f"Bearer {beta_admin_tok}"},
            json={"max_pages": 5, "page_size": 1},
        )
        assert r_sync_zd.status_code == 200
        sync_body = r_sync_zd.json()
        assert sync_body["status"] == "SUCCEEDED"
        assert sync_body["records_fetched"] == 2
        assert sync_body["cases_created"] == 2
        assert sync_body["cursor_after"] == "end"

        # 3. Signed Webhook Verification, Replay Protection & Deduplication
        wh_payload = json.dumps(
            {
                "id": "zd-wh-evt-55",
                "type": "ticket.created",
                "detail": {
                    "id": 7099,
                    "subject": "Webhook inbound damaged charger",
                    "description": "Charger broken in box for #SHP-9911",
                    "requester": {"email": "beta.wh@example.invalid"},
                    "status": "new",
                },
            }
        ).encode("utf-8")
        ts = str(int(time.time()))
        good_sig = base64.b64encode(
            hmac.new(zd_secret.encode(), ts.encode() + wh_payload, hashlib.sha256).digest()
        ).decode()

        # Invalid signature rejected 401
        r_bad_wh = client.post(
            "/api/v1/integrations/webhooks/tenant-beta/zendesk",
            headers={"X-Zendesk-Webhook-Signature": "invalid", "X-Zendesk-Webhook-Signature-Timestamp": ts},
            content=wh_payload,
        )
        assert r_bad_wh.status_code == 401

        # Valid signature accepted -> creates Quorum ticket
        r_good_wh = client.post(
            "/api/v1/integrations/webhooks/tenant-beta/zendesk",
            headers={"X-Zendesk-Webhook-Signature": good_sig, "X-Zendesk-Webhook-Signature-Timestamp": ts},
            content=wh_payload,
        )
        assert r_good_wh.status_code == 200
        wh_data = r_good_wh.json()
        assert wh_data["processing_status"] == "PROCESSED"
        assert wh_data["linked_ticket_id"] is not None

        # Duplicate webhook event safely deduplicated
        r_dup_wh = client.post(
            "/api/v1/integrations/webhooks/tenant-beta/zendesk",
            headers={"X-Zendesk-Webhook-Signature": good_sig, "X-Zendesk-Webhook-Signature-Timestamp": ts},
            content=wh_payload,
        )
        assert r_dup_wh.status_code == 200
        assert r_dup_wh.json()["duplicate"] is True
        assert r_dup_wh.json()["processing_status"] == "DUPLICATE"

        # 4. Live Connector Swap (Shopify OMS + HubSpot CRM) without modifying agent logic
        r_shop = client.post(
            "/api/v1/integrations/connectors",
            headers={"Authorization": f"Bearer {beta_admin_tok}"},
            json={
                "domain": "oms",
                "provider": "shopify",
                "environment_mode": "sandbox",
                "base_url": "https://beta-shop.myshopify.com",
                "activate_for_domain": True,
                "granted_scopes": ["read_orders", "write_orders", "read_draft_orders", "write_draft_orders"],
                "credentials": {"access_token": "shpat_beta_1234", "client_secret": "shpss_beta"},
            },
        )
        assert r_shop.status_code == 201

        # MCP OMS lookup seamlessly queries Shopify Admin GraphQL without agent code changes
        r_mcp_oms = client.post(
            "/api/v1/mcp/tools/invoke",
            headers={"Authorization": f"Bearer {beta_admin_tok}"},
            json={
                "agent_id": "retrieval",
                "case_id": "CASE-BETA-1",
                "workflow_id": "WF-BETA-1",
                "tool_name": "oms_get_order",
                "arguments": {"order_id": "#SHP-9911"},
                "idempotency_key": "idem-beta-oms-read-1",
            },
        )
        assert r_mcp_oms.status_code == 200, r_mcp_oms.text
        assert r_mcp_oms.json()["data"]["provider"] == "shopify"
        assert r_mcp_oms.json()["data"]["total_minor"] == 19950

        # Retrieval endpoint also pulls seamlessly from active Shopify connector
        r_ret = client.post(
            "/api/v1/retrieval/gather",
            headers={"Authorization": f"Bearer {beta_admin_tok}"},
            json={
                "case_id": "CASE-BETA-1",
                "order_id": "#SHP-9911",
                "query": "replacement eligibility",
                "identity_verified": True,
            },
        )
        assert r_ret.status_code == 200, r_ret.text
        oms_facts = [f for f in r_ret.json()["facts"] if f["source"] == "oms"]
        assert oms_facts and oms_facts[0]["provenance"] == "external_shopify"
        assert oms_facts[0]["data"]["total_minor"] == 19950

        # 5. Capability Limitation Enforcement (HubSpot CRM lacks native idempotency -> automated write blocked)
        r_hs = client.post(
            "/api/v1/integrations/connectors",
            headers={"Authorization": f"Bearer {beta_admin_tok}"},
            json={
                "domain": "crm",
                "provider": "hubspot",
                "environment_mode": "sandbox",
                "base_url": "https://api.hubapi.com",
                "activate_for_domain": True,
                "granted_scopes": ["crm.objects.contacts.read", "crm.objects.contacts.write"],
                "credentials": {"access_token": "hs_tok_beta_5555"},
            },
        )
        assert r_hs.status_code == 201
        assert r_hs.json()["capabilities"]["supports_idempotency"] is False

        # Mint policy + approval token for T2 crm_update_account_access, then verify MCP gateway blocks unsafe automated write
        r_pol = client.post(
            "/api/v1/policy/evaluate",
            headers={"Authorization": f"Bearer {beta_admin_tok}"},
            json={
                "case_id": "CASE-BETA-HS",
                "intent_category": "account_access",
                "proposed_action": "open_ownership_review",
                "action_parameters": {"customer_id": "hs-42", "operation": "unlock_account"},
                "facts": {"identity_verified": True, "account_status": "LOCKED"},
            },
        )
        assert r_pol.status_code in (200, 201)
        dec_id = r_pol.json()["decision_id"]

        r_app = client.post(
            "/api/v1/approvals",
            headers={"Authorization": f"Bearer {beta_admin_tok}"},
            json={
                "decision_id": dec_id,
                "action_parameters": {"customer_id": "hs-42", "operation": "unlock_account"},
                "before_preview": {"account_status": "LOCKED"},
                "after_preview": {"account_status": "ACTIVE"},
            },
        )
        assert r_app.status_code == 201, r_app.text
        app_id = r_app.json()["approval_id"]
        beta_sup_tok = _auth(client, "supervisor1@quorum.local", tenant_id="tenant-beta")
        r_dec = client.post(
            f"/api/v1/approvals/{app_id}/approve",
            headers={"Authorization": f"Bearer {beta_sup_tok}"},
            json={"note": "Testing capability restriction"},
        )
        assert r_dec.status_code == 200, r_dec.text
        cred_tok = r_dec.json()["issued_credential_token"]

        r_hs_write = client.post(
            "/api/v1/mcp/tools/invoke",
            headers={"Authorization": f"Bearer {beta_admin_tok}"},
            json={
                "agent_id": "executor",
                "case_id": "CASE-BETA-HS",
                "workflow_id": "WF-BETA-HS",
                "tool_name": "crm_update_account_access",
                "arguments": {
                    "customer_id": "hs-42",
                    "ticket_id": "TKT-BETA-HS",
                    "operation": "unlock_account",
                    "reason": "Unlock",
                },
                "idempotency_key": "idem-hs-write-1",
                "policy_decision_id": dec_id,
                "approval_id": app_id,
                "credential_token": cred_tok,
            },
        )
        assert r_hs_write.status_code == 409, r_hs_write.text
        assert "lacks safe write idempotency" in r_hs_write.json()["error"]["message"]

        # 6. Provider failure handling & reconciliation endpoint
        def zd_fail(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, text="Upstream down")

        register_connector_transport("tenant-beta", "zendesk", httpx.MockTransport(zd_fail))
        r_fail_sync = client.post(
            f"/api/v1/integrations/connectors/{zd_id}/sync",
            headers={"Authorization": f"Bearer {beta_admin_tok}"},
            json={"max_pages": 1, "page_size": 1},
        )
        assert r_fail_sync.status_code == 200
        assert r_fail_sync.json()["status"] == "FAILED"

        r_rec = client.post(
            "/api/v1/integrations/reconcile",
            headers={"Authorization": f"Bearer {beta_admin_tok}"},
        )
        assert r_rec.status_code == 200
        assert r_rec.json()["checked_connectors"] == 3
        _ = settings
