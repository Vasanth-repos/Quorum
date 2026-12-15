import type { OperationalEvent, WorkflowRunOut } from './workflow';

export interface OpsMetricDefinition {
  key: string;
  label: string;
  value: number;
  formula: string;
  source_table: string;
}

export interface OpsOverviewMetricsOut {
  tenant_id: string;
  computed_at: string;
  total_tickets: number;
  open_tickets: number;
  pending_approvals: number;
  escalated_tickets: number;
  sla_breached_tickets: number;
  verified_resolutions: number;
  active_workflows: number;
  mcp_tool_calls_total: number;
  mcp_tool_failures: number;
  open_incidents: number;
  dead_letter_jobs: number;
  active_alerts: number;
  metric_definitions: OpsMetricDefinition[];
}

export interface OpsTicketInboxItem {
  ticket_id: string;
  case_id?: string | null;
  workflow_id?: string | null;
  workflow_status?: string | null;
  subject: string;
  customer_id?: string | null;
  identity_verified: boolean;
  order_id?: string | null;
  primary_channel: string;
  status: string;
  priority: string;
  urgency: string;
  primary_intent: string;
  prompt_injection_detected: boolean;
  clarification_needed: boolean;
  assigned_to_user_id?: string | null;
  assigned_at?: string | null;
  sla_resolution_due_at: string;
  sla_breached: boolean;
  sla_remaining_minutes: number;
  created_at: string;
  updated_at: string;
}

