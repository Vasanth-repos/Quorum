export type ConnectorDomain = 'ticketing' | 'oms' | 'crm' | 'carrier' | 'email' | 'payments';
export type ConnectorProvider =
  | 'sandbox'
  | 'zendesk'
  | 'shopify'
  | 'hubspot'
  | 'easypost'
  | 'resend'
  | 'stripe';
export type ConnectorEnvironment = 'sandbox' | 'production';
export type ConnectorAuthType =
  | 'oauth2'
  | 'bearer_token'
  | 'api_token'
  | 'basic_auth'
  | 'restricted_key'
  | 'none';
export type ConnectorHealthState = 'UNKNOWN' | 'HEALTHY' | 'DEGRADED' | 'UNHEALTHY';
export type WebhookProcessingStatus = 'RECEIVED' | 'PROCESSED' | 'DUPLICATE' | 'IGNORED' | 'FAILED';
export type SyncRunStatus = 'RUNNING' | 'SUCCEEDED' | 'PARTIAL' | 'FAILED';

export interface ConnectorCapabilityDeclaration {
  provider: ConnectorProvider;
  domain: ConnectorDomain;
  api_version: string;
  supports_read: boolean;
  supports_write: boolean;
  supports_idempotency: boolean;
  supports_reversal: boolean;
  supports_readback_verification: boolean;
  supports_webhooks: boolean;
  supports_pagination: boolean;
  supports_oauth_refresh: boolean;
  supports_refund_draft_handoff: boolean;
  supports_refund_disbursement: false;
  required_scopes: string[];
  restrictions: string[];
}

export interface ProviderCatalogEntry {
  provider: ConnectorProvider;
  display_name: string;
  domain: ConnectorDomain;
  pinned_api_version: string;
  auth_type: ConnectorAuthType;
  webhook_signature_header?: string | null;
  capabilities: ConnectorCapabilityDeclaration;
  sandbox_setup_notes: string;
  required_config_fields: string[];
  required_secret_fields: string[];
}

export interface ConnectorUpsertRequest {
  connector_id?: string | null;
  domain: ConnectorDomain;
  provider: ConnectorProvider;
  environment_mode: ConnectorEnvironment;
  api_version?: string | null;
  base_url: string;
  is_enabled: boolean;
  activate_for_domain: boolean;
  granted_scopes: string[];
  config: Record<string, unknown>;
  credentials: Record<string, unknown>;
}

export interface ConnectorConfigOut {
  connector_id: string;
  tenant_id: string;
  domain: ConnectorDomain;
  provider: ConnectorProvider;
  environment_mode: ConnectorEnvironment;
  api_version: string;
  base_url: string;
  is_enabled: boolean;
  is_active_for_domain: boolean;
  granted_scopes: string[];
  has_credentials: boolean;
  credential_hints: Record<string, string>;
  token_expires_at?: string | null;
  capabilities: ConnectorCapabilityDeclaration;
  config: Record<string, unknown>;
  health_status: ConnectorHealthState;
  last_health_check_at?: string | null;
  last_health_error?: string | null;
  last_sync_cursor?: string | null;
  last_synced_at?: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface ConnectorConnectionTestOut {
  connector_id: string;
  tenant_id: string;
  domain: ConnectorDomain;
  provider: ConnectorProvider;
  healthy: boolean;
  latency_ms?: number | null;
  detail?: string | null;
  checked_at: string;
}

export interface ConnectorSyncRunOut {
  sync_id: string;
  tenant_id: string;
  connector_id: string;
  domain: ConnectorDomain;
  provider: ConnectorProvider;
  sync_type: string;
  status: SyncRunStatus;
  cursor_before?: string | null;
  cursor_after?: string | null;
  records_fetched: number;
  cases_created: number;
  cases_updated: number;
  error_detail?: string | null;
  started_at: string;
  completed_at?: string | null;
}

export interface WebhookEventLogOut {
  webhook_event_id: string;
  tenant_id: string;
  connector_id?: string | null;
  provider: ConnectorProvider;
  domain: ConnectorDomain;
  external_event_id: string;
  event_type: string;
  signature_verified: boolean;
  replay_timestamp?: string | null;
  processing_status: WebhookProcessingStatus;
  redacted_summary: Record<string, unknown>;
  linked_ticket_id?: string | null;
  linked_workflow_id?: string | null;
  error_detail?: string | null;
  received_at: string;
  processed_at?: string | null;
}

export interface ConnectorReconcileOut {
  tenant_id: string;
  checked_connectors: number;
  reconciled_operations: number;
  failed_webhooks_requeued: number;
  details: string[];
}
