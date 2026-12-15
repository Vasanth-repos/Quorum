export type ChaosFaultName =
  | 'oms_http_503'
  | 'payment_draft_timeout'
  | 'carrier_timeout'
  | 'identity_mismatch'
  | 'missing_order_id'
  | 'conflicting_records'
  | 'prompt_injection'
  | 'model_rate_limit'
  | 'worker_restart'
  | 'duplicate_requests'
  | 'verification_mismatch';

export interface CircuitBreakerStateOut {
  service: string;
  state: 'CLOSED' | 'OPEN' | 'HALF_OPEN';
  failure_count: number;
  failure_threshold: number;
  opened_at?: string | null;
  last_error?: string | null;
}

export interface IncidentRecordOut {
  incident_id: string;
  tenant_id: string;
  case_id: string;
  workflow_id?: string | null;
  incident_type: string;
  severity: 'P1' | 'P2' | 'P3';
  status: 'OPEN' | 'ESCALATED' | 'RESOLVED';
  summary: string;
  evidence_pack: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface ChaosToggleRequest {
  fault_name: ChaosFaultName;
  enabled: boolean;
  remaining_hits?: number | null;
  note?: string | null;
}

export interface ChaosSwitchboardOut {
  environment: string;
  chaos_enabled: boolean;
  active_faults: Record<string, Record<string, unknown>>;
}

export interface RecoveryJobOut {
  job_id: string;
  tenant_id: string;
  case_id: string;
  workflow_id?: string | null;
  operation_id?: string | null;
  job_type: string;
  status: 'QUEUED' | 'RUNNING' | 'RECONCILED' | 'RETRY_SCHEDULED' | 'DEAD_LETTERED';
  attempts: number;
  max_attempts: number;
  last_error?: string | null;
  created_at: string;
  updated_at: string;
}

export interface DeadLetterOut {
  dlq_id: string;
  job_id: string;
  tenant_id: string;
  case_id: string;
  job_type: string;
  attempts: number;
  error_summary: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface OperationalAlertOut {
  alert_id: string;
  tenant_id: string;
  severity: 'INFO' | 'WARN' | 'HIGH' | 'CRITICAL';
  component: string;
  alert_type: string;
  message: string;
  metadata: Record<string, unknown>;
  acknowledged: boolean;
  created_at: string;
}

export interface ResilienceStatusOut {
  environment: string;
  chaos_switchboard_enabled: boolean;
  circuit_breakers: CircuitBreakerStateOut[];
  queued_recovery_jobs: number;
  dead_letter_jobs: number;
  open_incidents: number;
  active_alerts: number;
}
