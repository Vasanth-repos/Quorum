from __future__ import annotations

import base64
import hashlib
import hmac
import time
from datetime import datetime, timezone
from typing import Any

import httpx
from quorum_contracts import (
    CanonicalInboundMessage,
    ConnectorCapabilityDeclaration,
    SandboxTicketCreateRequest,
    SandboxTicketOut,
    SandboxTicketTransitionRequest,
)
from quorum_contracts.sandbox import TicketPriority, TicketStatus

from quorum_integrations.base import AdapterHealthStatus
from quorum_integrations.connectors.base import (
    ConnectorAuthError,
    PaginatedCursorPage,
    TokenRefreshResult,
    WebhookVerificationError,
    constant_time_equals,
    headers_lower,
    parse_rate_limit_headers,
    raise_for_provider_response,
    validate_replay_window,
)

ZENDESK_CAPABILITIES = ConnectorCapabilityDeclaration(
    provider="zendesk",
    domain="ticketing",
    api_version="v2",
    supports_read=True,
    supports_write=True,
    supports_idempotency=True,
    supports_reversal=True,
    supports_readback_verification=True,
    supports_webhooks=True,
    supports_pagination=True,
    supports_oauth_refresh=True,
    supports_refund_draft_handoff=False,
    supports_refund_disbursement=False,
    required_scopes=["tickets:read", "tickets:write"],
    restrictions=[
        "TICKET_UPDATES_CAPPED_30_PER_10_MIN_PER_USER_TICKET",
        "CLOSED_ZENDESK_TICKETS_IMMUTABLE",
    ],
)

_ZD_TO_QUORUM_STATUS: dict[str, TicketStatus] = {
    "new": "RECEIVED",
    "open": "INVESTIGATING",
    "pending": "AWAITING_CUSTOMER",
    "hold": "AWAITING_APPROVAL",
    "solved": "RESOLVED",
    "closed": "CLOSED",
}

_ZD_TO_QUORUM_PRIORITY: dict[str, TicketPriority] = {
    "urgent": "P1",
    "high": "P2",
    "normal": "P3",
    "low": "P4",
}

_QUORUM_TO_ZD_STATUS: dict[str, str] = {
    "OPEN": "open",
    "RECEIVED": "new",
    "INVESTIGATING": "open",
    "IDENTITY_REQUIRED": "pending",
    "AWAITING_CUSTOMER": "pending",
    "AWAITING_APPROVAL": "hold",
    "EXECUTING": "open",
    "VERIFYING": "open",
    "PENDING_CUSTOMER": "pending",
    "ESCALATED": "hold",
    "RESOLVED": "solved",
    "CLOSED": "closed",
    "REOPENED": "open",
}


def _parse_iso(ts: str | None) -> datetime:
    if not ts:
        return datetime.now(timezone.utc)
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


