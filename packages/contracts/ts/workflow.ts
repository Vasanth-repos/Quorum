export type WorkflowStatus =
  | 'RUNNING'
  | 'AWAITING_CUSTOMER'
  | 'AWAITING_APPROVAL'
  | 'PENDING_EXTERNAL_ACTION'
  | 'VERIFIED_PARTIAL_COMPLETION'
  | 'COMPLETED'
  | 'ESCALATED'
  | 'CANCELLED'
  | 'FAILED'
  | 'DEGRADED_MODEL_UNAVAILABLE';

export type WorkflowOutcomeType =
  | 'VERIFIED_RESOLUTION'
  | 'VERIFIED_PARTIAL_COMPLETION'
  | 'AWAITING_CUSTOMER'
  | 'AWAITING_APPROVAL'
  | 'PENDING_EXTERNAL_ACTION'
  | 'ESCALATED'
  | 'CANCELLED'
  | 'DEGRADED_MODEL_UNAVAILABLE';

export interface SubIssueStatus {
  intent: string;
  status:
    | 'RESOLVED'
    | 'AWAITING_CUSTOMER'
    | 'AWAITING_APPROVAL'
    | 'PENDING_EXTERNAL_ACTION'
    | 'ESCALATED'
    | 'DEFERRED_UNRESOLVED';
  outcome_summary: string;
  policy_clause?: string | null;
  requires_human_action: boolean;
}

export type ModelAvailabilityStatus =
  | 'MODEL_AVAILABLE'
  | 'MODEL_CREDENTIALS_MISSING'
  | 'MODEL_DEGRADED'
  | 'TEST_DOUBLE_ACTIVE';

export interface OperationalEvent {
  event_id: string;
  agent: string;
  event_type: string;
  status: string;
  timestamp: string;
  details: Record<string, unknown>;
}

export interface WorkflowRunOut {
  workflow_id: string;
  case_id: string;
  tenant_id: string;
  thread_id: string;
  status: WorkflowStatus;
  outcome_type?: WorkflowOutcomeType | null;
  active_agent: string;
  intent?: string | null;
  secondary_intents?: string[];
  sub_issues?: SubIssueStatus[];
  priority?: string | null;
  order_id?: string | null;
  model_status: ModelAvailabilityStatus;
  planner_model: string;
  worker_model: string;
  replan_count: number;
  retry_count: number;
  receipt_id?: string | null;
  verification_outcome?: string | null;
  facts_degraded?: boolean;
  degraded_sources?: string[];
  unknown_fields?: string[];
  evidence_status?: string | null;
  prompt_injection_detected?: boolean;
  tokens_used: number;
  token_budget: number;
  tool_calls_used: number;
  tool_call_budget: number;
  cancelled: boolean;
  deadline_at: string;
  operational_events: OperationalEvent[];
  created_at: string;
  updated_at: string;
}