export interface OpsApprovalDetailOut {
  approval_id: string;
  tenant_id: string;
  case_id: string;
  ticket_id?: string | null;
  decision_id: string;
  order_id?: string | null;
  workflow_id?: string | null;
  proposed_action: string;
  parameters: Record<string, unknown>;
  parameters_hash: string;
  amount_minor: number;
  currency: string;
  evidence_refs: Array<{
    source: string;
    record_id: string;
    provenance?: string | null;
    summary: string;
  }>;
  policy_version: string;
  policy_pack: string;
  rule_id?: string | null;
  risk_tier: 'T0' | 'T1' | 'T2';
  clause_ids: string[];
  before_preview: Record<string, unknown>;
  after_preview: Record<string, unknown>;
  evidence_freshness_label: string;
  requires_explicit_review: boolean;
  required_roles: string[];
  requires_dual_approval: boolean;
  requested_by_user_id: string;
  status: string;
  approver_1_user_id?: string | null;
  approver_1_role?: string | null;
  approved_1_at?: string | null;
  approver_2_user_id?: string | null;
  approver_2_role?: string | null;
  approved_2_at?: string | null;
  decision_note?: string | null;
  info_request_prompt?: string | null;
  expires_at: string;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface OpsApprovalReviewDecisionRequest {
  decision: 'approve' | 'reject' | 'request_info';
  confirm_exact_action_reviewed: boolean;
  expected_proposed_action: string;
  expected_amount_minor: number;
  note: string;
  auto_resume_workflow?: boolean;
}

export interface OpsApprovalReviewDecisionOut {
  approval: OpsApprovalDetailOut;
  workflow?: WorkflowRunOut | null;
}

export interface OpsEscalationItem {
  ticket_id: string;
  case_id?: string | null;
  workflow_id?: string | null;
  subject: string;
  customer_id?: string | null;
  order_id?: string | null;
  priority: string;
  status: string;
  assigned_to_user_id?: string | null;
  assigned_at?: string | null;
  escalated_at?: string | null;
  sla_resolution_due_at: string;
  sla_breached: boolean;
  sla_remaining_minutes: number;
  incident_id?: string | null;
  incident_summary?: string | null;
}

export interface OpsMCPOperationItem {
  operation_id: string;
  tenant_id: string;
  case_id: string;
  workflow_id?: string | null;
  agent_id: string;
  actor_user_id: string;
  actor_role: string;
  tool_name: string;
  risk_tier: string;
  policy_decision_id?: string | null;
  approval_id?: string | null;
  idempotency_key?: string | null;
  redacted_input: Record<string, unknown>;
  redacted_output: Record<string, unknown>;
  status: string;
  error_reason?: string | null;
  verification_strategy: string;
  latency_ms: number;
  created_at: string;
}

export interface OpsFullProofReceipt {
  receipt_id: string;
  case_id: string;
  workflow_id: string;
  action_id: string;
  ticket_id?: string | null;
  tenant_id: string;
  proposed_action: string;
  verification_outcome: string;
  policy_pack: string;
  policy_version: string;
  clause_ids: string[];
  approval_references: Record<string, unknown>;
  source_identifiers: Record<string, unknown>;
  redacted_before_state: Record<string, unknown>;
  redacted_after_state: Record<string, unknown>;
  expected_postconditions: Record<string, unknown>;
  state_diff: Record<string, unknown>;
  compensation: Record<string, unknown>;
  unresolved_dependencies: Record<string, unknown>[];
  poll_attempts: number;
  audit_seq_id: number;
  audit_entry_hash: string;
  verified_at: string;
  created_at: string;
}

export interface OpsKBDocumentItem {
  document_id: string;
  tenant_id: string;
  doc_key: string;
  title: string;
  category: string;
  source_format: string;
  access_level: string;
  version_number: number;
  policy_version: string;
  content_hash: string;
  status: string;
  is_synthetic_policy: boolean;
  clause_ids: string[];
  effective_from: string;
  expires_at?: string | null;
  chunk_count: number;
  embedding_provider: string;
  injection_flagged: boolean;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface OpsCaseWorkspaceOut {
  ticket?: {
    ticket_id: string;
    customer_id?: string | null;
    order_id?: string | null;
    subject: string;
    status: string;
    priority: string;
    urgency: string;
    primary_channel: string;
    primary_intent: string;
    confidence: number;
    risk_indicators: string[];
    prompt_injection_detected: boolean;
    clarification_needed: boolean;
    clarification_question?: string | null;
    assigned_to_user_id?: string | null;
    sla_resolution_due_at: string;
    messages: Array<{
      message_id: string;
      channel: string;
      sender_type: string;
      sender_ref_redacted: string;
      redacted_text: string;
      received_at: string;
    }>;
    lifecycle_events: Array<{
      event_id: string;
      from_status?: string | null;
      to_status: string;
      actor_role: string;
      reason: string;
      occurred_at: string;
    }>;
  } | null;
  workflow?: (WorkflowRunOut & {
    proposed_plan?: {
      intent: string;
      proposed_action: string;
      rationale: string;
      steps: Array<{ step_id: string; agent: string; action: string; description: string }>;
    } | null;
    evidence_refs?: Array<{ source: string; record_id: string; provenance?: string; summary: string }>;
    operational_events: OperationalEvent[];
    state_history?: Array<Record<string, unknown>>;
    customer_reply?: string | null;
  }) | null;
  operations: OpsMCPOperationItem[];
  approvals: OpsApprovalDetailOut[];
  proof_receipt?: OpsFullProofReceipt | null;
  attachments: Array<{
    attachment_id: string;
    filename: string;
    content_type: string;
    size_bytes: number;
    scan_status: string;
    quarantine_reason?: string | null;
    created_at: string;
  }>;
}

export interface OpsPolicyRuleOut {
  id: string;
  title: string;
  clause: string;
  applies_to: string;
  eligible_when: string[];
  tier: Record<string, unknown>;
  action?: string | null;
  reversible: boolean;
  required_approval_roles: string[];
  description: string;
}

export interface OpsPolicyPackOut {
  policy_pack: string;
  version: string;
  effective_from?: string | null;
  expires_at?: string | null;
  is_synthetic: boolean;
  expired: boolean;
  thresholds: Record<string, unknown>;
  rules: OpsPolicyRuleOut[];
}

export interface OpsUserRoleItem {
  user_id: string;
  email: string;
  full_name: string;
  role: string;
  linked_customer_id?: string | null;
  is_active: boolean;
  permissions: string[];
}

export interface OpsTenantSettingsOut {
  tenant_id: string;
  tenant_name: string;
  status: string;
  environment: string;
  oidc_mode: string;
  chaos_switchboard_enabled: boolean;
  planner_model: string;
  worker_model: string;
  users: OpsUserRoleItem[];
}

export interface OpsWebSocketEvent {
  type: 'connected' | 'pong' | 'ops_event';
  tenant_id?: string | null;
  event_name?: string | null;
  workflow_id?: string | null;
  case_id?: string | null;
  ticket_id?: string | null;
  approval_id?: string | null;
  status?: string | null;
  detail?: string | null;
  timestamp: string;
}
