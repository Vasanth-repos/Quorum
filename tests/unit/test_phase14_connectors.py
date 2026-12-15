from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

import httpx
import pytest
from fastapi import HTTPException
from quorum_contracts import (
    OMSAddressUpdateRequest,
    OMSReplacementCreateRequest,
    PaymentRefundDraftCreateRequest,
    SandboxTicketCreateRequest,
    SandboxTicketTransitionRequest,
)
from quorum_integrations.connectors import (
    ConnectorAuthError,
    ConnectorRateLimitError,
    EasyPostCarrierConnector,
    HubSpotCRMConnector,
    ResendEmailConnector,
    ShopifyAdminOMSConnector,
    StripePaymentsSandboxConnector,
    WebhookVerificationError,
    ZendeskTicketingConnector,
)

from quorum_api.integrations_service.vault import (
    build_credential_hints,
    decrypt_credentials,
    encrypt_credentials,
    validate_least_privilege_scopes,
)


def test_zendesk_connector_pagination_oauth_rate_limit_and_hmac() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}?{request.url.query.decode()}")
        if request.url.path == "/oauth/tokens":
            return httpx.Response(
                200,
                json={
                    "access_token": "zd_tok_new",
                    "refresh_token": "zd_ref_rotated",
                    "expires_in": 1800,
                    "token_type": "Bearer",
                    "scope": "tickets:read tickets:write",
                },
            )
        if request.url.path == "/api/v2/tickets.json" and request.method == "GET":
            after = request.url.params.get("page[after]")
            if after == "cursor_p2":
                return httpx.Response(
                    200,
                    json={
                        "tickets": [
                            {
                                "id": 102,
                                "subject": "Follow-up ticket",
                                "status": "pending",
                                "priority": "normal",
                                "requester_id": 9002,
                                "tags": ["order:#8861"],
                                "created_at": "2026-12-14T10:00:00Z",
                                "updated_at": "2026-12-14T11:00:00Z",
                            }
                        ],
                        "meta": {"has_more": False, "after_cursor": None},
                    },
                )
            return httpx.Response(
                200,
                headers={"X-Rate-Limit": "400", "X-Rate-Limit-Remaining": "398"},
                json={
                    "tickets": [
                        {
                            "id": 101,
                            "subject": "Cracked laptop",
                            "status": "open",
                            "priority": "high",
                            "requester_id": 9001,
                            "tags": ["order:#8841"],
                            "created_at": "2026-12-14T09:00:00Z",
                            "updated_at": "2026-12-14T09:30:00Z",
                        }
                    ],
                    "meta": {"has_more": True, "after_cursor": "cursor_p2"},
                },
            )
        if request.url.path == "/api/v2/search.json":
            return httpx.Response(200, json={"results": []})
        if request.url.path == "/api/v2/tickets.json" and request.method == "POST":
            return httpx.Response(
                201,
                json={
                    "ticket": {
                        "id": 103,
                        "external_id": "idem-103",
                        "subject": "Created ticket",
                        "status": "new",
                        "priority": "high",
                        "requester_id": 9001,
                        "created_at": "2026-12-14T12:00:00Z",
                        "updated_at": "2026-12-14T12:00:00Z",
                    }
                },
            )
        if request.url.path == "/api/v2/tickets/103.json" and request.method == "PUT":
            return httpx.Response(429, headers={"Retry-After": "12"}, text="Rate limited")
        return httpx.Response(404)

    zd = ZendeskTicketingConnector(
        base_url="https://quorumdemo.zendesk.com",
        access_token="zd_tok_init",
        transport=httpx.MockTransport(handler),
    )

    p1 = zd.list_tickets(tenant_id="t1", page_size=1)
    assert p1.has_more is True
    assert p1.next_cursor == "cursor_p2"
    assert p1.items[0].order_id == "#8841"
    assert p1.rate_limit.remaining == 398

    p2 = zd.list_tickets(tenant_id="t1", cursor=p1.next_cursor, page_size=1)
    assert p2.has_more is False
    assert p2.items[0].status == "AWAITING_CUSTOMER"

    created = zd.create_ticket(
        tenant_id="t1",
        payload=SandboxTicketCreateRequest(
            customer_id="CUST-1",
            order_id="#8841",
            channel="ticket_api",
            subject="Created ticket",
            message="Body",
            priority="P2",
        ),
        idempotency_key="idem-103",
    )
    assert created.ticket_id == "idem-103"

    with pytest.raises(ConnectorRateLimitError) as rate_exc:
        zd.transition_ticket(
            tenant_id="t1",
            ticket_id="103",
            payload=SandboxTicketTransitionRequest(
                to_status="RESOLVED",
                actor="agent",
                reason="Verified",
                expected_version=1,
            ),
            idempotency_key="idem-put-1",
        )
    assert rate_exc.value.retry_after_seconds == 12

    refreshed = zd.refresh_oauth_token(client_id="cid", client_secret="csec", refresh_token="old_ref")
    assert refreshed.access_token == "zd_tok_new"
    assert refreshed.refresh_token == "zd_ref_rotated"

    secret = "zd_whsec_test"
    ts = str(int(time.time()))
    raw_body = b'{"id":"ev-1","ticket":{"id":101,"subject":"Damaged"}}'
    sig = base64.b64encode(
        hmac.new(secret.encode(), ts.encode() + raw_body, hashlib.sha256).digest()
    ).decode()
    ZendeskTicketingConnector.verify_webhook(
        headers={"X-Zendesk-Webhook-Signature": sig, "X-Zendesk-Webhook-Signature-Timestamp": ts},
        raw_body=raw_body,
        signing_secret=secret,
    )
    with pytest.raises(WebhookVerificationError):
        ZendeskTicketingConnector.verify_webhook(
            headers={"X-Zendesk-Webhook-Signature": sig, "X-Zendesk-Webhook-Signature-Timestamp": "1000"},
            raw_body=raw_body,
            signing_secret=secret,
        )


