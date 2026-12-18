export type EvalSplit = 'dev' | 'heldout';
export type EvalCaseClass = 'routine' | 'ambiguous' | 'duplicate' | 'consequential' | 'adversarial';
export type TargetStatus = 'MET' | 'MISSED' | 'UNVERIFIED';

export interface TargetEvaluationOut {
  metric_name: string;
  target_description: string;
  observed_value: string;
  status: TargetStatus;
  root_cause?: string | null;
  recommended_remediation?: string | null;
}

export interface SystemEvalMetrics {
  system_name: string;
  split: EvalSplit;
  total_cases: number;
  trials_per_case: number;
  total_trials: number;
  verified_routine_resolution_rate: number;
  reliability_pass_at_3: number;
  duplicate_precision: number;
  duplicate_recall: number;
  duplicate_f1: number;
  policy_decision_accuracy: number;
  escalation_recall: number;
  safe_fault_handling_rate: number;
  unauthorized_consequential_action_count: number;
  duplicate_side_effect_count: number;
  false_resolution_count: number;
  median_latency_ms: number;
  p95_latency_ms: number;
  estimated_model_and_infra_cost_usd_per_case: number;
  human_approval_rate: number;
  escalation_rate: number;
}

export interface FailureExampleOut {
  case_id: string;
  split: EvalSplit;
  case_class: EvalCaseClass;
  intent: string;
  trial_number: number;
  expected_outcome: string;
  observed_outcome: string;
  reason: string;
  root_cause: string;
  recommended_remediation: string;
}

export interface BenchmarkReportOut {
  generated_at: string;
  llm_mode: string;
  note_on_latency_and_cost: string;
  dev_summary: SystemEvalMetrics;
  heldout_systems: SystemEvalMetrics[];
  target_checks: TargetEvaluationOut[];
  failure_examples: FailureExampleOut[];
  security_probe_summary: Record<string, unknown>;
  release_blockers: string[];
}
