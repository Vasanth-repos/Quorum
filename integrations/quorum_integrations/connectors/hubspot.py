from __future__ import annotations

import base64
import hashlib
import hmac
import time
from datetime import datetime, timezone
from typing import Any

import httpx
from quorum_contracts import CRMCustomerOut, ConnectorCapabilityDeclaration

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

HUBSPOT_CAPABILITIES = ConnectorCapabilityDeclaration(
    provider="hubspot",
    domain="crm",
    api_version="v3",
    supports_read=True,
    supports_write=True,
    supports_idempotency=False,
    supports_reversal=True,
    supports_readback_verification=True,
    supports_webhooks=True,
    supports_pagination=True,
    supports_oauth_refresh=True,
    supports_refund_draft_handoff=False,
    supports_refund_disbursement=False,
    required_scopes=["crm.objects.contacts.read", "crm.objects.contacts.write"],
    restrictions=[
        "NO_NATIVE_IDEMPOTENCY_HEADER_ON_CONTACT_PATCH",
        "ACCESS_TOKENS_EXPIRE_30_MINUTES_REQUIRES_REFRESH",
    ],
)


def _parse_iso(ts: str | None) -> datetime:
    if not ts:
        return datetime.now(timezone.utc)
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


class HubSpotCRMConnector:
    """
    Production-capable HubSpot CRM v3 contacts connector.

    Verified official API surfaces:
    - GET /crm/v3/objects/contacts/{contactId}
    - GET /crm/v3/objects/contacts?limit=...&after=...
    - POST /crm/v3/objects/contacts/search (filterGroups EQ on email)
    - PATCH /crm/v3/objects/contacts/{contactId}
    - POST /oauth/v1/token (grant_type=refresh_token)
    - Webhook v3: X-HubSpot-Signature-v3 base64(HMAC-SHA256(client_secret, method + uri + body + ts))
    """

    adapter_name = "hubspot-crm-v3"
    capabilities = HUBSPOT_CAPABILITIES

    def __init__(
        self,
        *,
        base_url: str = "https://api.hubapi.com",
        access_token: str,
        timeout_s: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not access_token:
            raise ConnectorAuthError("HubSpot connector requires OAuth/private-app Bearer access_token")
        self._base_url = base_url.rstrip("/")
        self._access_token = access_token
        self._timeout_s = timeout_s
        self._transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self._base_url,
            headers={
                "Authorization": f"Bearer {self._access_token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            timeout=self._timeout_s,
            transport=self._transport,
        )

    def _map_contact(self, *, tenant_id: str, raw: dict[str, Any]) -> CRMCustomerOut:
        props = raw.get("properties") or {}
        first = str(props.get("firstname") or "").strip()
        last = str(props.get("lastname") or "").strip()
        full_name = f"{first} {last}".strip() or str(props.get("email") or f"Contact {raw['id']}")
        return CRMCustomerOut(
            customer_id=str(raw["id"]),
            tenant_id=tenant_id,
            full_name=full_name,
            email=str(props.get("email") or "unverified@example.invalid").lower(),
            phone=str(props.get("phone") or "+00-00000-00000"),
            account_status="ACTIVE",
            tier=str(props.get("quorum_tier") or "standard"),
            verified_contacts={
                "email": bool(props.get("email")),
                "phone": bool(props.get("phone")),
            },
            identity_refs={"hubspot_contact_id": str(raw["id"])},
            version=1,
            created_at=_parse_iso(raw.get("createdAt")),
            updated_at=_parse_iso(raw.get("updatedAt") or raw.get("createdAt")),
        )

    def health_check(self) -> AdapterHealthStatus:
        start = time.perf_counter()
        try:
            with self._client() as client:
                r = client.get("/crm/v3/objects/contacts", params={"limit": 1})
                raise_for_provider_response(r, provider="hubspot")
            return AdapterHealthStatus(
                name=self.adapter_name,
                healthy=True,
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                detail="HubSpot CRM v3 contacts API reachable.",
            )
        except Exception as exc:
            return AdapterHealthStatus(
                name=self.adapter_name,
                healthy=False,
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                detail=str(exc),
            )

    def list_contacts(
        self,
        *,
        tenant_id: str,
        cursor: str | None = None,
        page_size: int = 25,
    ) -> PaginatedCursorPage[CRMCustomerOut]:
        params: dict[str, Any] = {
            "limit": min(max(1, page_size), 100),
            "properties": "email,firstname,lastname,phone,quorum_tier",
        }
        if cursor:
            params["after"] = cursor
        with self._client() as client:
            r = client.get("/crm/v3/objects/contacts", params=params)
            raise_for_provider_response(r, provider="hubspot")
            body = r.json()
            next_after = ((body.get("paging") or {}).get("next") or {}).get("after")
            items = [self._map_contact(tenant_id=tenant_id, raw=c) for c in body.get("results", [])]
            return PaginatedCursorPage(
                items=items,
                next_cursor=next_after,
                has_more=bool(next_after),
                rate_limit=parse_rate_limit_headers(r.headers),
            )

    def get_customer(
        self,
        *,
        tenant_id: str,
        customer_id: str | None = None,
        email: str | None = None,
    ) -> CRMCustomerOut | None:
        props = ["email", "firstname", "lastname", "phone", "quorum_tier"]
        with self._client() as client:
            if customer_id:
                r = client.get(
                    f"/crm/v3/objects/contacts/{customer_id}",
                    params={"properties": ",".join(props)},
                )
                if r.status_code == 404:
                    return None
                raise_for_provider_response(r, provider="hubspot")
                return self._map_contact(tenant_id=tenant_id, raw=r.json())
            if email:
                r = client.post(
                    "/crm/v3/objects/contacts/search",
                    json={
                        "filterGroups": [
                            {"filters": [{"propertyName": "email", "operator": "EQ", "value": email}]}
                        ],
                        "properties": props,
                        "limit": 1,
                    },
                )
                raise_for_provider_response(r, provider="hubspot")
                results = r.json().get("results", [])
                return self._map_contact(tenant_id=tenant_id, raw=results[0]) if results else None
        return None

    def update_contact_properties(
        self,
        *,
        tenant_id: str,
        contact_id: str,
        properties: dict[str, Any],
    ) -> CRMCustomerOut:
        with self._client() as client:
            r = client.patch(
                f"/crm/v3/objects/contacts/{contact_id}",
                json={"properties": properties},
            )
            raise_for_provider_response(r, provider="hubspot")
            return self._map_contact(tenant_id=tenant_id, raw=r.json())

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
                "/oauth/v1/token",
                data={
                    "grant_type": "refresh_token",
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "refresh_token": refresh_token,
                },
            )
            if r.status_code in (400, 401, 403):
                raise ConnectorAuthError(f"HubSpot OAuth refresh failed ({r.status_code}): {r.text}")
            raise_for_provider_response(r, provider="hubspot")
            data = r.json()
            return TokenRefreshResult(
                access_token=str(data["access_token"]),
                refresh_token=data.get("refresh_token"),
                expires_in_seconds=data.get("expires_in"),
                token_type=str(data.get("token_type", "Bearer")),
            )

    @staticmethod
    def verify_webhook(
        *,
        method: str,
        request_uri: str,
        headers: dict[str, str],
        raw_body: bytes,
        client_secret: str,
        max_age_seconds: int = 300,
    ) -> datetime:
        lower = headers_lower(headers)
        sig = lower.get("x-hubspot-signature-v3", "")
        ts_header = lower.get("x-hubspot-request-timestamp", "")
        if not sig or not ts_header:
            raise WebhookVerificationError("Missing HubSpot X-HubSpot-Signature-v3 headers")
        ts = validate_replay_window(ts_header, max_age_seconds=max_age_seconds)
        hmac_input = f"{method.upper()}{request_uri}{raw_body.decode('utf-8')}{ts_header}".encode("utf-8")
        digest = hmac.new(client_secret.encode("utf-8"), hmac_input, hashlib.sha256).digest()
        expected = base64.b64encode(digest).decode("utf-8")
        if not constant_time_equals(expected, sig):
            raise WebhookVerificationError("Invalid HubSpot X-HubSpot-Signature-v3 signature")
        return ts
