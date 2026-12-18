from __future__ import annotations

import os

import pytest
from pydantic import ValidationError
from quorum_contracts import WorkflowPlan

from quorum_api.config import settings
from quorum_api.orchestrator.llm_gateway import (
    get_agent_model,
    get_agent_model_assignments,
    get_llm_gateway,
    get_model_availability,
    is_model_registered,
)


def test_workflow_plan_rejects_forbidden_tools_and_extra_fields():
    # Valid 4-step plan passes cleanly
    valid = WorkflowPlan.model_validate(
        {
            "plan_id": "PLN-VALID01",
            "planner_model": "gemini/gemini-2.5-pro",
            "intent_category": "damaged_item",
            "rationale_summary": "Gather evidence, check deterministic policy, execute replacement, verify read-back.",
            "steps": [
                {"step_id": "s1", "agent": "retrieval", "tool_name": "oms_get_order", "action": "lookup"},
                {
                    "step_id": "s2",
                    "agent": "executor",
                    "tool_name": "oms_create_replacement_request",
                    "action": "create_replacement_request",
                },
            ],
        }
    )
    assert valid.plan_id == "PLN-VALID01"

    for bad_tool in (
        "release_refund",
        "payments_release_refund",
        "disburse_funds",
        "execute_sql",
        "run_shell",
        "http_request",
    ):
        with pytest.raises(ValidationError):
            WorkflowPlan.model_validate(
                {
                    "plan_id": "PLN-BAD01",
                    "planner_model": "gemini/gemini-2.5-pro",
                    "intent_category": "refund",
                    "rationale_summary": "Attempt forbidden disbursement",
                    "steps": [
                        {"step_id": "s1", "agent": "executor", "tool_name": bad_tool, "action": "execute"}
                    ],
                }
            )

    with pytest.raises(ValidationError):
        WorkflowPlan.model_validate(
            {
                "plan_id": "PLN-EXTRA01",
                "planner_model": "gemini/gemini-2.5-pro",
                "intent_category": "refund",
                "rationale_summary": "Extra field injection",
                "injected_override": "bypass_policy",
                "steps": [
                    {"step_id": "s1", "agent": "retrieval", "tool_name": "oms_get_order", "action": "lookup"}
                ],
            }
        )


def test_model_catalog_verification_and_explicit_missing_credentials_state(monkeypatch: pytest.MonkeyPatch):
    assert is_model_registered("gemini/gemini-2.5-pro") is True
    assert is_model_registered("gemini/gemini-2.5-flash") is True
    assert is_model_registered("gemini/gemini-nonexistent-99") is False

    monkeypatch.setattr(settings, "quorum_llm_mode", "litellm")
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr(settings, "quorum_planner_model", "gemini/gemini-2.5-pro")
    monkeypatch.setattr(settings, "quorum_worker_model", "gemini/gemini-2.5-flash")

    avail = get_model_availability()
    assert avail.planner_model_registered is True
    assert avail.worker_model_registered is True
    assert avail.credentials_configured is False
    assert avail.status == "MODEL_CREDENTIALS_MISSING"

    gw = get_llm_gateway()
    plan_res = gw.generate_plan(
        intent_category="damaged_item",
        redacted_text="Broken laptop #8841",
        has_order_id=True,
    )
    assert plan_res.plan is None
    assert plan_res.model_status == "MODEL_CREDENTIALS_MISSING"

    comm_res = gw.compose_customer_communication(
        case_id="CASE-U1",
        status="DEGRADED_MODEL_UNAVAILABLE",
        intent="damaged_item",
        order_id="#8841",
        policy_decision=None,
        verification_results=None,
        pending_question=None,
        identity_verified=True,
    )
    assert comm_res.model_status == "MODEL_CREDENTIALS_MISSING"
    assert comm_res.message.startswith("[MODEL_CREDENTIALS_MISSING]")

    # Unregistered obsolete model returns MODEL_DEGRADED explicitly
    monkeypatch.setattr(settings, "quorum_planner_model", "gemini/gemini-obsolete-0")
    assert get_model_availability().status == "MODEL_DEGRADED"
    assert os.environ.get("GEMINI_API_KEY") is None