class ZendeskTicketingConnector:
    """
    Production-capable Zendesk Support API v2 ticketing connector.

    Verified official API surfaces:
    - GET /api/v2/tickets.json?page[size]=...&page[after]=... (cursor pagination)
    - GET /api/v2/tickets/{id}.json & GET /api/v2/tickets/{id}/comments.json
    - POST /api/v2/tickets.json & PUT /api/v2/tickets/{id}.json
    - POST /oauth/tokens (grant_type=refresh_token; rotating refresh_token persisted)
    - Webhook HMAC-SHA256: base64(HMAC-SHA256(signing_secret, timestamp + raw_body))
    """

    adapter_name = "zendesk-ticketing-v2"
    capabilities = ZENDESK_CAPABILITIES

    def __init__(
        self,
        *,
        base_url: str,
        access_token: str | None = None,
        api_email: str | None = None,
        api_token: str | None = None,
        timeout_s: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._access_token = access_token
        self._api_email = api_email
        self._api_token = api_token
        self._timeout_s = timeout_s
        self._transport = transport

    def _client(self) -> httpx.Client:
        headers: dict[str, str] = {"Accept": "application/json", "Content-Type": "application/json"}
        auth: httpx.BasicAuth | None = None
        if self._access_token:
            headers["Authorization"] = f"Bearer {self._access_token}"
        elif self._api_email and self._api_token:
            auth = httpx.BasicAuth(f"{self._api_email}/token", self._api_token)
        else:
            raise ConnectorAuthError("Zendesk connector requires access_token or api_email+api_token")
        return httpx.Client(
            base_url=self._base_url,
            headers=headers,
            auth=auth,
            timeout=self._timeout_s,
            transport=self._transport,
        )

    def _map_ticket(self, *, tenant_id: str, raw: dict[str, Any]) -> SandboxTicketOut:
        zd_id = str(raw["id"])
        ext_id = raw.get("external_id")
        zd_status = str(raw.get("status", "open")).lower()
        mapped_status = _ZD_TO_QUORUM_STATUS.get(zd_status, "INVESTIGATING")
        created_at = _parse_iso(raw.get("created_at"))
        updated_at = _parse_iso(raw.get("updated_at"))
        zd_priority = str(raw.get("priority") or "normal").lower()
        mapped_priority: TicketPriority = _ZD_TO_QUORUM_PRIORITY.get(zd_priority, "P3")
        sla_hours = 4 if zd_priority == "urgent" else (8 if zd_priority == "high" else 24)
        tags = list(raw.get("tags") or [])
        order_id = next((t.split("order:", 1)[1] for t in tags if t.startswith("order:")), None)
        return SandboxTicketOut(
            ticket_id=str(ext_id or f"ZD-{zd_id}"),
            tenant_id=tenant_id,
            customer_id=str(raw.get("requester_id") or "external-zendesk"),
            order_id=order_id,
            channel="ticket_api",
            subject=str(raw.get("subject") or f"Zendesk Ticket #{zd_id}"),
            status=mapped_status,
            priority=mapped_priority,
            assigned_team=str(raw.get("group_id") or "external-zendesk"),
            sla_deadline=datetime.fromtimestamp(created_at.timestamp() + sla_hours * 3600, tz=timezone.utc),
            version=int(raw.get("raw_version", 1) or 1),
            created_at=created_at,
            updated_at=updated_at,
        )

    def health_check(self) -> AdapterHealthStatus:
        start = time.perf_counter()
        try:
            with self._client() as client:
                r = client.get("/api/v2/tickets.json", params={"page[size]": 1})
                raise_for_provider_response(r, provider="zendesk")
            return AdapterHealthStatus(
                name=self.adapter_name,
                healthy=True,
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                detail="Zendesk Support API v2 reachable with configured credentials.",
            )
        except Exception as exc:
            return AdapterHealthStatus(
                name=self.adapter_name,
                healthy=False,
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                detail=str(exc),
            )

    def list_tickets(
        self,
        *,
        tenant_id: str,
        cursor: str | None = None,
        page_size: int = 25,
    ) -> PaginatedCursorPage[SandboxTicketOut]:
        params: dict[str, Any] = {"page[size]": min(max(1, page_size), 100)}
        if cursor:
            params["page[after]"] = cursor
        with self._client() as client:
            r = client.get("/api/v2/tickets.json", params=params)
            raise_for_provider_response(r, provider="zendesk")
            body = r.json()
            tickets = [self._map_ticket(tenant_id=tenant_id, raw=item) for item in body.get("tickets", [])]
            meta = body.get("meta") or {}
            return PaginatedCursorPage(
                items=tickets,
                next_cursor=meta.get("after_cursor"),
                has_more=bool(meta.get("has_more", False)),
                rate_limit=parse_rate_limit_headers(r.headers),
            )

    def get_ticket(self, *, tenant_id: str, ticket_id: str) -> SandboxTicketOut | None:
        clean_id = ticket_id.removeprefix("ZD-")
        with self._client() as client:
            r = client.get(f"/api/v2/tickets/{clean_id}.json")
            if r.status_code == 404:
                return None
            raise_for_provider_response(r, provider="zendesk")
            return self._map_ticket(tenant_id=tenant_id, raw=r.json()["ticket"])

    def create_ticket(
        self,
        *,
        tenant_id: str,
        payload: SandboxTicketCreateRequest,
        idempotency_key: str,
    ) -> SandboxTicketOut:
        tags = ["quorum-managed"]
        if payload.order_id:
            tags.append(f"order:{payload.order_id}")
        with self._client() as client:
            # Guard against duplicate writes via external_id lookup first when retrying safely.
            search = client.get(
                "/api/v2/search.json",
                params={"query": f'type:ticket external_id:"{idempotency_key}"'},
            )
            if search.status_code == 200 and search.json().get("results"):
                return self._map_ticket(tenant_id=tenant_id, raw=search.json()["results"][0])

            r = client.post(
                "/api/v2/tickets.json",
                json={
                    "ticket": {
                        "subject": payload.subject,
                        "comment": {"body": payload.message},
                        "priority": payload.priority,
                        "external_id": idempotency_key,
                        "tags": tags,
                    }
                },
            )
            raise_for_provider_response(r, provider="zendesk")
            return self._map_ticket(tenant_id=tenant_id, raw=r.json()["ticket"])

    def transition_ticket(
        self,
        *,
        tenant_id: str,
        ticket_id: str,
        payload: SandboxTicketTransitionRequest,
        idempotency_key: str,
    ) -> SandboxTicketOut:
        clean_id = ticket_id.removeprefix("ZD-")
        target_status = _QUORUM_TO_ZD_STATUS.get(payload.to_status.upper(), "open")
        with self._client() as client:
            r = client.put(
                f"/api/v2/tickets/{clean_id}.json",
                headers={"X-Quorum-Idempotency-Key": idempotency_key},
                json={
                    "ticket": {
                        "status": target_status,
                        "comment": {
                            "body": f"[Quorum transition -> {payload.to_status}] {payload.reason}",
                            "public": False,
                        },
                    }
                },
            )
            raise_for_provider_response(r, provider="zendesk")
            return self._map_ticket(tenant_id=tenant_id, raw=r.json()["ticket"])

    def refresh_oauth_token(
        self,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str,
    ) -> TokenRefreshResult:
        with httpx.Client(
            base_url=self._base_url, timeout=self._timeout_s, transport=self._transport
        ) as client:
            r = client.post(
                "/oauth/tokens",
                data={
                    "grant_type": "refresh_token",
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "refresh_token": refresh_token,
                    "scope": "tickets:read tickets:write",
                },
            )
            if r.status_code in (400, 401, 403):
                raise ConnectorAuthError(f"Zendesk OAuth refresh failed ({r.status_code}): {r.text}")
            raise_for_provider_response(r, provider="zendesk")
            data = r.json()
            return TokenRefreshResult(
                access_token=str(data["access_token"]),
                refresh_token=data.get("refresh_token"),
                expires_in_seconds=data.get("expires_in"),
                token_type=str(data.get("token_type", "Bearer")),
                scope=data.get("scope"),
            )

    @staticmethod
    def verify_webhook(
        *,
        headers: dict[str, str],
        raw_body: bytes,
        signing_secret: str,
        max_age_seconds: int = 300,
    ) -> datetime:
        lower = headers_lower(headers)
        sig = lower.get("x-zendesk-webhook-signature", "")
        ts_header = lower.get("x-zendesk-webhook-signature-timestamp", "")
        if not sig or not ts_header:
            raise WebhookVerificationError("Missing Zendesk webhook signature headers")
        ts = validate_replay_window(ts_header, max_age_seconds=max_age_seconds)
        signed_input = ts_header.encode("utf-8") + raw_body
        digest = hmac.new(signing_secret.encode("utf-8"), signed_input, hashlib.sha256).digest()
        expected = base64.b64encode(digest).decode("utf-8")
        if not constant_time_equals(expected, sig):
            raise WebhookVerificationError("Invalid Zendesk HMAC-SHA256 webhook signature")
        return ts

    @staticmethod
    def to_canonical_message(
        *,
        tenant_id: str,
        payload: dict[str, Any],
        external_event_id: str,
    ) -> CanonicalInboundMessage:
        detail = payload.get("detail") or payload.get("ticket") or payload
        ticket_id = str(detail.get("id") or external_event_id)
        requester = detail.get("requester") or {}
        sender = str(
            requester.get("email")
            or detail.get("requester_email")
            or detail.get("requester_id")
            or f"zd-user-{ticket_id}"
        )
        ts_raw = detail.get("updated_at") or detail.get("created_at") or payload.get("time")
        ts = _parse_iso(ts_raw if isinstance(ts_raw, str) else None)
        body_text = str(
            detail.get("description")
            or detail.get("latest_comment")
            or payload.get("event", {}).get("comment", "")
            or detail.get("subject")
            or "Zendesk support ticket event"
        )
        return CanonicalInboundMessage(
            tenant_id=tenant_id,
            channel="ticket_api",
            external_message_id=f"zd-{ticket_id}-{external_event_id}",
            sender_ref=sender,
            timestamp=ts,
            conversation_ref=f"zendesk-{ticket_id}",
            subject=str(detail.get("subject") or f"Zendesk Ticket #{ticket_id}"),
            text=body_text,
            raw_metadata={
                "provider": "zendesk",
                "zendesk_ticket_id": ticket_id,
                "status": detail.get("status"),
                "tags": detail.get("tags", []),
            },
        )
