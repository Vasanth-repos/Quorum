import type { RiskTier } from './policy';

export type AgentIdentity =
  | 'intake'
  | 'classifier'
  | 'retrieval'
  | 'policy_verifier'
  | 'executor'
  | 'verifier'
  | 'communicator';

export type MCPOperationStatus =
  | 'SUCCEEDED'
  | 'DENIED'
  | 'FAILED'
  | 'OUTCOME_UNCERTAIN'
  | 'RECONCILED';

export interface MCPToolDefinitionOut {
  tool_name: string;
  domain: 'crm' | 'oms' | 'billing' | 'carrier' | 'knowledge' | 'ticketing' | 'payments';
  description: string;
  permitted_agents: AgentIdentity[];
  required_permissions: string[];
  risk_tier: RiskTier;
  timeout_seconds: number;
  is_write: boolean;
  idempotency_required: boolean;
  policy_required: boolean;
  verification_strategy: string;
  supports_remote_reconciliation: boolean;
  input_schema: Record<string, unknown>;
}

export interface MCPOperationRecordOut {
  operation_id: string;
  tenant_id: string;
  case_id: string;
  workflow_id: string;
  agent_id: string;
  actor_user_id: string;
  actor_role: string;
  tool_name: string;
  risk_tier: RiskTier;
  policy_decision_id?: string | null;
  approval_id?: string | null;
  idempotency_key?: string | null;
  redacted_input: Record<string, unknown>;
  redacted_output?: Record<string, unknown> | null;
  status: MCPOperationStatus;
  verification_strategy: string;
  latency_ms: number;
  error_detail?: string | null;
  created_at: string;
  updated_at: string;
}
