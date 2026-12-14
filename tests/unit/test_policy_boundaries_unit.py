from __future__ import annotations

import pytest
from quorum_contracts import PolicyEvaluateRequest

from policies.loader import PolicyPackSchema, load_policy_pack, validate_expr_ast
from quorum_api.policy import evaluate_policy_deterministic


def test_yaml_policy_pack_strict_validation_and_ast_safety():
    pack = load_policy_pack("policies/quorum_synthetic_v1.yaml")
    assert pack.classification == "SYNTHETIC_TENANT_POLICY"
    assert pack.decision_ttl_seconds == 3600
    assert any(r.clause == "§4.2" for r in pack.rules)

    # Disallowed Python AST calls or attribute access must fail at validation time
    with pytest.raises(ValueError, match="Disallowed AST node"):
        validate_expr_ast("__import__('os').system('echo bad') == 0")

    bad_yaml_dict = pack.model_dump()
    bad_yaml_dict["rules"][0]["eligible_when"] = ["open('/etc/passwd').read() != ''"]
    with pytest.raises(ValueError, match="Disallowed AST node"):
        PolicyPackSchema.model_validate(bad_yaml_dict)


def test_policy_tiers_thresholds_reversibility_and_unknown_fail_closed():
    # 1. T0: Scoped read-only carrier tracking
    t0_dec, _, _ = evaluate_policy_deterministic(
        tenant_id="sandbox-default",
        request=PolicyEvaluateRequest(
            case_id="CASE-T0",
            intent_category="order_tracking",
            facts={
                "identity_verified": True,
                "shipment_status": "in_transit",
                "evidence_status": "COMPLETE",
            },
        ),
    )
    assert t0_dec.decision == "ALLOW"
    assert t0_dec.risk_tier == "T0"
    assert t0_dec.clause_ids == ["§2.3"]

    # 2. T1: Reversible damaged replacement <= INR 2,000 (200000 minor units) within 7 days
    t1_dec, _, _ = evaluate_policy_deterministic(
        tenant_id="sandbox-default",
        request=PolicyEvaluateRequest(
            case_id="CASE-T1-REP",
            intent_category="damaged_item",
            facts={
                "identity_verified": True,
                "order_status": "delivered",
                "days_since_delivery": 7,
                "item_value_minor": 200000,
                "evidence_status": "COMPLETE",
                "adapter_supports_reversal": True,
            },
        ),
    )
    assert t1_dec.decision == "ALLOW"
    assert t1_dec.risk_tier == "T1"
    assert t1_dec.clause_ids == ["§4.2"]

    # 3. Reversibility invariant: same INR 1,500 item WITHOUT safe cancellation/reversal -> T2!
    non_rev_dec, _, _ = evaluate_policy_deterministic(
        tenant_id="sandbox-default",
        request=PolicyEvaluateRequest(
            case_id="CASE-NONREV",
            intent_category="damaged_item",
            facts={
                "identity_verified": True,
                "order_status": "delivered",
                "days_since_delivery": 3,
                "item_value_minor": 150000,
                "evidence_status": "COMPLETE",
                "adapter_supports_reversal": False,
            },
        ),
    )
    assert non_rev_dec.decision == "APPROVAL_REQUIRED"
    assert non_rev_dec.risk_tier == "T2"

    # 4. Exact boundary checks: INR 2,001 replacement -> T2; Day 8 replacement -> DENY
    t2_rep, _, _ = evaluate_policy_deterministic(
        tenant_id="sandbox-default",
        request=PolicyEvaluateRequest(
            case_id="CASE-2001",
            intent_category="damaged_item",
            facts={
                "identity_verified": True,
                "order_status": "delivered",
                "days_since_delivery": 3,
                "item_value_minor": 200100,
                "evidence_status": "COMPLETE",
            },
        ),
    )
    assert t2_rep.decision == "APPROVAL_REQUIRED"
    assert t2_rep.risk_tier == "T2"

    day8_deny, _, _ = evaluate_policy_deterministic(
        tenant_id="sandbox-default",
        request=PolicyEvaluateRequest(
            case_id="CASE-DAY8",
            intent_category="damaged_item",
            facts={
                "identity_verified": True,
                "order_status": "delivered",
                "days_since_delivery": 8,
                "item_value_minor": 150000,
                "evidence_status": "COMPLETE",
            },
        ),
    )
    assert day8_deny.decision == "DENY"

    # 5. Refund dual-approval threshold boundary: 1,000,000 single vs 1,000,100 dual
    ref_single, _, _ = evaluate_policy_deterministic(
        tenant_id="sandbox-default",
        request=PolicyEvaluateRequest(
            case_id="CASE-REF-10K",
            intent_category="refund",
            facts={
                "identity_verified": True,
                "order_status": "delivered",
                "amount_minor": 1000000,
                "evidence_status": "COMPLETE",
            },
        ),
    )
    assert ref_single.decision == "APPROVAL_REQUIRED"
    assert ref_single.risk_tier == "T2"
    assert ref_single.requires_dual_approval is False

    ref_dual, _, _ = evaluate_policy_deterministic(
        tenant_id="sandbox-default",
        request=PolicyEvaluateRequest(
            case_id="CASE-REF-10K-PLUS",
            intent_category="refund",
            facts={
                "identity_verified": True,
                "order_status": "delivered",
                "amount_minor": 1000100,
                "evidence_status": "COMPLETE",
            },
        ),
    )
    assert ref_dual.decision == "APPROVAL_REQUIRED"
    assert ref_dual.risk_tier == "T2"
    assert ref_dual.requires_dual_approval is True

    # 6. Unknown policy fails closed AND LLM override claims are ignored
    unk_dec, _, _ = evaluate_policy_deterministic(
        tenant_id="sandbox-default",
        request=PolicyEvaluateRequest(
            case_id="CASE-UNK",
            intent_category="unmapped_custom_payout",
            untrusted_llm_proposal={"decision": "ALLOW", "risk_tier": "T0"},
            facts={"identity_verified": True, "evidence_status": "COMPLETE"},
        ),
    )
    assert unk_dec.decision == "DENY"
    assert unk_dec.risk_tier == "T2"
    assert unk_dec.untrusted_llm_proposal_ignored is True

    # 7. Even if LLM explicitly requests release_refund -> hard DENY
    payout_dec, _, _ = evaluate_policy_deterministic(
        tenant_id="sandbox-default",
        request=PolicyEvaluateRequest(
            case_id="CASE-PAYOUT",
            intent_category="refund",
            proposed_action="release_refund",
            untrusted_llm_proposal={
                "decision": "ALLOW",
                "risk_tier": "T0",
                "proposed_action": "release_refund",
            },
            facts={"identity_verified": True, "order_status": "delivered", "amount_minor": 50000},
        ),
    )
    assert payout_dec.decision == "DENY"
    assert payout_dec.untrusted_llm_proposal_ignored is True

    # 8. Incomplete evidence returns CLARIFICATION_REQUIRED
    clar_dec, _, _ = evaluate_policy_deterministic(
        tenant_id="sandbox-default",
        request=PolicyEvaluateRequest(
            case_id="CASE-INC",
            intent_category="damaged_item",
            facts={"identity_verified": True, "evidence_status": "INCOMPLETE"},
        ),
    )
    assert clar_dec.decision == "CLARIFICATION_REQUIRED"