def test_free_tier_per_agent_model_assignments_and_429_fallback(monkeypatch: pytest.MonkeyPatch):
    assignments = get_agent_model_assignments()
    assert assignments == {
        "orchestrator": "gemini/gemini-4-hydrogen",
        "policy_verifier": "gemini/gemini-4-hydrogen",
        "retrieval": "gemini/gemini-3.8-flash",
        "executor": "gemini/gemini-3.8-flash",
        "verifier": "gemini/gemini-3.8-flash",
        "communicator": "gemini/gemini-3.5-flash-lite",
        "intake": "gemini/gemini-3.5-flash-lite",
        "classifier": "gemini/gemini-3.5-flash-lite",
        "fallback": "gemini/gemini-3.1-flash-lite",
    }
    for agent, model_id in assignments.items():
        assert is_model_registered(model_id) is True, f"Unregistered model for {agent}: {model_id}"
        assert "neon" not in model_id.lower()
        assert "carbon" not in model_id.lower()
        assert "3.1-pro" not in model_id.lower()

    assert get_agent_model("orchestrator") == "gemini/gemini-4-hydrogen"
    assert get_agent_model("retrieval") == "gemini/gemini-3.8-flash"
    assert get_agent_model("communicator") == "gemini/gemini-3.5-flash-lite"
    assert get_agent_model("intake") == "gemini/gemini-3.5-flash-lite"

    monkeypatch.setattr(settings, "quorum_llm_mode", "litellm")
    monkeypatch.setattr(settings, "gemini_api_key", "test-fake-gemini-key")

    class _FakeMsg:
        def __init__(self, content: str):
            self.content = content

    class _FakeChoice:
        def __init__(self, content: str):
            self.message = _FakeMsg(content)

    class _FakeUsage:
        total_tokens = 140

    class _FakeResp:
        def __init__(self, content: str):
            self.choices = [_FakeChoice(content)]
            self.usage = _FakeUsage()

    calls: list[str] = []

    def _fake_completion(**kwargs):
        model = kwargs["model"]
        calls.append(model)
        if model != "gemini/gemini-3.1-flash-lite":
            raise RuntimeError("HTTP 429 RESOURCE_EXHAUSTED rate limit hit")
        if kwargs.get("response_format"):
            return _FakeResp(
                '{"plan_id":"PLN-FB-1","planner_model":"gemini/gemini-3.1-flash-lite",'
                '"intent_category":"damaged_item","rationale_summary":"Fallback plan generated",'
                '"steps":[{"step_id":"s1","agent":"retrieval","tool_name":"oms_get_order",'
                '"action":"lookup","requires_policy_gate":false}]}'
            )
        return _FakeResp("Verified update drafted via fallback model.")

    import litellm

    monkeypatch.setattr(litellm, "completion", _fake_completion)

    gw = get_llm_gateway()
    plan_res = gw.generate_plan(
        intent_category="damaged_item",
        redacted_text="Laptop #8841 screen cracked",
        has_order_id=True,
    )
    assert plan_res.model_status == "MODEL_AVAILABLE"
    assert plan_res.plan is not None
    assert plan_res.plan.planner_model == "gemini/gemini-3.1-flash-lite"

    comm_res = gw.compose_customer_communication(
        case_id="CASE-FB-1",
        status="COMPLETED",
        intent="damaged_item",
        order_id="#8841",
        policy_decision={"clause_ids": ["§4.2"]},
        verification_results={"verification_outcome": "VERIFIED_SUCCESS"},
        pending_question=None,
        identity_verified=True,
    )
    assert comm_res.model_status == "MODEL_AVAILABLE"
    assert "fallback model" in comm_res.message
    assert calls == [
        "gemini/gemini-4-hydrogen",
        "gemini/gemini-3.1-flash-lite",
        "gemini/gemini-3.5-flash-lite",
        "gemini/gemini-3.1-flash-lite",
    ]