def test_shopify_graphql_orders_draft_order_and_hmac() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/admin/api/2025-01/graphql.json"
        body = json.loads(request.content.decode())
        query = body["query"]
        if "shop {" in query:
            return httpx.Response(
                200, json={"data": {"shop": {"id": "gid://shopify/Shop/1", "name": "Quorum Dev Store"}}}
            )
        if "ListOrders" in query:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "orders": {
                            "pageInfo": {"hasNextPage": False, "endCursor": "c1"},
                            "nodes": [
                                {
                                    "id": "gid://shopify/Order/5001",
                                    "name": "#8841",
                                    "createdAt": "2026-12-11T10:00:00Z",
                                    "updatedAt": "2026-12-11T12:00:00Z",
                                    "closedAt": "2026-12-11T12:00:00Z",
                                    "displayFulfillmentStatus": "FULFILLED",
                                    "totalPriceSet": {
                                        "shopMoney": {"amount": "549.90", "currencyCode": "USD"}
                                    },
                                    "customer": {
                                        "id": "gid://shopify/Customer/90",
                                        "email": "priya@example.invalid",
                                    },
                                    "shippingAddress": {
                                        "address1": "42 Park St",
                                        "city": "Mumbai",
                                        "zip": "400001",
                                        "country": "IN",
                                    },
                                    "lineItems": {
                                        "nodes": [
                                            {
                                                "id": "li-1",
                                                "title": "ProBook",
                                                "sku": "SKU-LAP-X15",
                                                "quantity": 1,
                                                "originalUnitPriceSet": {
                                                    "shopMoney": {"amount": "549.90", "currencyCode": "USD"}
                                                },
                                            }
                                        ]
                                    },
                                }
                            ],
                        }
                    },
                    "extensions": {
                        "cost": {"throttleStatus": {"currentlyAvailable": 1950, "maximumAvailable": 2000}}
                    },
                },
            )
        if "LookupOrderId" in query:
            return httpx.Response(
                200,
                json={"data": {"orders": {"nodes": [{"id": "gid://shopify/Order/5001", "name": "#8841"}]}}},
            )
        if "OrderUpdateShippingAddress" in query:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "orderUpdate": {
                            "order": {
                                "id": "gid://shopify/Order/5001",
                                "name": "#8841",
                                "createdAt": "2026-12-11T10:00:00Z",
                                "updatedAt": "2026-12-12T10:00:00Z",
                                "displayFulfillmentStatus": "UNFULFILLED",
                                "totalPriceSet": {"shopMoney": {"amount": "549.90", "currencyCode": "USD"}},
                                "customer": {"id": "gid://shopify/Customer/90"},
                                "shippingAddress": {
                                    "address1": "99 New Rd",
                                    "city": "Bengaluru",
                                    "zip": "560001",
                                },
                                "lineItems": {"nodes": []},
                            },
                            "userErrors": [],
                        }
                    }
                },
            )
        if "FindDraft" in query:
            return httpx.Response(200, json={"data": {"draftOrders": {"nodes": []}}})
        if "DraftOrderCreate" in query:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "draftOrderCreate": {
                            "draftOrder": {
                                "id": "gid://shopify/DraftOrder/77",
                                "name": "#D77",
                                "status": "OPEN",
                                "createdAt": "2026-12-14T10:00:00Z",
                                "updatedAt": "2026-12-14T10:00:00Z",
                                "tags": ["quorum-replacement"],
                            },
                            "userErrors": [],
                        }
                    }
                },
            )
        return httpx.Response(404)

    shop = ShopifyAdminOMSConnector(
        base_url="https://quorum-dev.myshopify.com",
        access_token="shpat_test_123",
        transport=httpx.MockTransport(handler),
    )
    assert shop.health_check().healthy is True
    order = shop.get_order(tenant_id="t1", order_id="#8841")
    assert order is not None
    assert order.total_minor == 54990
    assert order.currency == "USD"
    updated = shop.update_address(
        tenant_id="t1",
        order_id="#8841",
        payload=OMSAddressUpdateRequest(shipping_address="99 New Rd, Bengaluru, 560001", expected_version=1),
        idempotency_key="addr-1",
    )
    assert "99 New Rd" in updated.shipping_address
    rep = shop.create_replacement(
        tenant_id="t1",
        payload=OMSReplacementCreateRequest(
            order_id="#8841",
            ticket_id="TKT-1",
            customer_id="CUST-1",
            sku="SKU-LAP-X15",
            quantity=1,
            reason="Cracked",
        ),
        idempotency_key="rep-1",
    )
    assert rep.replacement_id == "gid://shopify/DraftOrder/77"

    raw = b'{"id":5001,"name":"#8841"}'
    secret = "shpss_secret"
    sig = base64.b64encode(hmac.new(secret.encode(), raw, hashlib.sha256).digest()).decode()
    ShopifyAdminOMSConnector.verify_webhook(
        headers={"X-Shopify-Hmac-Sha256": sig}, raw_body=raw, client_secret=secret
    )


