from __future__ import annotations

import base64
import hashlib
import hmac
import time
from datetime import datetime, timezone
from typing import Any

import httpx
from quorum_contracts import CanonicalInboundMessage, ConnectorCapabilityDeclaration

from quorum_integrations.base import AdapterHealthStatus
from quorum_integrations.connectors.base import (
    ConnectorAuthError,
    WebhookVerificationError,
    constant_time_equals,
    headers_lower,
    raise_for_provider_response,
    validate_replay_window,
)

RESEND_CAPABILITIES = ConnectorCapabilityDeclaration(
    provider="resend",
    domain="email",
    api_version="v1",
    supports_read=True,
    supports_write=True,
    supports_idempotency=True,
    supports_reversal=False,
    supports_readback_verification=True,
    supports_webhooks=True,
    supports_pagination=False,
    supports_oauth_refresh=False,
    supports_refund_draft_handoff=False,
    supports_refund_disbursement=False,
    required_scopes=["emails:send", "domains:read"],
    restrictions=[
        "DISPATCHED_EMAIL_CANNOT_BE_REVERSED_OR_UNSENDED",
        "IDEMPOTENCY_KEY_WINDOW_24_HOURS",
    ],
)


class ResendEmailConnector:
    """
    Production-capable Resend transactional & inbound email connector.

    Verified official API surfaces:
    - POST /emails (with Idempotency-Key header up to 24h dedup)
    - GET /emails/{email_id} (read-back delivery verification)
    - GET /domains (health probe)
    - Svix webhook verification: svix-id, svix-timestamp, svix-signature (`v1,<base64>`) signed with
      base64-decoded whsec_ secret over `${svix_id}.${svix_timestamp}.${raw_body}`.
    """

    adapter_name = "resend-email-v1"
    capabilities = RESEND_CAPABILITIES

    def __init__(
        self,
        *,
        base_url: str = "https://api.resend.com",
        api_key: str,
        timeout_s: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise ConnectorAuthError("Resend connector requires API key (re_...)")
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout_s = timeout_s
        self._transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self._base_url,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            timeout=self._timeout_s,
            transport=self._transport,
        )

    def health_check(self) -> AdapterHealthStatus:
        start = time.perf_counter()
        try:
            with self._client() as client:
                r = client.get("/domains")
                raise_for_provider_response(r, provider="resend")
            return AdapterHealthStatus(
                name=self.adapter_name,
                healthy=True,
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                detail="Resend API reachable.",
            )
        except Exception as exc:
            return AdapterHealthStatus(
                name=self.adapter_name,
                healthy=False,
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                detail=str(exc),
            )

    def send_email(
        self,
        *,
        from_address: str,
        to_addresses: list[str],
        subject: str,
        text: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        with self._client() as client:
            r = client.post(
                "/emails",
                headers={"Idempotency-Key": idempotency_key[:256]},
                json={
                    "from": from_address,
                    "to": to_addresses,
                    "subject": subject,
                    "text": text,
                },
            )
            raise_for_provider_response(r, provider="resend")
            return dict(r.json())

    def get_email(self, *, email_id: str) -> dict[str, Any] | None:
        with self._client() as client:
            r = client.get(f"/emails/{email_id}")
            if r.status_code == 404:
                return None
            raise_for_provider_response(r, provider="resend")
            return dict(r.json())

    @staticmethod
    def verify_webhook(
        *,
        headers: dict[str, str],
        raw_body: bytes,
        webhook_secret: str,
        max_age_seconds: int = 300,
    ) -> datetime:
        lower = headers_lower(headers)
        svix_id = lower.get("svix-id", "")
        svix_ts = lower.get("svix-timestamp", "")
        svix_sig = lower.get("svix-signature", "")
        if not svix_id or not svix_ts or not svix_sig:
            raise WebhookVerificationError("Missing Svix headers (svix-id/svix-timestamp/svix-signature)")
        ts = validate_replay_window(svix_ts, max_age_seconds=max_age_seconds)
        secret_b64 = webhook_secret.removeprefix("whsec_")
        try:
            secret_bytes = base64.b64decode(secret_b64)
        except Exception:
            secret_bytes = webhook_secret.encode("utf-8")
        signed_content = f"{svix_id}.{svix_ts}.{raw_body.decode('utf-8')}".encode("utf-8")
        expected_b64 = base64.b64encode(
            hmac.new(secret_bytes, signed_content, hashlib.sha256).digest()
        ).decode("utf-8")
        candidates = [part.split(",", 1)[1] for part in svix_sig.split() if part.startswith("v1,")]
        if not any(constant_time_equals(expected_b64, c) for c in candidates):
            raise WebhookVerificationError("Invalid Resend/Svix webhook signature")
        return ts

    @staticmethod
    def to_canonical_inbound_email(
        *,
        tenant_id: str,
        payload: dict[str, Any],
        external_event_id: str,
    ) -> CanonicalInboundMessage:
        data = payload.get("data") or payload
        sender = str(data.get("from") or "unknown@example.invalid").strip().lower()
        created = payload.get("created_at") or data.get("created_at")
        ts = (
            datetime.fromisoformat(created.replace("Z", "+00:00"))
            if isinstance(created, str) and created
            else datetime.now(timezone.utc)
        )
        return CanonicalInboundMessage(
            tenant_id=tenant_id,
            channel="email",
            external_message_id=str(data.get("email_id") or data.get("message_id") or external_event_id),
            sender_ref=sender,
            timestamp=ts,
            conversation_ref=f"email-{data.get('email_id') or external_event_id}",
            subject=str(data.get("subject") or "Inbound Support Email"),
            text=str(data.get("text") or data.get("html") or ""),
            raw_metadata={"provider": "resend", "event_type": payload.get("type")},
        )
