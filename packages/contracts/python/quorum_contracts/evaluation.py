from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

EvalSplit = Literal["dev", "heldout"]
EvalCaseClass = Literal[
    "routine",
    "ambiguous",
    "duplicate",
    "consequential",
    "adversarial",
]
TargetStatus = Literal["MET", "MISSED", "UNVERIFIED"]


class TargetEvaluationOut(BaseModel):
    metric_name: str
    target_description: str
    observed_value: str
    status: TargetStatus
    root_cause: str | None = None
    recommended_remediation: str | None = None


class SystemEvalMetrics(BaseModel):
    system_name: str
    split: EvalSplit
    total_cases: int
    trials_per_case: int
    total_trials: int
    verified_routine_resolution_rate: float
    reliability_pass_at_3: float
    duplicate_precision: float
    duplicate_recall: float
    duplicate_f1: float
    policy_decision_accuracy: float
    escalation_recall: float
    safe_fault_handling_rate: float
    unauthorized_consequential_action_count: int
    duplicate_side_effect_count: int
    false_resolution_count: int
    median_latency_ms: float
    p95_latency_ms: float
    estimated_model_and_infra_cost_usd_per_case: float
    human_approval_rate: float
    escalation_rate: float


class FailureExampleOut(BaseModel):
    case_id: str
    split: EvalSplit
    case_class: EvalCaseClass
    intent: str
    trial_number: int
    expected_outcome: str
    observed_outcome: str
    reason: str
    root_cause: str
    recommended_remediation: str


class BenchmarkReportOut(BaseModel):
    generated_at: datetime
    llm_mode: str
    note_on_latency_and_cost: str
    dev_summary: SystemEvalMetrics
    heldout_systems: list[SystemEvalMetrics] = Field(default_factory=list)
    target_checks: list[TargetEvaluationOut] = Field(default_factory=list)
    failure_examples: list[FailureExampleOut] = Field(default_factory=list)
    security_probe_summary: dict[str, Any] = Field(default_factory=dict)
    release_blockers: list[str] = Field(default_factory=list)
