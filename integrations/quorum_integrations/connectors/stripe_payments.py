from __future__ import annotations

import hashlib
import hmac
import time
from datetime import datetime, timezone
from typing import Any

import httpx
from quorum_contracts import (
    ConnectorCapabilityDeclaration,
    PaymentRefundDraftCreateRequest,
    PaymentRefundDraftOut,
    RefundEligibilityOut,
)

from quorum_integrations.base import AdapterHealthStatus
from quorum_integrations.connectors.base import (
    ConnectorAuthError,
    PaginatedCursorPage,
    WebhookVerificationError,
    constant_time_equals,
    headers_lower,
    parse_rate_limit_headers,
    raise_for_provider_response,
    validate_replay_window,
)

STRIPE_API_VERSION = "2025-01-27.acacia"

STRIPE_CAPABILITIES = ConnectorCapabilityDeclaration(
    provider="stripe",
    domain="payments",
    api_version=STRIPE_API_VERSION,
    supports_read=True,
    supports_write=False,
    supports_idempotency=True,
    supports_reversal=True,
    supports_readback_verification=True,
    supports_webhooks=True,
    supports_pagination=True,
    supports_oauth_refresh=False,
    supports_refund_draft_handoff=True,
    supports_refund_disbursement=False,
    required_scopes=["rak_payment_intents_read", "rak_charges_read", "rak_refunds_read"],
    restrictions=[
        "NO_LIVE_DISBURSEMENT_OR_POST_V1_REFUNDS",
        "RESTRICTED_KEY_READ_ONLY_EXTERNAL_DRAFT_HANDOFF_ONLY",
    ],
)


