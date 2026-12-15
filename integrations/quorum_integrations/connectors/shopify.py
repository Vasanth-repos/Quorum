from __future__ import annotations

import base64
import hashlib
import hmac
import time
from datetime import datetime, timezone
from typing import Any

import httpx
from quorum_contracts import (
    ConnectorCapabilityDeclaration,
    OMSAddressUpdateRequest,
    OMSOrderItemOut,
    OMSOrderOut,
    OMSReplacementCreateRequest,
    OMSReplacementOut,
)

from quorum_integrations.base import AdapterHealthStatus
from quorum_integrations.connectors.base import (
    ConnectorAuthError,
    ConnectorError,
    ConnectorRateLimitError,
    PaginatedCursorPage,
    RateLimitSnapshot,
    WebhookVerificationError,
    constant_time_equals,
    decimal_to_minor,
    headers_lower,
)

SHOPIFY_API_VERSION = "2025-01"

SHOPIFY_CAPABILITIES = ConnectorCapabilityDeclaration(
    provider="shopify",
    domain="oms",
    api_version=SHOPIFY_API_VERSION,
    supports_read=True,
    supports_write=True,
    supports_idempotency=True,
    supports_reversal=True,
    supports_readback_verification=True,
    supports_webhooks=True,
    supports_pagination=True,
    supports_oauth_refresh=False,
    supports_refund_draft_handoff=False,
    supports_refund_disbursement=False,
    required_scopes=[
        "read_orders",
        "write_orders",
        "read_draft_orders",
        "write_draft_orders",
        "read_customers",
    ],
    restrictions=[
        "OFFLINE_ADMIN_TOKEN_NON_EXPIRING_UNTIL_UNINSTALL",
        "REPLACEMENT_STAGED_AS_DRAFT_ORDER_ONLY",
        "NO_AUTOMATIC_CAPTURE_OR_REFUND_DISBURSEMENT",
    ],
)


def _parse_iso(ts: str | None) -> datetime:
    if not ts:
        return datetime.now(timezone.utc)
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


