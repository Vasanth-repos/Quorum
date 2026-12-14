from __future__ import annotations

import os

import pytest
from pydantic import ValidationError
from quorum_contracts import WorkflowPlan

from quorum_api.config import settings
from quorum_api.orchestrator.llm_gateway import (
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
