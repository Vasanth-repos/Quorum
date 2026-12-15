from __future__ import annotations

from quorum_contracts import (
    ConnectorCapabilityDeclaration,
    ConnectorDomain,
    ConnectorProvider,
    ProviderCatalogEntry,
)

from quorum_integrations.connectors.easypost import EASYPOST_CAPABILITIES
from quorum_integrations.connectors.hubspot import HUBSPOT_CAPABILITIES
from quorum_integrations.connectors.resend_email import RESEND_CAPABILITIES
from quorum_integrations.connectors.shopify import SHOPIFY_API_VERSION, SHOPIFY_CAPABILITIES
from quorum_integrations.connectors.stripe_payments import STRIPE_API_VERSION, STRIPE_CAPABILITIES
from quorum_integrations.connectors.zendesk import ZENDESK_CAPABILITIES


def sandbox_capabilities(domain: ConnectorDomain) -> ConnectorCapabilityDeclaration:
    return ConnectorCapabilityDeclaration(
        provider="sandbox",
        domain=domain,
        api_version="v1",
        supports_read=True,
        supports_write=domain != "payments",
        supports_idempotency=True,
        supports_reversal=True,
        supports_readback_verification=True,
        supports_webhooks=False,
        supports_pagination=True,
        supports_oauth_refresh=False,
        supports_refund_draft_handoff=domain == "payments",
        supports_refund_disbursement=False,
        required_scopes=[],
        restrictions=["SANDBOX_SIMULATION_ONLY", "NO_LIVE_DISBURSEMENT"],
    )


