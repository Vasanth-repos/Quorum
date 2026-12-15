# Enterprise Integration Framework — Quorum (Phase 14)

**Status:** Pre-Production Framework & Connector Contracts Implemented (Live Vendor Sandbox Accounts Unverified Locally)

---

## 1. Architecture Overview

Quorum separates core multi-agent orchestration (`intake -> classifier -> retrieval -> policy_verifier -> executor -> verifier -> communicator`) from external SaaS protocols behind capability-aware adapter boundaries:

1. **Provider Connectors (`integrations/quorum_integrations/connectors/`)** translate vendor APIs, pagination cursors, OAuth refreshes, rate limits, and webhook signatures to/from Quorum's canonical contracts (`packages/contracts/`).
2. **Encrypted Credential Vault (`apps/api/quorum_api/integrations_service/vault.py`)** encrypts secrets at rest (`Fernet` `enc:v1:...` derived from `QUORUM_CONNECTOR_ENCRYPTION_KEY`), rejects over-broad admin/refund-disbursement scopes, and isolates `sandbox` vs `production` keys.
3. **Runtime Connector Dispatch (`apps/api/quorum_api/integrations_service/runtime.py`, `dispatch.py`)** allows per-tenant, per-domain swapping (`sandbox` <-> `zendesk`, `shopify`, `hubspot`, `easypost`, `resend`, `stripe`) via `connector_configs` without changing core agent logic.
4. **Deterministic Capability Enforcement**: Every connector exposes `ConnectorCapabilityDeclaration`. `MCPToolGateway` and `PolicyEngine` inspect capability flags before authorization/execution:
   - `supports_refund_disbursement` is permanently `False` on every Quorum connector (`AGENTS.md` §2 invariant #5).
   - If `supports_idempotency=False` (e.g., HubSpot `PATCH /crm/v3/objects/contacts/{id}`), automated MCP writes are rejected (`HTTP 409`).
   - If `supports_reversal=False` or `supports_readback_verification=False` (e.g., EasyPost Trackers, Resend Email), `effective_adapter_capability_flags` forces `adapter_supports_reversal=False`, escalating reversible `T1` actions to human `T2` approval.

---

## 2. Supported Provider Contracts (Pinned API Versions & Verified Official Endpoints)

| Domain | Provider | API Version | Auth & Least-Privilege Scopes | Key Endpoints & Pagination | Webhook Header & Signing Spec | Capability Restrictions |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Ticketing** | **Zendesk Support** (`zendesk.py`) | `v2` | OAuth2 Bearer (`POST /oauth/tokens` refresh w/ token rotation) or `{email}/token` Basic Auth; `tickets:read`, `tickets:write` | `GET /api/v2/tickets.json?page[size]=...&page[after]=...`, `POST /api/v2/tickets.json`, `PUT /api/v2/tickets/{id}.json`, HTTP `429` `Retry-After` | `X-Zendesk-Webhook-Signature` & `X-Zendesk-Webhook-Signature-Timestamp` (`base64(HMAC-SHA256(secret, ts + body))`) | 30 updates per 10m per user/ticket; closed tickets immutable |
| **OMS** | **Shopify Admin** (`shopify.py`) | `2025-01` | Offline/Online `X-Shopify-Access-Token`; `read_orders`, `write_orders`, `read_draft_orders`, `write_draft_orders`, `read_customers` | `POST /admin/api/2025-01/graphql.json` (`orders(first:, after:)`, `orderUpdate`, `draftOrderCreate`, `draftOrderDelete`), GraphQL throttle status | `X-Shopify-Hmac-Sha256` (`base64(HMAC-SHA256(client_secret, raw_body))`) + `X-Shopify-Event-Id` | Replacements staged as Draft Orders only; no automated capture/disbursement |
| **CRM** | **HubSpot CRM** (`hubspot.py`) | `v3` | OAuth2 Bearer (`POST /oauth/v1/token` refresh); `crm.objects.contacts.read`, `crm.objects.contacts.write` | `GET /crm/v3/objects/contacts?limit=&after=`, `POST /crm/v3/objects/contacts/search`, `PATCH /crm/v3/objects/contacts/{contactId}` | `X-HubSpot-Signature-v3` & `X-HubSpot-Request-Timestamp` (`base64(HMAC-SHA256(client_secret, method + uri + body + ts))`) | `supports_idempotency=False` -> automated CRM writes blocked by gateway |
| **Carrier** | **EasyPost** (`easypost.py`) | `v2` | HTTP Basic Auth (`EZTK...` sandbox / `EZAK...` prod); `trackers:read`, `trackers:write` | `GET /v2/trackers?page_size=&after_id=`, `GET /v2/trackers/{id}`, `POST /v2/trackers` | `x-hmac-signature-v2` (`hmac-sha256-hex=<hex>` over `x-timestamp + method + x-path + body`) | `supports_reversal=False`; carrier investigations blocked from automatic write |
| **Email** | **Resend** (`resend_email.py`) | `v1` | Bearer token (`re_...`); `emails:send`, `domains:read` | `POST /emails` (`Idempotency-Key` header), `GET /emails/{id}`, `GET /domains` | Svix `svix-id`, `svix-timestamp`, `svix-signature` (`v1,<base64>` HMAC-SHA256 over `id.ts.body` using Base64 key after `whsec_`) | `supports_reversal=False` (sent emails cannot be un-sent) |
| **Payments** | **Stripe Sandbox** (`stripe_payments.py`) | `2025-01-27.acacia` | Restricted Key (`rk_test_...` / `rk_live_...`); `rak_payment_intents_read`, `rak_charges_read`, `rak_refunds_read` | `GET /v1/payment_intents/{id}`, `GET /v1/refunds?starting_after=` (`POST /v1/refunds` intentionally excluded) | `Stripe-Signature` (`t=...,v1=<hex>` over `t.body`) | Read-only verification + Quorum `STAGED_DRAFT` handoff only; live keys forbidden in sandbox |

---

## 3. Sandbox Setup & Per-Tenant Activation

1. Set a non-default vault key in `.env`:
   - `QUORUM_CONNECTOR_ENCRYPTION_KEY=<random-32+-byte-secret>` (required non-default when `QUORUM_ENV=production`)
   - `QUORUM_WEBHOOK_REPLAY_WINDOW_SECONDS=300`
2. Authenticate as `tenant_admin` (`admin1@quorum.local` or tenant owner) and register sandbox credentials via `POST /api/v1/integrations/connectors`.
3. Verify connectivity (`POST /api/v1/integrations/connectors/{connector_id}/test`), trigger incremental cursor sync (`POST /api/v1/integrations/connectors/{connector_id}/sync`), and switch domain traffic cleanly (`POST /api/v1/integrations/connectors/{connector_id}/activate`).
4. Configure external provider webhooks to deliver signed POST requests to:
   `POST /api/v1/integrations/webhooks/{tenant_id}/{provider}`

---

## 4. Security Guarantees & Unresolved External Dependencies

- **Replay & Deduplication**: Signed webhooks enforce `QUORUM_WEBHOOK_REPLAY_WINDOW_SECONDS` (`300s` default) and database uniqueness `uq_webhook_tenant_provider_event` on `(tenant_id, provider, external_event_id)`.
- **Credential Isolation**: `sandbox-default` cannot store `production` connectors; `environment_mode=production` is rejected when `QUORUM_ENV!=production`; sandbox Stripe/EasyPost reject `rk_live_` / `EZAK` prefixes. Plaintext credentials are never serialized back over API or written into `connector_webhook_events`.
- **Unresolved External Dependencies**: No live vendor sandbox accounts (Zendesk developer instance, Shopify Partners development store, HubSpot developer portal, EasyPost test account, Resend domain key, Stripe test restricted key) or inbound public webhook tunnel exist in this offline workspace. Connector HTTP payloads, pagination, rate-limit handling, and cryptographic webhook signatures are verified via `httpx.MockTransport` contract harnesses (`tests/unit/test_phase14_connectors.py`, `tests/integration/test_phase14_integrations_framework.py`); live network round-trips against third-party SaaS sandboxes remain **unverified until credentials and endpoints are supplied**.
