export interface TenantBudgetStatusOut {
  tenant_id: string;
  window_date: string;
  tokens_used: number;
  token_limit: number;
  cost_usd: number;
  cost_limit_usd: number;
  utilization_ratio: number;
  status: 'OK' | 'WARNING' | 'EXCEEDED';
  updated_at: string;
}

export interface LangfuseTraceSummaryOut {
  trace_id: string;
  correlation_id: string;
  tenant_id: string;
  case_id?: string | null;
  workflow_id?: string | null;
  agent_name: string;
  model_id: string;
  status: string;
  latency_ms: number;
  tokens_used: number;
  cost_usd: number;
  sampled_for_export: boolean;
  exported: boolean;
  redacted_input_preview: string;
  redacted_output_preview: string;
  created_at: string;
}

export interface ObservabilitySummaryOut {
  environment: string;
  prometheus_enabled: boolean;
  langfuse_enabled: boolean;
  langfuse_configured: boolean;
  langfuse_sample_rate: number;
  telemetry_retention_days: number;
  queue_depth: number;
  oldest_job_age_seconds: number;
  worker_healthy: boolean;
  verified_resolution_rate: number;
  escalation_rate: number;
  approval_rate: number;
  sla_violations_count: number;
  verification_failures_count: number;
  cache_hits: number;
  cache_misses: number;
  backpressure_rejections: number;
  active_in_flight_requests: number;
  db_pool_info: Record<string, unknown>;
  tenant_budget: TenantBudgetStatusOut;
}