class StripePaymentsSandboxConnector:
    """
    Production-safe Stripe sandbox/restricted-key payments connector.

    Design invariant (AGENTS.md #5):
    - Quorum NEVER calls `POST /v1/refunds` or triggers automated fund disbursement.
    - This connector uses read-only PaymentIntent/Refund lookups (`GET /v1/payment_intents/{id}`,
      `GET /v1/refunds`) to validate refund eligibility against Stripe and prepare an external
      Quorum refund draft handoff record, plus Stripe webhook signature verification
      (`Stripe-Signature`: `t=...,v1=...`) to reconcile manual external payouts.
    """

    adapter_name = f"stripe-payments-{STRIPE_API_VERSION}"
    capabilities = STRIPE_CAPABILITIES

    def __init__(
        self,
        *,
        base_url: str = "https://api.stripe.com",
        restricted_api_key: str,
        api_version: str = STRIPE_API_VERSION,
        environment_mode: str = "sandbox",
        timeout_s: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not restricted_api_key:
            raise ConnectorAuthError("Stripe connector requires restricted API key (rk_test_...)")
        if environment_mode == "sandbox" and restricted_api_key.startswith(("rk_live_", "sk_live_")):
            raise ConnectorAuthError(
                "Sandbox Stripe connector rejects live-mode credentials (rk_live_ / sk_live_)"
            )
        self._base_url = base_url.rstrip("/")
        self._api_key = restricted_api_key
        self._api_version = api_version
        self._timeout_s = timeout_s
        self._transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self._base_url,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Stripe-Version": self._api_version,
                "Accept": "application/json",
            },
            timeout=self._timeout_s,
            transport=self._transport,
        )

    def health_check(self) -> AdapterHealthStatus:
        start = time.perf_counter()
        try:
            with self._client() as client:
                r = client.get("/v1/payment_intents", params={"limit": 1})
                raise_for_provider_response(r, provider="stripe")
            return AdapterHealthStatus(
                name=self.adapter_name,
                healthy=True,
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                detail=f"Stripe API {self._api_version} read-only probe succeeded.",
            )
        except Exception as exc:
            return AdapterHealthStatus(
                name=self.adapter_name,
                healthy=False,
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                detail=str(exc),
            )

    def get_payment_intent(self, *, payment_intent_id: str) -> dict[str, Any] | None:
        with self._client() as client:
            r = client.get(f"/v1/payment_intents/{payment_intent_id}")
            if r.status_code == 404:
                return None
            raise_for_provider_response(r, provider="stripe")
            return dict(r.json())

    def list_refunds(
        self,
        *,
        payment_intent_id: str | None = None,
        starting_after: str | None = None,
        limit: int = 25,
    ) -> PaginatedCursorPage[dict[str, Any]]:
        params: dict[str, Any] = {"limit": min(max(1, limit), 100)}
        if payment_intent_id:
            params["payment_intent"] = payment_intent_id
        if starting_after:
            params["starting_after"] = starting_after
        with self._client() as client:
            r = client.get("/v1/refunds", params=params)
            raise_for_provider_response(r, provider="stripe")
            body = r.json()
            data = list(body.get("data") or [])
            next_cursor = data[-1]["id"] if (body.get("has_more") and data) else None
            return PaginatedCursorPage(
                items=data,
                next_cursor=next_cursor,
                has_more=bool(body.get("has_more", False)),
                rate_limit=parse_rate_limit_headers(r.headers),
            )

    def check_refund_eligibility(
        self,
        *,
        tenant_id: str,
        order_id: str,
        payment_intent_id: str | None = None,
    ) -> RefundEligibilityOut:
        pi_id = payment_intent_id or order_id
        pi = self.get_payment_intent(payment_intent_id=pi_id)
        if pi is None:
            return RefundEligibilityOut(
                order_id=order_id,
                invoice_id=pi_id,
                eligible=False,
                max_refundable_minor=0,
                currency="USD",
                reason=f"Stripe PaymentIntent {pi_id} not found",
            )
        amount_received = int(pi.get("amount_received") or pi.get("amount") or 0)
        currency = str(pi.get("currency") or "usd").upper()
        refunds = self.list_refunds(payment_intent_id=pi_id, limit=100).items
        prior_minor = sum(
            int(rf.get("amount") or 0)
            for rf in refunds
            if rf.get("status") in ("succeeded", "pending", "requires_action")
        )
        remaining = max(0, amount_received - prior_minor)
        eligible = str(pi.get("status") or "") == "succeeded" and remaining > 0
        return RefundEligibilityOut(
            order_id=order_id,
            invoice_id=pi_id,
            eligible=eligible,
            max_refundable_minor=remaining,
            currency=currency,
            reason=(
                f"Eligible based on read-only Stripe balance (already_refunded_minor={prior_minor})"
                if eligible
                else "No remaining refundable Stripe balance"
            ),
        )

    def stage_external_refund_handoff(
        self,
        *,
        tenant_id: str,
        payload: PaymentRefundDraftCreateRequest,
        idempotency_key: str,
        payment_intent_id: str,
    ) -> PaymentRefundDraftOut:
        """
        Stages a Quorum refund handoff draft linked to a read-only Stripe PaymentIntent reference.
        Never executes `POST /v1/refunds`.
        """
        elig = self.check_refund_eligibility(
            tenant_id=tenant_id,
            order_id=payload.order_id,
            payment_intent_id=payment_intent_id,
        )
        if not elig.eligible or payload.amount_minor > elig.max_refundable_minor:
            raise ValueError(
                f"Stripe balance check failed: requested {payload.amount_minor} > "
                f"refundable {elig.max_refundable_minor}"
            )
        now = datetime.now(timezone.utc)
        return PaymentRefundDraftOut(
            refund_id=f"RFD-STRIPE-{idempotency_key[:10].upper()}",
            tenant_id=tenant_id,
            invoice_id=payment_intent_id,
            order_id=payload.order_id,
            ticket_id=payload.ticket_id,
            customer_id=payload.customer_id,
            amount_minor=payload.amount_minor,
            currency=elig.currency,
            eligibility_ref=f"stripe-pi:{payment_intent_id}",
            reason=f"{payload.reason} [External Stripe Handoff; manual finance release required]",
            status="DRAFT",
            requires_second_approver=payload.requires_second_approver,
            version=1,
            created_at=now,
            updated_at=now,
        )

    @staticmethod
    def verify_webhook(
        *,
        headers: dict[str, str],
        raw_body: bytes,
        webhook_secret: str,
        max_age_seconds: int = 300,
    ) -> datetime:
        lower = headers_lower(headers)
        sig_header = lower.get("stripe-signature", "")
        if not sig_header:
            raise WebhookVerificationError("Missing Stripe-Signature header")
        parts: dict[str, list[str]] = {}
        for item in sig_header.split(","):
            if "=" in item:
                k, v = item.strip().split("=", 1)
                parts.setdefault(k, []).append(v)
        ts_list = parts.get("t") or []
        v1_list = parts.get("v1") or []
        if not ts_list or not v1_list:
            raise WebhookVerificationError("Malformed Stripe-Signature header (requires t= and v1=)")
        ts_str = ts_list[0]
        ts = validate_replay_window(ts_str, max_age_seconds=max_age_seconds)
        signed_payload = f"{ts_str}.{raw_body.decode('utf-8')}".encode("utf-8")
        expected = hmac.new(webhook_secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
        if not any(constant_time_equals(expected, cand) for cand in v1_list):
            raise WebhookVerificationError("Invalid Stripe-Signature HMAC-SHA256 digest")
        return ts
