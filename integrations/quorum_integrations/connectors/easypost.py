from __future__ import annotations

import hashlib
import hmac
import time
from datetime import datetime, timezone
from typing import Any

import httpx
from quorum_contracts import (
    CarrierShipmentOut,
    CarrierTrackingEventOut,
    ConnectorCapabilityDeclaration,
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

EASYPOST_CAPABILITIES = ConnectorCapabilityDeclaration(
    provider="easypost",
    domain="carrier",
    api_version="v2",
    supports_read=True,
    supports_write=True,
    supports_idempotency=True,
    supports_reversal=False,
    supports_readback_verification=True,
    supports_webhooks=True,
    supports_pagination=True,
    supports_oauth_refresh=False,
    supports_refund_draft_handoff=False,
    supports_refund_disbursement=False,
    required_scopes=["trackers:read", "trackers:write"],
    restrictions=[
        "NO_TRACKER_DELETE_OR_REVERSAL_API",
        "SANDBOX_REQUIRES_TEST_KEY_EZTK_PREFIX",
    ],
)

_EP_STATUS_MAP: dict[str, str] = {
    "unknown": "LABEL_CREATED",
    "pre_transit": "LABEL_CREATED",
    "in_transit": "IN_TRANSIT",
    "out_for_delivery": "OUT_FOR_DELIVERY",
    "delivered": "DELIVERED",
    "return_to_sender": "EXCEPTION",
    "failure": "EXCEPTION",
    "cancelled": "EXCEPTION",
    "error": "EXCEPTION",
}


def _parse_iso(ts: str | None) -> datetime:
    if not ts:
        return datetime.now(timezone.utc)
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


class EasyPostCarrierConnector:
    """
    Production-capable EasyPost Trackers API v2 carrier connector.

    Verified official API surfaces:
    - GET /v2/trackers (paginated via after_id / before_id & page_size)
    - GET /v2/trackers/{id}
    - POST /v2/trackers (Basic Auth using EasyPost API key as username)
    - Webhook v2: x-hmac-signature-v2 = "hmac-sha256-hex=" + hex(HMAC-SHA256(secret, ts + method + path + raw_body))
    """

    adapter_name = "easypost-trackers-v2"
    capabilities = EASYPOST_CAPABILITIES

    def __init__(
        self,
        *,
        base_url: str = "https://api.easypost.com",
        api_key: str,
        timeout_s: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise ConnectorAuthError(
                "EasyPost connector requires API key (EZTK... for test or EZAK... for prod)"
            )
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout_s = timeout_s
        self._transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self._base_url,
            auth=httpx.BasicAuth(self._api_key, ""),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            timeout=self._timeout_s,
            transport=self._transport,
        )

    def _map_tracker(
        self,
        *,
        tenant_id: str,
        raw: dict[str, Any],
        order_id: str = "external-order",
    ) -> CarrierShipmentOut:
        ep_status = str(raw.get("status") or "unknown").lower()
        mapped_status = _EP_STATUS_MAP.get(ep_status, "IN_TRANSIT")
        details = list(raw.get("tracking_details") or [])
        events: list[CarrierTrackingEventOut] = []
        last_location = "Carrier Network"
        trk_code = str(raw.get("tracking_code") or raw["id"])
        for idx, d in enumerate(details):
            loc = d.get("tracking_location") or {}
            loc_str = ", ".join(str(p) for p in (loc.get("city"), loc.get("state"), loc.get("country")) if p)
            if loc_str:
                last_location = loc_str
            events.append(
                CarrierTrackingEventOut(
                    event_id=f"{raw['id']}-evt-{idx}",
                    tracking_id=trk_code,
                    status=_EP_STATUS_MAP.get(str(d.get("status") or ep_status).lower(), "IN_TRANSIT"),  # type: ignore[arg-type]
                    location=loc_str or "Transit Hub",
                    description=str(d.get("message") or d.get("description") or "Carrier scan"),
                    occurred_at=_parse_iso(d.get("datetime")),
                )
            )
        return CarrierShipmentOut(
            tracking_id=trk_code,
            tenant_id=tenant_id,
            order_id=order_id,
            carrier_name=str(raw.get("carrier") or "Carrier"),
            shipment_status=mapped_status,  # type: ignore[arg-type]
            last_scan_location=last_location,
            delivered_at=_parse_iso(raw.get("updated_at")) if mapped_status == "DELIVERED" else None,
            exception_code=str(raw.get("status_detail")) if mapped_status == "EXCEPTION" else None,
            version=1,
            updated_at=_parse_iso(raw.get("updated_at") or raw.get("created_at")),
            events=events,
        )

    def health_check(self) -> AdapterHealthStatus:
        start = time.perf_counter()
        try:
            with self._client() as client:
                r = client.get("/v2/trackers", params={"page_size": 1})
                raise_for_provider_response(r, provider="easypost")
            return AdapterHealthStatus(
                name=self.adapter_name,
                healthy=True,
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                detail="EasyPost Trackers API v2 reachable.",
            )
        except Exception as exc:
            return AdapterHealthStatus(
                name=self.adapter_name,
                healthy=False,
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                detail=str(exc),
            )

    def list_trackers(
        self,
        *,
        tenant_id: str,
        cursor: str | None = None,
        page_size: int = 25,
    ) -> PaginatedCursorPage[CarrierShipmentOut]:
        params: dict[str, Any] = {"page_size": min(max(1, page_size), 100)}
        if cursor:
            params["after_id"] = cursor
        with self._client() as client:
            r = client.get("/v2/trackers", params=params)
            raise_for_provider_response(r, provider="easypost")
            body = r.json()
            raw_items = list(body.get("trackers") or [])
            items = [self._map_tracker(tenant_id=tenant_id, raw=t) for t in raw_items]
            next_cursor = raw_items[-1]["id"] if (body.get("has_more") and raw_items) else None
            return PaginatedCursorPage(
                items=items,
                next_cursor=next_cursor,
                has_more=bool(body.get("has_more", False)),
                rate_limit=parse_rate_limit_headers(r.headers),
            )

    def get_tracker(
        self,
        *,
        tenant_id: str,
        tracker_id: str,
        order_id: str = "external-order",
    ) -> CarrierShipmentOut | None:
        with self._client() as client:
            r = client.get(f"/v2/trackers/{tracker_id}")
            if r.status_code == 404:
                return None
            raise_for_provider_response(r, provider="easypost")
            return self._map_tracker(tenant_id=tenant_id, raw=r.json(), order_id=order_id)

    def create_or_fetch_tracker(
        self,
        *,
        tenant_id: str,
        tracking_code: str,
        carrier: str | None = None,
        order_id: str = "external-order",
    ) -> CarrierShipmentOut:
        tracker_body: dict[str, Any] = {"tracking_code": tracking_code}
        if carrier:
            tracker_body["carrier"] = carrier
        with self._client() as client:
            r = client.post("/v2/trackers", json={"tracker": tracker_body})
            raise_for_provider_response(r, provider="easypost")
            return self._map_tracker(tenant_id=tenant_id, raw=r.json(), order_id=order_id)

    @staticmethod
    def verify_webhook(
        *,
        method: str,
        headers: dict[str, str],
        raw_body: bytes,
        webhook_secret: str,
        max_age_seconds: int = 300,
    ) -> datetime:
        lower = headers_lower(headers)
        sig = lower.get("x-hmac-signature-v2", "")
        ts_hdr = lower.get("x-timestamp", "")
        path_hdr = lower.get("x-path", "")
        if not sig or not ts_hdr or not path_hdr:
            raise WebhookVerificationError(
                "Missing EasyPost x-hmac-signature-v2, x-timestamp, or x-path header"
            )
        ts = validate_replay_window(ts_hdr, max_age_seconds=max_age_seconds)
        string_to_sign = f"{ts_hdr}{method.upper()}{path_hdr}{raw_body.decode('utf-8')}".encode("utf-8")
        digest_hex = hmac.new(webhook_secret.encode("utf-8"), string_to_sign, hashlib.sha256).hexdigest()
        expected = f"hmac-sha256-hex={digest_hex}"
        if not constant_time_equals(expected, sig.lower()):
            raise WebhookVerificationError("Invalid EasyPost x-hmac-signature-v2 signature")
        return ts
