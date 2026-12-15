from __future__ import annotations

import time

import pytest
from fastapi import HTTPException
from quorum_contracts import PolicyEvaluateRequest

from quorum_api.config import settings
from quorum_api.policy.evaluator import evaluate_policy_deterministic
from quorum_api.resilience import (
    ChaosSwitchboard,
    CircuitBreaker,
    CircuitOpenError,
    ConcurrencyLimiter,
    ConcurrencyLimitError,
    DeadlineExceededError,
    TransientAdapterError,
    reset_resilience_state,
    retry_with_exponential_backoff,
)


def test_retry_clamped_to_max_three_and_zero_retries_for_non_idempotent() -> None:
    reset_resilience_state()
    old_base = settings.quorum_retry_base_delay_ms
    old_max = settings.quorum_retry_max_delay_ms
    old_thresh = settings.quorum_cb_failure_threshold
    settings.quorum_retry_base_delay_ms = 1
    settings.quorum_retry_max_delay_ms = 5
    settings.quorum_cb_failure_threshold = 10
    try:
        calls = 0

        def always_transient() -> str:
            nonlocal calls
            calls += 1
            raise TransientAdapterError("upstream 503")

        with pytest.raises(TransientAdapterError):
            retry_with_exponential_backoff(
                always_transient,
                service="oms-unit-retry",
                max_retries=10,
                deadline_seconds=5.0,
                idempotent=True,
                sleep_fn=lambda _d: None,
            )
        # 1 initial call + at most 3 bounded retries = 4 invocations
        assert calls == 4

        non_idem_calls = 0

        def non_idem_fail() -> str:
            nonlocal non_idem_calls
            non_idem_calls += 1
            raise TransientAdapterError("remote write timeout")

        with pytest.raises(TransientAdapterError):
            retry_with_exponential_backoff(
                non_idem_fail,
                service="payments-unit-non-idem",
                max_retries=3,
                deadline_seconds=5.0,
                idempotent=False,
                sleep_fn=lambda _d: None,
            )
        # Non-idempotent writes must NEVER be blindly retried
        assert non_idem_calls == 1
    finally:
        reset_resilience_state()
        settings.quorum_retry_base_delay_ms = old_base
        settings.quorum_retry_max_delay_ms = old_max
        settings.quorum_cb_failure_threshold = old_thresh


def test_retry_enforces_deadline() -> None:
    reset_resilience_state()
    with pytest.raises(DeadlineExceededError):
        retry_with_exponential_backoff(
            lambda: "never-called",
            service="carrier-unit-deadline",
            max_retries=3,
            deadline_seconds=-0.01,
            idempotent=True,
        )
    reset_resilience_state()


def test_circuit_breaker_closed_open_half_open_closed() -> None:
    cb = CircuitBreaker(
        "oms-unit",
        failure_threshold=2,
        recovery_timeout_seconds=0.02,
    )
    assert cb.state == "CLOSED"

    cb.record_failure("503 first")
    assert cb.state == "CLOSED"
    cb.record_failure("503 second")
    assert cb.state == "OPEN"

    with pytest.raises(CircuitOpenError):
        cb.before_call()

    time.sleep(0.03)
    cb.before_call()
    assert cb.state == "HALF_OPEN"
    cb.record_success()
    assert cb.state == "CLOSED"


def test_concurrency_limiter_rejects_saturation() -> None:
    limiter = ConcurrencyLimiter("carrier-unit", max_inflight=1)
    with limiter:
        with pytest.raises(ConcurrencyLimitError):
            with limiter:
                pass


def test_chaos_switchboard_locked_in_production_and_disabled_by_default() -> None:
    old_env = settings.quorum_env
    old_chaos = settings.quorum_chaos_switchboard_enabled
    old_oidc = settings.quorum_oidc_mode
    old_jwks = settings.quorum_oidc_jwks_url
    old_otp = settings.quorum_otp_hmac_secret
    old_app = settings.quorum_approval_hmac_secret
    old_anc = settings.quorum_audit_anchor_hmac_secret
    try:
        sb = ChaosSwitchboard()
        settings.quorum_env = "development"
        settings.quorum_chaos_switchboard_enabled = False
        assert sb.is_chaos_allowed() is False
        with pytest.raises(HTTPException) as exc:
            sb.enable_fault(tenant_id="sandbox-default", fault_name="oms_http_503")
        assert exc.value.status_code == 403

        # Even if toggle is set True, production environment hard-forbids chaos switchboard
        settings.quorum_env = "production"
        settings.quorum_oidc_mode = "oidc"
        settings.quorum_oidc_jwks_url = "https://auth.example.invalid/jwks.json"
        settings.quorum_otp_hmac_secret = "prod-override-otp-secret"
        settings.quorum_approval_hmac_secret = "prod-override-approval-secret"
        settings.quorum_audit_anchor_hmac_secret = "prod-override-anchor-secret"
        settings.quorum_chaos_switchboard_enabled = True
        assert sb.is_chaos_allowed() is False
        assert sb.is_active("oms_http_503", tenant_id="sandbox-default") is False
        with pytest.raises(HTTPException) as prod_exc:
            sb.assert_control_allowed()
        assert prod_exc.value.status_code == 403

        with pytest.raises(RuntimeError, match="Chaos fault injection must remain disabled"):
            settings.validate_production_posture()
    finally:
        settings.quorum_env = old_env
        settings.quorum_chaos_switchboard_enabled = old_chaos
        settings.quorum_oidc_mode = old_oidc
        settings.quorum_oidc_jwks_url = old_jwks
        settings.quorum_otp_hmac_secret = old_otp
        settings.quorum_approval_hmac_secret = old_app
        settings.quorum_audit_anchor_hmac_secret = old_anc


def test_degraded_facts_deny_mutating_authorization() -> None:
    res, _params_hash, _pack = evaluate_policy_deterministic(
        request=PolicyEvaluateRequest(
            case_id="CASE-DEGRADED-UNIT",
            intent_category="damaged_item",
            proposed_action="create_replacement_request",
            facts={
                "identity_verified": True,
                "facts_degraded": True,
                "degraded_sources": ["oms"],
                "unknown_fields": ["order_status", "sku", "inventory_available"],
                "damage_evidence_provided": True,
                "days_since_delivery": 2,
                "item_value_minor": 150000,
                "currency": "INR",
            },
        ),
        tenant_id="sandbox-default",
    )
    assert res.decision == "DENY"
    assert res.rule_id == "degraded-missing-authoritative-eligibility"
    assert any("reconstructed degraded facts" in r for r in res.reasons)
