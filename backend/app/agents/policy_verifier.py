from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.policy.engine import get_policy_engine
from app.services.audit import append_audit_entry


def run_policy_verifier_agent(
    db: Session,
    *,
    case_id: str,
    intent_category: str,
    verified_facts: dict[str, Any],
    prompt_injection_detected: bool,
    safety_or_legal_flag: bool,
    hardware_fault: bool,
) -> dict[str, Any]:
    """Agent 4: Run deterministic YAML policy-as-code engine and record audit decision."""
    engine = get_policy_engine()
    eval_facts = dict(verified_facts)
    eval_facts["prompt_injection"] = prompt_injection_detected
    eval_facts["safety_or_legal_flag"] = safety_or_legal_flag
    eval_facts["hardware_fault"] = hardware_fault

    decision = engine.evaluate(intent_category, eval_facts)
    decision_dict = decision.model_dump()

    append_audit_entry(
        db,
        case_id=case_id,
        entry_type="POLICY_DECISION",
        payload=decision_dict,
    )

    return {
        "policy_decision": decision_dict,
        "handoff": {
            "agent": "policy_verifier",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "output": {
                "outcome": decision.outcome,
                "tier": decision.tier,
                "clause_id": decision.clause_id,
                "policy_version": decision.policy_version,
                "proposed_action": decision.proposed_action,
                "requires_second_approver": decision.requires_second_approver,
            },
        },
    }