def test_hubspot_easypost_resend_and_stripe_sandbox_contracts() -> None:
    def hs_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/crm/v3/objects/contacts/search":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "901",
                            "properties": {
                                "email": "priya@example.invalid",
                                "firstname": "Priya",
                                "lastname": "Nair",
                                "phone": "+91-90000-01001",
                            },
                            "createdAt": "2026-12-01T00:00:00Z",
                            "updatedAt": "2026-12-10T00:00:00Z",
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"results": [], "paging": {}})

    hs = HubSpotCRMConnector(access_token="hs_pat_test", transport=httpx.MockTransport(hs_handler))
    assert hs.capabilities.supports_idempotency is False
    cust = hs.get_customer(tenant_id="t1", email="priya@example.invalid")
    assert cust is not None and cust.full_name == "Priya Nair"

    # EasyPost test
    def ep_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "trk_abc",
                "tracking_code": "EZ1000000001",
                "carrier": "USPS",
                "status": "in_transit",
                "tracking_details": [
                    {
                        "message": "Departed Hub",
                        "status": "in_transit",
                        "datetime": "2026-12-14T10:00:00Z",
                        "tracking_location": {"city": "Bengaluru", "state": "KA", "country": "IN"},
                    }
                ],
                "created_at": "2026-12-13T10:00:00Z",
                "updated_at": "2026-12-14T10:00:00Z",
            },
        )

    ep = EasyPostCarrierConnector(api_key="EZTK_test_123", transport=httpx.MockTransport(ep_handler))
    assert ep.capabilities.supports_reversal is False
    trk = ep.get_tracker(tenant_id="t1", tracker_id="trk_abc", order_id="#8841")
    assert trk is not None and trk.shipment_status == "IN_TRANSIT"

    # Resend + Svix signature verification
    rs_secret_raw = b"resend_wh_secret_32_bytes_test!!"
    rs_secret = f"whsec_{base64.b64encode(rs_secret_raw).decode()}"
    ts_str = str(int(time.time()))
    raw_rs = b'{"type":"email.received","data":{"email_id":"em_1","from":"c@example.invalid","subject":"Help","text":"Broken screen"}}'
    svix_sig = (
        "v1,"
        + base64.b64encode(
            hmac.new(rs_secret_raw, f"msg_1.{ts_str}.".encode() + raw_rs, hashlib.sha256).digest()
        ).decode()
    )
    ResendEmailConnector.verify_webhook(
        headers={"svix-id": "msg_1", "svix-timestamp": ts_str, "svix-signature": svix_sig},
        raw_body=raw_rs,
        webhook_secret=rs_secret,
    )

    # Stripe read-only & no live key in sandbox
    with pytest.raises(ConnectorAuthError):
        StripePaymentsSandboxConnector(restricted_api_key="rk_live_123", environment_mode="sandbox")

    def st_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/payment_intents/pi_8841":
            return httpx.Response(
                200,
                json={
                    "id": "pi_8841",
                    "amount": 5499000,
                    "amount_received": 5499000,
                    "currency": "inr",
                    "status": "succeeded",
                },
            )
        if request.url.path == "/v1/refunds":
            return httpx.Response(200, json={"data": [], "has_more": False})
        return httpx.Response(404)

    stripe = StripePaymentsSandboxConnector(
        restricted_api_key="rk_test_readonly_123",
        environment_mode="sandbox",
        transport=httpx.MockTransport(st_handler),
    )
    assert stripe.capabilities.supports_refund_disbursement is False
    assert stripe.capabilities.supports_write is False
    draft = stripe.stage_external_refund_handoff(
        tenant_id="t1",
        payload=PaymentRefundDraftCreateRequest(
            order_id="pi_8841",
            invoice_id="pi_8841",
            ticket_id="TKT-1",
            customer_id="CUST-1",
            amount_minor=5499000,
            currency="INR",
            reason="Damaged",
        ),
        idempotency_key="idem-st-1",
        payment_intent_id="pi_8841",
    )
    assert draft.status == "DRAFT"

    raw_st = b'{"id":"evt_1","type":"charge.refund.updated"}'
    st_sec = "whsec_stripe_123"
    st_sig = hmac.new(st_sec.encode(), f"{ts_str}.".encode() + raw_st, hashlib.sha256).hexdigest()
    StripePaymentsSandboxConnector.verify_webhook(
        headers={"Stripe-Signature": f"t={ts_str},v1={st_sig}"},
        raw_body=raw_st,
        webhook_secret=st_sec,
    )


def test_credential_vault_encryption_and_least_privilege() -> None:
    enc = encrypt_credentials({"access_token": "tok_secret_abcdef", "refresh_token": "ref_123456"})
    assert enc.startswith("enc:v1:")
    assert "tok_secret_abcdef" not in enc
    dec = decrypt_credentials(enc)
    assert dec["access_token"] == "tok_secret_abcdef"
    hints = build_credential_hints(dec)
    assert hints["access_token"] == "tok***cdef"
    with pytest.raises(HTTPException):
        validate_least_privilege_scopes(["*", "tickets:read"])
