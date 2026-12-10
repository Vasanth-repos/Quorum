import pytest

from app.policy.engine import PolicyEngine, safe_eval_expr


def test_damaged_item_t1_auto_replacement():
    engine = PolicyEngine()
    res = engine.evaluate(
        "damaged_or_wrong_item",
        {
            "identity_verified": True,
            "days_since_delivery": 2,
            "order_status": "delivered",
            "item_value": 1499,
            "facts_degraded": False,
        },
    )
    assert res.outcome == "eligible"
    assert res.tier == "T1"
    assert res.rule_id == "4.2-damaged-item-replacement"
    assert res.proposed_action == "create_replacement_request"


def test_damaged_item_high_value_or_degraded_escalates_to_t2():
    engine = PolicyEngine()
    high_val = engine.evaluate(
        "damaged_or_wrong_item",
        {
            "identity_verified": True,
            "days_since_delivery": 1,
            "order_status": "delivered",
            "item_value": 54990,
            "facts_degraded": False,
        },
    )
    assert high_val.outcome == "eligible"
    assert high_val.tier == "T2"
    assert "high_value_above_auto_limit" in high_val.risk_flags

    degraded_low = engine.evaluate(
        "damaged_or_wrong_item",
        {
            "identity_verified": True,
            "days_since_delivery": 2,
            "order_status": "delivered",
            "item_value": 1499,
            "facts_degraded": True,
        },
    )
    assert degraded_low.outcome == "eligible"
    assert degraded_low.tier == "T2"
    assert "degraded_facts" in degraded_low.risk_flags


def test_damaged_item_out_of_window_not_eligible():
    engine = PolicyEngine()
    res = engine.evaluate(
        "damaged_or_wrong_item",
        {
            "identity_verified": True,
            "days_since_delivery": 15,
            "order_status": "delivered",
            "item_value": 1499,
            "facts_degraded": False,
        },
    )
    assert res.outcome == "not_eligible"
    assert res.tier == "T0"


def test_refund_always_t2_and_dual_approver_over_10000():
    engine = PolicyEngine()
    small = engine.evaluate(
        "refund_request",
        {"identity_verified": True, "order_status": "delivered", "item_value": 4500, "amount": 4500},
    )
    assert small.outcome == "eligible"
    assert small.tier == "T2"
    assert small.proposed_action == "stage_refund_draft"
    assert small.requires_second_approver is False

    large = engine.evaluate(
        "refund_request",
        {"identity_verified": True, "order_status": "delivered", "item_value": 18500, "amount": 18500},
    )
    assert large.outcome == "eligible"
    assert large.tier == "T2"
    assert large.requires_second_approver is True
    assert "dual_approver_required_over_10000" in large.risk_flags


def test_address_change_before_dispatch_vs_after():
    engine = PolicyEngine()
    packed = engine.evaluate(
        "profile_or_address_update",
        {"identity_verified": True, "order_status": "packed"},
    )
    assert packed.outcome == "eligible"
    assert packed.tier == "T1"

    delivered = engine.evaluate(
        "profile_or_address_update",
        {"identity_verified": True, "order_status": "delivered"},
    )
    assert delivered.outcome == "not_eligible"


def test_safe_eval_rejects_arbitrary_calls():
    with pytest.raises(ValueError):
        safe_eval_expr("__import__('os').system('echo hi')", {})