PROVIDER_CATALOG: dict[tuple[ConnectorProvider, ConnectorDomain], ProviderCatalogEntry] = {
    ("sandbox", "ticketing"): ProviderCatalogEntry(
        provider="sandbox",
        display_name="Quorum Sandbox Ticketing",
        domain="ticketing",
        pinned_api_version="v1",
        auth_type="none",
        capabilities=sandbox_capabilities("ticketing"),
        sandbox_setup_notes="Built-in persistent PostgreSQL/SQLite enterprise sandbox ticketing module.",
    ),
    ("sandbox", "oms"): ProviderCatalogEntry(
        provider="sandbox",
        display_name="Quorum Sandbox OMS",
        domain="oms",
        pinned_api_version="v1",
        auth_type="none",
        capabilities=sandbox_capabilities("oms"),
        sandbox_setup_notes="Built-in persistent PostgreSQL/SQLite enterprise sandbox OMS module.",
    ),
    ("sandbox", "crm"): ProviderCatalogEntry(
        provider="sandbox",
        display_name="Quorum Sandbox CRM",
        domain="crm",
        pinned_api_version="v1",
        auth_type="none",
        capabilities=sandbox_capabilities("crm"),
        sandbox_setup_notes="Built-in persistent PostgreSQL/SQLite enterprise sandbox CRM module.",
    ),
    ("sandbox", "carrier"): ProviderCatalogEntry(
        provider="sandbox",
        display_name="Quorum Sandbox Carrier",
        domain="carrier",
        pinned_api_version="v1",
        auth_type="none",
        capabilities=sandbox_capabilities("carrier"),
        sandbox_setup_notes="Built-in persistent PostgreSQL/SQLite enterprise sandbox Carrier module.",
    ),
    ("sandbox", "payments"): ProviderCatalogEntry(
        provider="sandbox",
        display_name="Quorum Sandbox Payments",
        domain="payments",
        pinned_api_version="v1",
        auth_type="none",
        capabilities=sandbox_capabilities("payments"),
        sandbox_setup_notes="Built-in refund eligibility and draft-staging sandbox module.",
    ),
    ("zendesk", "ticketing"): ProviderCatalogEntry(
        provider="zendesk",
        display_name="Zendesk Support API v2",
        domain="ticketing",
        pinned_api_version="v2",
        auth_type="oauth2",
        webhook_signature_header="X-Zendesk-Webhook-Signature",
        capabilities=ZENDESK_CAPABILITIES,
        sandbox_setup_notes=(
            "Configure your Zendesk sandbox subdomain URL (https://<sub >.zendesk.com), "
            "OAuth2 access_token/refresh_token or {email}/token API credentials, and webhook signing_secret."
        ),
        required_config_fields=["subdomain"],
        required_secret_fields=["access_token"],
    ),
    ("shopify", "oms"): ProviderCatalogEntry(
        provider="shopify",
        display_name="Shopify Admin GraphQL API",
        domain="oms",
        pinned_api_version=SHOPIFY_API_VERSION,
        auth_type="oauth2",
        webhook_signature_header="X-Shopify-Hmac-Sha256",
        capabilities=SHOPIFY_CAPABILITIES,
        sandbox_setup_notes=(
            "Create a Shopify Partners Development Store app with read_orders, write_orders, "
            "read_draft_orders, write_draft_orders scopes; supply https://<shop>.myshopify.com and X-Shopify-Access-Token."
        ),
        required_config_fields=["shop_domain"],
        required_secret_fields=["access_token", "client_secret"],
    ),
    ("hubspot", "crm"): ProviderCatalogEntry(
        provider="hubspot",
        display_name="HubSpot CRM API v3",
        domain="crm",
        pinned_api_version="v3",
        auth_type="oauth2",
        webhook_signature_header="X-HubSpot-Signature-v3",
        capabilities=HUBSPOT_CAPABILITIES,
        sandbox_setup_notes=(
            "Create a HubSpot Developer Test Account OAuth app with crm.objects.contacts.read "
            "and crm.objects.contacts.write; supply access_token and refresh_token."
        ),
        required_config_fields=["portal_id"],
        required_secret_fields=["access_token"],
    ),
    ("easypost", "carrier"): ProviderCatalogEntry(
        provider="easypost",
        display_name="EasyPost Trackers API v2",
        domain="carrier",
        pinned_api_version="v2",
        auth_type="basic_auth",
        webhook_signature_header="x-hmac-signature-v2",
        capabilities=EASYPOST_CAPABILITIES,
        sandbox_setup_notes=(
            "Use EasyPost Test API key (EZTK...) for sandbox environments and webhook_secret for x-hmac-signature-v2."
        ),
        required_config_fields=[],
        required_secret_fields=["api_key"],
    ),
    ("resend", "email"): ProviderCatalogEntry(
        provider="resend",
        display_name="Resend Email & Svix Webhook API",
        domain="email",
        pinned_api_version="v1",
        auth_type="bearer_token",
        webhook_signature_header="svix-signature",
        capabilities=RESEND_CAPABILITIES,
        sandbox_setup_notes=(
            "Supply a scoped Resend API key (re_...) and Svix webhook signing secret (whsec_...) for email.received events."
        ),
        required_config_fields=["from_address"],
        required_secret_fields=["api_key"],
    ),
    ("stripe", "payments"): ProviderCatalogEntry(
        provider="stripe",
        display_name="Stripe Payments Sandbox (Read-Only + Draft Handoff)",
        domain="payments",
        pinned_api_version=STRIPE_API_VERSION,
        auth_type="restricted_key",
        webhook_signature_header="Stripe-Signature",
        capabilities=STRIPE_CAPABILITIES,
        sandbox_setup_notes=(
            "Supply a Stripe Test Restricted Key (rk_test_...) with read-only permissions for PaymentIntents, Charges, "
            "and Refunds plus webhook signing_secret (whsec_...). Automated POST /v1/refunds disbursement is permanently disabled."
        ),
        required_config_fields=[],
        required_secret_fields=["restricted_api_key"],
    ),
}


def list_provider_catalog() -> list[ProviderCatalogEntry]:
    return list(PROVIDER_CATALOG.values())


def get_provider_entry(provider: ConnectorProvider, domain: ConnectorDomain) -> ProviderCatalogEntry | None:
    return PROVIDER_CATALOG.get((provider, domain))


def get_capability_declaration(
    provider: ConnectorProvider, domain: ConnectorDomain
) -> ConnectorCapabilityDeclaration:
    entry = get_provider_entry(provider, domain)
    if entry is not None:
        return entry.capabilities
    return sandbox_capabilities(domain)