class ShopifyAdminOMSConnector:
    """
    Production-capable Shopify Admin GraphQL API (2025-01) OMS connector.

    Verified official API surfaces:
    - POST /admin/api/2025-01/graphql.json with X-Shopify-Access-Token header
    - Query orders(first:, after:, query:) with PageInfo cursor pagination
    - Mutation orderUpdate(input: { id, shippingAddress })
    - Mutation draftOrderCreate(input: { customerId, lineItems, note, tags }) for verifiable
      replacement draft staging & draftOrderDelete for reversible cancellation
    - Webhook verification: X-Shopify-Hmac-Sha256 base64(HMAC-SHA256(client_secret, raw_body))
    """

    adapter_name = f"shopify-admin-{SHOPIFY_API_VERSION}"
    capabilities = SHOPIFY_CAPABILITIES

    def __init__(
        self,
        *,
        base_url: str,
        access_token: str,
        api_version: str = SHOPIFY_API_VERSION,
        timeout_s: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not access_token:
            raise ConnectorAuthError("Shopify connector requires X-Shopify-Access-Token")
        self._base_url = base_url.rstrip("/")
        self._access_token = access_token
        self._api_version = api_version
        self._timeout_s = timeout_s
        self._transport = transport

    def _graphql(
        self, query: str, variables: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any], RateLimitSnapshot]:
        endpoint = f"/admin/api/{self._api_version}/graphql.json"
        with httpx.Client(
            base_url=self._base_url,
            headers={
                "X-Shopify-Access-Token": self._access_token,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            timeout=self._timeout_s,
            transport=self._transport,
        ) as client:
            r = client.post(endpoint, json={"query": query, "variables": variables or {}})
            if r.status_code in (401, 403):
                raise ConnectorAuthError(f"Shopify Admin API unauthorized (HTTP {r.status_code})")
            if r.status_code == 429:
                retry_s = int(r.headers.get("Retry-After", "4"))
                raise ConnectorRateLimitError(
                    "Shopify Admin API throttled (HTTP 429)",
                    retry_after_seconds=retry_s,
                )
            if r.status_code >= 400:
                raise ConnectorError(f"Shopify GraphQL error HTTP {r.status_code}: {r.text[:300]}")
            payload = r.json()
            errors = payload.get("errors")
            if errors:
                msg = str(errors)
                if "THROTTLED" in msg.upper():
                    raise ConnectorRateLimitError(f"Shopify GraphQL throttled: {msg}", retry_after_seconds=4)
                raise ConnectorError(f"Shopify GraphQL error: {msg}")
            throttle = ((payload.get("extensions") or {}).get("cost") or {}).get("throttleStatus") or {}
            snap = RateLimitSnapshot(
                remaining=throttle.get("currentlyAvailable"),
                limit=throttle.get("maximumAvailable"),
            )
            return dict(payload.get("data") or {}), snap

    def _map_order(self, *, tenant_id: str, node: dict[str, Any]) -> OMSOrderOut:
        money = (node.get("totalPriceSet") or {}).get("shopMoney") or {}
        ship_addr = node.get("shippingAddress") or {}
        addr_parts = [
            ship_addr.get("address1"),
            ship_addr.get("city"),
            ship_addr.get("province"),
            ship_addr.get("zip"),
            ship_addr.get("country"),
        ]
        address_str = ", ".join(str(p) for p in addr_parts if p) or "Unknown shipping address"
        fulfillment_state = str(node.get("displayFulfillmentStatus") or "UNFULFILLED").upper()
        order_status = (
            "DELIVERED"
            if fulfillment_state == "FULFILLED"
            else ("DISPATCHED" if fulfillment_state == "PARTIALLY_FULFILLED" else "PACKED")
        )
        cust = node.get("customer") or {}
        raw_items = (
            (node.get("lineItems") or {}).get("nodes") or (node.get("lineItems") or {}).get("edges") or []
        )
        items: list[OMSOrderItemOut] = []
        for idx, entry in enumerate(raw_items):
            li = entry.get("node", entry)
            unit_money = (li.get("originalUnitPriceSet") or {}).get("shopMoney") or {}
            items.append(
                OMSOrderItemOut(
                    item_id=str(li.get("id") or f"shp-item-{idx}"),
                    sku=str(li.get("sku") or li.get("variant", {}).get("sku") or li.get("id") or "SKU-EXT"),
                    product_name=str(li.get("title") or li.get("name") or "Shopify Line Item"),
                    quantity=int(li.get("quantity") or 1),
                    unit_price_minor=decimal_to_minor(unit_money.get("amount")),
                    currency=str(unit_money.get("currencyCode") or money.get("currencyCode") or "USD"),
                )
            )
        return OMSOrderOut(
            order_id=str(node.get("name") or node.get("id")),
            tenant_id=tenant_id,
            customer_id=str(cust.get("id") or "shopify-guest"),
            order_status=order_status,  # type: ignore[arg-type]
            shipping_address=address_str,
            total_minor=decimal_to_minor(money.get("amount")),
            currency=str(money.get("currencyCode") or "USD"),
            delivered_at=_parse_iso(node.get("closedAt")) if fulfillment_state == "FULFILLED" else None,
            version=1,
            created_at=_parse_iso(node.get("createdAt")),
            updated_at=_parse_iso(node.get("updatedAt") or node.get("createdAt")),
            items=items,
        )

    def health_check(self) -> AdapterHealthStatus:
        start = time.perf_counter()
        try:
            data, _ = self._graphql("query { shop { id name myshopifyDomain } }")
            shop_name = ((data.get("shop") or {}).get("name")) or "Shopify Shop"
            return AdapterHealthStatus(
                name=self.adapter_name,
                healthy=True,
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                detail=f"Connected to {shop_name} via Admin GraphQL {self._api_version}",
            )
        except Exception as exc:
            return AdapterHealthStatus(
                name=self.adapter_name,
                healthy=False,
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
                detail=str(exc),
            )

    def list_orders(
        self,
        *,
        tenant_id: str,
        cursor: str | None = None,
        page_size: int = 25,
        query_filter: str | None = None,
    ) -> PaginatedCursorPage[OMSOrderOut]:
        gql = """
        query ListOrders($first: Int!, $after: String, $query: String) {
          orders(first: $first, after: $after, query: $query, sortKey: UPDATED_AT) {
            pageInfo { hasNextPage endCursor }
            nodes {
              id
              name
              createdAt
              updatedAt
              closedAt
              displayFulfillmentStatus
              totalPriceSet { shopMoney { amount currencyCode } }
              customer { id email }
              shippingAddress { address1 city province zip country }
              lineItems(first: 10) {
                nodes {
                  id
                  title
                  sku
                  quantity
                  originalUnitPriceSet { shopMoney { amount currencyCode } }
                }
              }
            }
          }
        }
        """
        data, snap = self._graphql(
            gql,
            {"first": min(max(1, page_size), 100), "after": cursor, "query": query_filter},
        )
        conn = data.get("orders") or {}
        page_info = conn.get("pageInfo") or {}
        items = [self._map_order(tenant_id=tenant_id, node=n) for n in (conn.get("nodes") or [])]
        return PaginatedCursorPage(
            items=items,
            next_cursor=page_info.get("endCursor"),
            has_more=bool(page_info.get("hasNextPage", False)),
            rate_limit=snap,
        )

    def get_order(self, *, tenant_id: str, order_id: str) -> OMSOrderOut | None:
        if order_id.startswith("gid://shopify/Order/"):
            gql = """
            query GetOrder($id: ID!) {
              order(id: $id) {
                id name createdAt updatedAt closedAt displayFulfillmentStatus
                totalPriceSet { shopMoney { amount currencyCode } }
                customer { id email }
                shippingAddress { address1 city province zip country }
                lineItems(first: 10) {
                  nodes {
                    id title sku quantity
                    originalUnitPriceSet { shopMoney { amount currencyCode } }
                  }
                }
              }
            }
            """
            data, _ = self._graphql(gql, {"id": order_id})
            node = data.get("order")
            return self._map_order(tenant_id=tenant_id, node=node) if node else None
        page = self.list_orders(tenant_id=tenant_id, page_size=1, query_filter=f"name:{order_id}")
        return page.items[0] if page.items else None

    def _resolve_order_gid(self, order_id: str) -> str:
        if order_id.startswith("gid://shopify/Order/"):
            return order_id
        data, _ = self._graphql(
            "query LookupOrderId($q: String!) { orders(first: 1, query: $q) { nodes { id name } } }",
            {"q": f"name:{order_id}"},
        )
        nodes = ((data.get("orders") or {}).get("nodes")) or []
        if not nodes:
            raise ConnectorError(f"Shopify order not found: {order_id}")
        return str(nodes[0]["id"])

    def update_address(
        self,
        *,
        tenant_id: str,
        order_id: str,
        payload: OMSAddressUpdateRequest,
        idempotency_key: str,
    ) -> OMSOrderOut:
        gid = self._resolve_order_gid(order_id)
        parts = [p.strip() for p in payload.shipping_address.split(",") if p.strip()]
        addr_input: dict[str, Any] = {"address1": parts[0] if parts else payload.shipping_address}
        if len(parts) > 1:
            addr_input["city"] = parts[1]
        if len(parts) > 2:
            addr_input["zip"] = parts[-1]
        gql = """
        mutation OrderUpdateShippingAddress($input: OrderInput!) {
          orderUpdate(input: $input) {
            order {
              id name createdAt updatedAt closedAt displayFulfillmentStatus
              totalPriceSet { shopMoney { amount currencyCode } }
              customer { id email }
              shippingAddress { address1 city province zip country }
              lineItems(first: 10) {
                nodes { id title sku quantity originalUnitPriceSet { shopMoney { amount currencyCode } } }
              }
            }
            userErrors { field message }
          }
        }
        """
        data, _ = self._graphql(
            gql,
            {
                "input": {
                    "id": gid,
                    "shippingAddress": addr_input,
                    "note": f"Quorum address correction (idem={idempotency_key})",
                }
            },
        )
        res = data.get("orderUpdate") or {}
        if res.get("userErrors"):
            raise ConnectorError(f"Shopify orderUpdate error: {res['userErrors']}")
        return self._map_order(tenant_id=tenant_id, node=res["order"])

    def create_replacement(
        self,
        *,
        tenant_id: str,
        payload: OMSReplacementCreateRequest,
        idempotency_key: str,
    ) -> OMSReplacementOut:
        # Check existing DraftOrder by tag before creating so retries remain idempotent.
        tag_val = f"quorum-idem-{idempotency_key}"
        lookup_gql = """
        query FindDraft($q: String!) {
          draftOrders(first: 1, query: $q) {
            nodes { id name status createdAt updatedAt tags }
          }
        }
        """
        existing, _ = self._graphql(lookup_gql, {"q": f"tag:{tag_val}"})
        existing_nodes = ((existing.get("draftOrders") or {}).get("nodes")) or []
        if existing_nodes:
            node = existing_nodes[0]
            return OMSReplacementOut(
                replacement_id=str(node["id"]),
                tenant_id=tenant_id,
                order_id=payload.order_id,
                ticket_id=payload.ticket_id,
                customer_id=payload.customer_id,
                sku=payload.sku,
                quantity=payload.quantity,
                reason=payload.reason,
                status="CREATED",
                tracking_id=str(node.get("name") or node["id"]),
                version=1,
                created_at=_parse_iso(node.get("createdAt")),
                updated_at=_parse_iso(node.get("updatedAt") or node.get("createdAt")),
            )

        line_item: dict[str, Any] = {"quantity": payload.quantity}
        if payload.sku.startswith("gid://shopify/ProductVariant/"):
            line_item["variantId"] = payload.sku
        else:
            line_item["title"] = f"Replacement SKU {payload.sku}"
            line_item["originalUnitPrice"] = "0.00"

        draft_input: dict[str, Any] = {
            "lineItems": [line_item],
            "note": f"Quorum replacement for order {payload.order_id} ({payload.reason})",
            "tags": ["quorum-replacement", tag_val],
        }
        if payload.customer_id.startswith("gid://shopify/Customer/"):
            draft_input["customerId"] = payload.customer_id

        mutation = """
        mutation DraftOrderCreate($input: DraftOrderInput!) {
          draftOrderCreate(input: $input) {
            draftOrder { id name status createdAt updatedAt tags }
            userErrors { field message }
          }
        }
        """
        data, _ = self._graphql(mutation, {"input": draft_input})
        res = data.get("draftOrderCreate") or {}
        if res.get("userErrors"):
            raise ConnectorError(f"Shopify draftOrderCreate error: {res['userErrors']}")
        draft = res["draftOrder"]
        now = datetime.now(timezone.utc)
        return OMSReplacementOut(
            replacement_id=str(draft["id"]),
            tenant_id=tenant_id,
            order_id=payload.order_id,
            ticket_id=payload.ticket_id,
            customer_id=payload.customer_id,
            sku=payload.sku,
            quantity=payload.quantity,
            reason=payload.reason,
            status="CREATED",
            tracking_id=str(draft.get("name") or draft["id"]),
            version=1,
            created_at=_parse_iso(draft.get("createdAt")) if draft.get("createdAt") else now,
            updated_at=_parse_iso(draft.get("updatedAt")) if draft.get("updatedAt") else now,
        )

    def cancel_replacement(self, *, replacement_id: str) -> bool:
        mutation = """
        mutation DraftOrderDelete($input: DraftOrderDeleteInput!) {
          draftOrderDelete(input: $input) {
            deletedId
            userErrors { field message }
          }
        }
        """
        data, _ = self._graphql(mutation, {"input": {"id": replacement_id}})
        res = data.get("draftOrderDelete") or {}
        if res.get("userErrors"):
            raise ConnectorError(f"Shopify draftOrderDelete error: {res['userErrors']}")
        return bool(res.get("deletedId"))

    @staticmethod
    def verify_webhook(
        *,
        headers: dict[str, str],
        raw_body: bytes,
        client_secret: str,
    ) -> None:
        lower = headers_lower(headers)
        sig = lower.get("x-shopify-hmac-sha256", "")
        if not sig:
            raise WebhookVerificationError("Missing X-Shopify-Hmac-Sha256 header")
        digest = hmac.new(client_secret.encode("utf-8"), raw_body, hashlib.sha256).digest()
        expected = base64.b64encode(digest).decode("utf-8")
        if not constant_time_equals(expected, sig):
            raise WebhookVerificationError("Invalid Shopify X-Shopify-Hmac-Sha256 signature")
