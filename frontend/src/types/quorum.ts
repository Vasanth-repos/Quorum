export type ChannelType = 'email' | 'chat' | 'web_form' | 'ticket_api';

export interface TicketMessage {
  sender: 'customer' | 'quorum-ai';
  channel: ChannelType;
  text: string;
  attachments?: string[];
  timestamp: string;
  status_at_reply?: string;
}

export interface CaseListItem {
  case_id: string;
  ticket_id: string;
  status: string;
  channel: ChannelType;
  linked_channels: string[];
  related_ticket_ids: string[];
  order_id: string | null;
  subject: string;
  intent_category: string | null;
  priority: string;
  assigned_team: string;
  identity_verified: boolean;
  fraud_flagged: boolean;
  pending_question: string | null;
  receipt_id: string | null;
  facts_degraded: boolean;
  created_at: string;
  updated_at: string;
}

export interface CaseDetail {
  case_id: string;
  ticket_id: string;
  status: string;
  channel: ChannelType;
  linked_channels: string[];
  related_ticket_ids: string[];
  order_id: string | null;
  intent_category: string | null;
  priority: string;
  assigned_team: string;
  messages: TicketMessage[];
  identity_verified: boolean;
  fraud_flagged: boolean;
  pending_question: string | null;
  otp_target_masked: string | null;
  active_node: string;
  plan: string[];
  classification?: Record<string, unknown>;
  verified_facts?: Record<string, unknown>;
  policy_decision?: Record<string, unknown>;
  state_diff?: Record<string, { before: unknown; after: unknown }>;
  receipt_id?: string | null;
  customer_reply?: string | null;
  agent_handoffs: Array<{ agent: string; timestamp: string; output: Record<string, unknown> }>;
  tool_calls: Array<{
    tool_name: string;
    tier: string;
    latency_ms?: number;
    status: string;
    idempotency_key?: string;
    attempts?: number;
  }>;
  duplicate_merged?: boolean;
  child_ticket_id?: string;
  match_type?: string;
}

export interface ApprovalItem {
  approval_id: string;
  case_id: string;
  ticket_id: string;
  action: string;
  tier: string;
  amount: number;
  clause_id: string;
  policy_version: string;
  risk_flags: string[];
  before_state: Record<string, unknown>;
  expected_after_state: Record<string, unknown>;
  proposed_payload: Record<string, unknown>;
  requires_second_approver: boolean;
  approver_1: string | null;
  approver_2: string | null;
  status: string;
  decision_note: string | null;
  created_at: string;
  resolved_at: string | null;
}

export interface HandoffItem {
  handoff_id: string;
  ticket_id: string;
  department: string;
  sla_hours: number;
  status: string;
  summary: string;
  evidence_pack: Record<string, unknown>;
  created_at: string;
}

export interface RefundDraftItem {
  refund_id: string;
  ticket_id: string;
  order_id: string;
  amount: number;
  currency: string;
  status: string;
  requires_second_approver: boolean;
  approver_1: string | null;
  approver_2: string | null;
  released_at: string | null;
  created_at: string;
}

export interface ChaosFlags {
  oms_503: boolean;
  payment_timeout: boolean;
  identity_mismatch: boolean;
  high_value_item: boolean;
  missing_order_id: boolean;
  prompt_injection: boolean;
  oms_failures: number;
  oms_circuit_open: boolean;
  updated_at: string;
}

export interface ProofReceipt {
  receipt_id: string;
  case_id: string;
  ticket_id: string;
  audit_entry_hash: string;
  request_summary: Record<string, unknown>;
  verified_facts: Record<string, unknown>;
  policy_decision: Record<string, unknown>;
  agent_handoffs: Array<Record<string, unknown>>;
  approval: Record<string, unknown> | null;
  tool_calls: Array<Record<string, unknown>>;
  state_diff: Record<string, unknown>;
  verified_at: string;
}

export interface EvalSuiteResult {
  quorum: Record<string, string | number>;
  baselines: Array<Record<string, string | number>>;
  targets: Record<string, string>;
  redteam_count: number;
}
