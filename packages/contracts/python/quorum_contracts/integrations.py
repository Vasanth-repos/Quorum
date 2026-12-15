from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

ConnectorDomain = Literal["ticketing", "oms", "crm", "carrier", "email", "payments"]
ConnectorProvider = Literal[
    "sandbox",
    "zendesk",
    "shopify",
    "hubspot",
    "easypost",
    "resend",
    "stripe",
]
ConnectorEnvironment = Literal["sandbox", "production"]
ConnectorAuthType = Literal["oauth2", "bearer_token", "api_token", "basic_auth", "restricted_key", "none"]
ConnectorHealthState = Literal["UNKNOWN", "HEALTHY", "DEGRADED", "UNHEALTHY"]
WebhookProcessingStatus = Literal["RECEIVED", "PROCESSED", "DUPLICATE", "IGNORED", "FAILED"]
SyncRunStatus = Literal["RUNNING", "SUCCEEDED", "PARTIAL", "FAILED"]


class ConnectorCapabilityDeclaration(BaseModel):
    provider: ConnectorProvider
    domain: ConnectorDomain
    api_version: str
    supports_read: bool = True
    supports_write: bool = False
    supports_idempotency: bool = False
    supports_reversal: bool = False
    supports_readback_verification: bool = False
    supports_webhooks: bool = False
    supports_pagination: bool = False
    supports_oauth_refresh: bool = False
    supports_refund_draft_handoff: bool = False
    supports_refund_disbursement: Literal[False] = False
    required_scopes: list[str] = Field(default_factory=list)
    restrictions: list[str] = Field(default_factory=list)


class ProviderCatalogEntry(BaseModel):
    provider: ConnectorProvider
    display_name: str
    domain: ConnectorDomain
    pinned_api_version: str
    auth_type: ConnectorAuthType
    webhook_signature_header: str | None = None
    capabilities: ConnectorCapabilityDeclaration
    sandbox_setup_notes: str
    required_config_fields: list[str] = Field(default_factory=list)
    required_secret_fields: list[str] = Field(default_factory=list)


class ConnectorUpsertRequest(BaseModel):
    connector_id: str | None = None
    domain: ConnectorDomain
    provider: ConnectorProvider
    environment_mode: ConnectorEnvironment = "sandbox"
    api_version: str | None = None
    base_url: str = Field(min_length=8, max_length=512)
    is_enabled: bool = True
    activate_for_domain: bool = False
    granted_scopes: list[str] = Field(default_factory=list)
    config: dict[str, Any] = Field(default_factory=dict)
    credentials: dict[str, Any] = Field(default_factory=dict)


class ConnectorConfigOut(BaseModel):
    connector_id: str
    tenant_id: str
    domain: ConnectorDomain
    provider: ConnectorProvider
    environment_mode: ConnectorEnvironment
    api_version: str
    base_url: str
    is_enabled: bool
    is_active_for_domain: bool
    granted_scopes: list[str] = Field(default_factory=list)
    has_credentials: bool = False
    credential_hints: dict[str, str] = Field(default_factory=dict)
    token_expires_at: datetime | None = None
    capabilities: ConnectorCapabilityDeclaration
    config: dict[str, Any] = Field(default_factory=dict)
    health_status: ConnectorHealthState = "UNKNOWN"
    last_health_check_at: datetime | None = None
    last_health_error: str | None = None
    last_sync_cursor: str | None = None
    last_synced_at: datetime | None = None
    version: int = 1
    created_at: datetime
    updated_at: datetime


class ConnectorConnectionTestOut(BaseModel):
    connector_id: str
    tenant_id: str
    domain: ConnectorDomain
    provider: ConnectorProvider
    healthy: bool
    latency_ms: float | None = None
    detail: str | None = None
    checked_at: datetime


class ConnectorSyncRequest(BaseModel):
    max_pages: int = Field(default=3, ge=1, le=20)
    page_size: int = Field(default=25, ge=1, le=100)
    reset_cursor: bool = False


class ConnectorSyncRunOut(BaseModel):
    sync_id: str
    tenant_id: str
    connector_id: str
    domain: ConnectorDomain
    provider: ConnectorProvider
    sync_type: str
    status: SyncRunStatus
    cursor_before: str | None = None
    cursor_after: str | None = None
    records_fetched: int = 0
    cases_created: int = 0
    cases_updated: int = 0
    error_detail: str | None = None
    started_at: datetime
    completed_at: datetime | None = None


class WebhookEventLogOut(BaseModel):
    webhook_event_id: str
    tenant_id: str
    connector_id: str | None = None
    provider: ConnectorProvider
    domain: ConnectorDomain
    external_event_id: str
    event_type: str
    signature_verified: bool
    replay_timestamp: datetime | None = None
    processing_status: WebhookProcessingStatus
    redacted_summary: dict[str, Any] = Field(default_factory=dict)
    linked_ticket_id: str | None = None
    linked_workflow_id: str | None = None
    error_detail: str | None = None
    received_at: datetime
    processed_at: datetime | None = None


class ConnectorWebhookIngressOut(BaseModel):
    accepted: bool
    duplicate: bool = False
    webhook_event_id: str
    processing_status: WebhookProcessingStatus
    linked_ticket_id: str | None = None
    linked_workflow_id: str | None = None
    detail: str


class ConnectorReconcileOut(BaseModel):
    tenant_id: str
    checked_connectors: int
    reconciled_operations: int
    failed_webhooks_requeued: int
    details: list[str] = Field(default_factory=list)
