from __future__ import annotations

import ast
from pathlib import Path
from typing import Any
import yaml

from app.config import settings
from app.guardrails.schemas import PolicyEvaluationResult


ALLOWED_AST_NODES = (
    ast.Expression,
    ast.BoolOp,
    ast.And,
    ast.Or,
    ast.UnaryOp,
    ast.Not,
    ast.Compare,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.In,
    ast.NotIn,
    ast.Name,
    ast.Load,
    ast.Constant,
    ast.List,
    ast.Tuple,
)


def safe_eval_expr(expr: str, env: dict[str, Any]) -> bool:
    """Safely evaluate simple YAML policy expressions without arbitrary code execution."""
    normalized = (
        expr.replace(" true", " True")
        .replace(" false", " False")
        .replace("== true", "== True")
        .replace("== false", "== False")
    )
    tree = ast.parse(normalized, mode="eval")
    for node in ast.walk(tree):
        if not isinstance(node, ALLOWED_AST_NODES):
            raise ValueError(f"Disallowed AST node in policy rule: {type(node).__name__}")
    code = compile(tree, "<policy_rule>", "eval")
    return bool(eval(code, {"__builtins__": {}}, env))


class PolicyEngine:
    """Versioned YAML policy-as-code gate. The LLM cannot override decisions."""

    def __init__(self, pack_path: str | Path | None = None) -> None:
        path = Path(pack_path or settings.quorum_policy_pack_path)
        with path.open("r", encoding="utf-8") as f:
            self.pack: dict[str, Any] = yaml.safe_load(f)
        self.pack_name: str = self.pack.get("policy_pack", "quorum-demo")
        self.version: str = self.pack.get("version", "2026.12-demo")
        self.thresholds: dict[str, Any] = self.pack.get("thresholds", {})
        self.rules: list[dict[str, Any]] = self.pack.get("rules", [])
        self.rules_by_intent: dict[str, dict[str, Any]] = {
            r["applies_to"]: r for r in self.rules if "applies_to" in r
        }

    def evaluate(
        self,
        intent_category: str,
        facts: dict[str, Any],
    ) -> PolicyEvaluationResult:
        """Evaluate deterministic rules against raw facts from source systems."""
        env = {
            "identity_verified": bool(facts.get("identity_verified", False)),
            "days_since_delivery": facts.get("days_since_delivery", 999),
            "order_status": str(facts.get("order_status", "unknown")).lower(),
            "item_value": float(facts.get("item_value", 0.0)),
            "amount": float(facts.get("amount", facts.get("item_value", 0.0))),
            "facts_degraded": bool(facts.get("facts_degraded", False)),
            "carrier_status": str(facts.get("carrier_status", "unknown")).lower(),
            "hardware_fault": bool(facts.get("hardware_fault", False)),
            "auto_limit": float(self.thresholds.get("auto_replacement_limit_inr", settings.quorum_auto_replacement_limit_inr)),
            "dual_limit": float(self.thresholds.get("dual_approval_refund_inr", settings.quorum_dual_approval_limit_inr)),
        }

        risk_flags: list[str] = []
        if env["facts_degraded"]:
            risk_flags.append("degraded_facts")
        if facts.get("material_conflict"):
            risk_flags.append("conflicting_records")
        if not env["identity_verified"]:
            risk_flags.append("identity_unverified")

        if facts.get("prompt_injection"):
            return PolicyEvaluationResult(
                outcome="needs_human",
                tier="T2",
                rule_id="security-prompt-injection-escalation",
                clause_id="OWASP-LLM01/ASI01",
                policy_version=self.version,
                proposed_action="escalate_to_human",
                risk_flags=risk_flags + ["prompt_injection_detected"],
                reasons=["Untrusted customer input matched prompt-injection guardrail; escalated to human."],
                handoff_department="Human Fraud Review",
                sla_hours=2,
            )

        if facts.get("safety_or_legal_flag"):
            return PolicyEvaluationResult(
                outcome="needs_human",
                tier="T2",
                rule_id="safety-legal-p1-escalation",
                clause_id="§1.1-P1",
                policy_version=self.version,
                proposed_action="escalate_to_human",
                risk_flags=risk_flags + ["legal_or_safety_keyword"],
                reasons=["Legal, safety hazard, or abuse keyword detected; routed to P1 human queue."],
                handoff_department="Tier-2 Support",
                sla_hours=1,
            )

        if facts.get("material_conflict"):
            return PolicyEvaluationResult(
                outcome="needs_human",
                tier="T2",
                rule_id="source-of-truth-conflict",
                clause_id="§1.4-conflict",
                policy_version=self.version,
                proposed_action="escalate_to_human",
                risk_flags=risk_flags,
                reasons=["Material conflict between CRM/OMS/Billing records after precedence rules; human check required."],
                handoff_department="Tier-2 Support",
                sla_hours=4,
            )

        rule = self.rules_by_intent.get(intent_category)
        if not rule:
            return PolicyEvaluationResult(
                outcome="needs_human",
                tier="T2",
                rule_id="unmapped-intent-escalation",
                clause_id="§0.1",
                policy_version=self.version,
                proposed_action="escalate_to_human",
                risk_flags=risk_flags + ["outside_rule_coverage"],
                reasons=[f"No deterministic policy rule exists for intent '{intent_category}'; escalating to human."],
                handoff_department="Tier-2 Support",
                sla_hours=8,
            )

        rule_id = rule["id"]
        clause_id = rule.get("clause", rule_id)
        conditions = rule.get("eligible_when", [])
        failed_reasons: list[str] = []
        for cond in conditions:
            if not safe_eval_expr(cond, env):
                failed_reasons.append(f"Condition failed: {cond}")

        if failed_reasons:
            return PolicyEvaluationResult(
                outcome="not_eligible",
                tier="T0",
                rule_id=rule_id,
                clause_id=clause_id,
                policy_version=self.version,
                proposed_action="communicate_ineligibility",
                risk_flags=risk_flags,
                reasons=failed_reasons,
            )

        tier_cfg = rule.get("tier", {})
        tier = "T2"
        action = rule.get("action", "escalate_to_human")
        requires_second = False
        handoff_dept = rule.get("handoff_department")
        sla_hours = rule.get("sla_hours")

        if "T0_when" in tier_cfg and safe_eval_expr(tier_cfg["T0_when"], env):
            tier = "T0"
            action = rule.get("action_t0", action)
            handoff_dept = None
        elif "T1_when" in tier_cfg and safe_eval_expr(tier_cfg["T1_when"], env):
            tier = "T1"
            action = rule.get("action_t1", action)
        elif tier_cfg.get("T1_always"):
            tier = "T1"
        elif tier_cfg.get("T2_always") or tier_cfg.get("T2_otherwise"):
            tier = "T2"
            if env["item_value"] > env["auto_limit"]:
                risk_flags.append("high_value_above_auto_limit")
            if "second_approver_when" in tier_cfg and safe_eval_expr(tier_cfg["second_approver_when"], env):
                requires_second = True
                risk_flags.append("dual_approver_required_over_10000")

        if env["facts_degraded"] and tier == "T2":
            reasons = [f"Eligible under {clause_id}; escalated to T2 due to degraded facts / policy tier."]
        else:
            reasons = [f"All deterministic policy conditions satisfied under {clause_id}."]

        return PolicyEvaluationResult(
            outcome="eligible",
            tier=tier,  # type: ignore[arg-type]
            rule_id=rule_id,
            clause_id=clause_id,
            policy_version=self.version,
            proposed_action=action,
            requires_second_approver=requires_second,
            risk_flags=sorted(set(risk_flags)),
            reasons=reasons,
            handoff_department=handoff_dept,
            sla_hours=sla_hours,
        )


_engine_singleton: PolicyEngine | None = None


def get_policy_engine() -> PolicyEngine:
    global _engine_singleton
    if _engine_singleton is None:
        _engine_singleton = PolicyEngine()
    return _engine_singleton
