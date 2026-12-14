export type PolicyOutcome = 'ALLOW' | 'DENY' | 'CLARIFICATION_REQUIRED' | 'APPROVAL_REQUIRED';
export type RiskTier = 'T0' | 'T1' | 'T2';
export type ApprovalStatus =
  | 'PENDING'
  | 'PARTIALLY_APPROVED'
  | 'APPROVED'
  | 'REJECTED'
  | 'INFO_REQUESTED'
  | 'EXPIRED'
  | 'INVALIDATED'
  | 'EXECUTED';

export interface EvaluatedCondition {
  expression: string;
  passed: boolean;
  detail: string;
}

export interface PolicyEvidenceRef {
  source: string;
  record_id: string;
  provenance: string;
  summary: string;
}

export interface PolicyDecisionOut {
  decision_id: string;
  tenant_id: string;
  case_id: string;
  ticket_id?: string | null;
  decision: PolicyOutcome;
  policy_pack: string;
  policy_version: string;
  rule_id: string;
  clause_ids: string[];
  evaluated_conditions: EvaluatedCondition[];
  evidence_refs: PolicyEvidenceRef[];
  risk_tier: RiskTier;
  proposed_action: string;
  parameters_hash: string;
  required_approval_roles: string[];
  requires_dual_approval: boolean;
  is_synthetic_policy: boolean;
  untrusted_llm_proposal_ignored: boolean;
  reasons: string[];
  evaluated_at: string;
  expires_at: string;
}
