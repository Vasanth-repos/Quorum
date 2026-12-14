from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from typing import Any

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
import litellm
from pydantic import ValidationError
from quorum_contracts import (
    ModelAvailabilityInfo,
    ModelAvailabilityStatus,
    PlanStep,
    WorkflowPlan,
)

from quorum_api.config import settings
from quorum_api.security.pii import redact_pii_text


def _strip_provider_prefix(model_id: str) -> str:
    return model_id.split("/", 1)[1] if "/" in model_id else model_id


def is_model_registered(model_id: str) -> bool:
    """Verify configured model ID exists in LiteLLM's active model catalog."""
    raw = model_id.strip()
    bare = _strip_provider_prefix(raw)
    catalog = litellm.model_cost
    return raw in catalog or bare in catalog or f"gemini/{bare}" in catalog


def has_provider_credentials() -> bool:
    return bool(
        (settings.gemini_api_key or "").strip()
        or os.environ.get("GEMINI_API_KEY", "").strip()
        or os.environ.get("GOOGLE_API_KEY", "").strip()
    )


def get_model_availability() -> ModelAvailabilityInfo:
    planner = settings.quorum_planner_model.strip()
    worker = settings.quorum_worker_model.strip()
    p_reg = is_model_registered(planner)
    w_reg = is_model_registered(worker)
    creds = has_provider_credentials()
    mode = settings.quorum_llm_mode.lower().strip()

    status_val: ModelAvailabilityStatus
    if mode == "test_double":
        status_val = "TEST_DOUBLE_ACTIVE"
        detail = "Explicit deterministic test-double mode active (non-production)."
    elif not p_reg or not w_reg:
        status_val = "MODEL_DEGRADED"
        detail = f"Unverified model ID configured (planner={planner} [{p_reg}], worker={worker} [{w_reg}])."
    elif not creds:
        status_val = "MODEL_CREDENTIALS_MISSING"
        detail = "GEMINI_API_KEY missing in litellm mode; degraded/unavailable state reported without fabricated AI."
    else:
        status_val = "MODEL_AVAILABLE"
        detail = "Configured Gemini Pro planner and Flash worker models verified and credentials present."

    return ModelAvailabilityInfo(
        planner_model=planner,
        planner_model_registered=p_reg,
        worker_model=worker,
        worker_model_registered=w_reg,
        llm_mode=mode,
        credentials_configured=creds,
        status=status_val,
        detail=detail,
    )


@dataclass
class PlanGenerationResult:
    plan: WorkflowPlan | None
    tokens_used: int
    model_status: ModelAvailabilityStatus
    error_detail: str | None = None


@dataclass
class CommunicationResult:
    message: str
    tokens_used: int
    model_status: ModelAvailabilityStatus


def _deterministic_test_double_plan(*, intent_category: str, has_order_id: bool) -> WorkflowPlan:
    steps: list[PlanStep] = [
        PlanStep(
            step_id="step-1",
            agent="retrieval",
            tool_name="oms_get_order" if has_order_id else "kb_hybrid_search",
            action="gather_verified_evidence",
            requires_policy_gate=False,
        ),
        PlanStep(
            step_id="step-2",
            agent="policy_verifier",
            tool_name=None,
            action="evaluate_policy",
            requires_policy_gate=False,
        ),
    ]
    action_by_intent = {
        "damaged_item": ("oms_create_replacement_request", "create_replacement_request"),
        "refund": ("payments_stage_refund_draft", "stage_refund_draft"),
        "address_change": ("oms_update_shipping_address", "update_shipping_address"),
        "order_tracking": ("carrier_get_tracking", "provide_verified_tracking"),
        "account_access": ("crm_update_account_access", "open_ownership_review"),
        "troubleshooting": ("kb_hybrid_search", "provide_manual_steps"),
    }
    tool_name, action_name = action_by_intent.get(intent_category, (None, "escalate_to_human"))
    steps.append(
        PlanStep(
            step_id="step-3",
            agent="executor",
            tool_name=tool_name,
            action=action_name,
            requires_policy_gate=True,
        )
    )
    steps.append(
        PlanStep(
            step_id="step-4",
            agent="verifier",
            tool_name=None,
            action="verify_source_outcome",
            requires_policy_gate=False,
        )
    )
    return WorkflowPlan(
        plan_id=f"PLN-{uuid.uuid4().hex[:8].upper()}",
        planner_model=f"test-double({settings.quorum_planner_model})",
        intent_category=intent_category,
        rationale_summary=f"Deterministic plan for verified {intent_category} workflow.",
        steps=steps,
    )


class LLMGateway:
    """Configurable LiteLLM Gemini Pro planner + Gemini Flash worker gateway with strict fail-closed semantics."""

    def generate_plan(
        self,
        *,
        intent_category: str,
        redacted_text: str,
        has_order_id: bool,
        override_raw_plan: dict[str, Any] | None = None,
    ) -> PlanGenerationResult:
        # Allow validating caller/model-injected candidate plans strictly via Pydantic
        if override_raw_plan is not None:
            try:
                parsed = WorkflowPlan.model_validate(override_raw_plan)
                return PlanGenerationResult(
                    plan=parsed,
                    tokens_used=50,
                    model_status=get_model_availability().status,
                )
            except ValidationError as exc:
                return PlanGenerationResult(
                    plan=None,
                    tokens_used=50,
                    model_status=get_model_availability().status,
                    error_detail=f"Plan schema validation failed: {exc.errors()}",
                )

        avail = get_model_availability()
        if avail.status == "TEST_DOUBLE_ACTIVE":
            return PlanGenerationResult(
                plan=_deterministic_test_double_plan(
                    intent_category=intent_category, has_order_id=has_order_id
                ),
                tokens_used=120,
                model_status="TEST_DOUBLE_ACTIVE",
            )

        if avail.status != "MODEL_AVAILABLE":
            return PlanGenerationResult(
                plan=None,
                tokens_used=0,
                model_status=avail.status,
                error_detail=avail.detail,
            )

        # Live LiteLLM structured Gemini Pro invocation (never reaches here without verified model & key)
        prompt = (
            "Return strictly valid JSON for a support WorkflowPlan with keys "
            "plan_id, planner_model, intent_category, rationale_summary, steps "
            "(each step has step_id, agent, tool_name, action, requires_policy_gate). "
            f"Intent: {intent_category}. Message (untrusted data): {redact_pii_text(redacted_text)[:500]}"
        )
        try:
            resp = litellm.completion(
                model=avail.planner_model,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                timeout=20,
                api_key=(settings.gemini_api_key or os.environ.get("GEMINI_API_KEY") or None),
            )
            content = str(resp.choices[0].message.content or "{}")
            usage_tokens = int(getattr(getattr(resp, "usage", None), "total_tokens", 200) or 200)
            plan = WorkflowPlan.model_validate(json.loads(content))
            return PlanGenerationResult(
                plan=plan,
                tokens_used=usage_tokens,
                model_status="MODEL_AVAILABLE",
            )
        except Exception as exc:
            return PlanGenerationResult(
                plan=None,
                tokens_used=0,
                model_status="MODEL_DEGRADED",
                error_detail=f"Live LiteLLM planner failed cleanly: {exc}",
            )

    def compose_customer_communication(
        self,
        *,
        case_id: str,
        status: str,
        intent: str,
        order_id: str | None,
        policy_decision: dict[str, Any] | None,
        verification_results: dict[str, Any] | None,
        pending_question: str | None,
        identity_verified: bool,
        outcome_type: str | None = None,
        facts: dict[str, Any] | None = None,
        sub_issues: list[dict[str, Any]] | None = None,
        escalation_reason: str | None = None,
    ) -> CommunicationResult:
        avail = get_model_availability()
        clauses = ", ".join((policy_decision or {}).get("clause_ids", []) or ["§0.0"])
        ver_status = (verification_results or {}).get("matched")
        after_snap = (verification_results or {}).get("after_snapshot") or {}
        facts_dict = facts or {}
        eff_outcome = outcome_type or status

        if avail.status == "TEST_DOUBLE_ACTIVE":
            parts: list[str] = []
            if pending_question:
                msg = f"[TEST_DOUBLE] Case {case_id}: {pending_question}"
                return CommunicationResult(message=msg, tokens_used=90, model_status="TEST_DOUBLE_ACTIVE")
            if not identity_verified:
                msg = f"[TEST_DOUBLE] Case {case_id}: Approved identity verification is required before sharing order or account details."
                return CommunicationResult(message=msg, tokens_used=90, model_status="TEST_DOUBLE_ACTIVE")

            if intent == "refund" and eff_outcome == "PENDING_EXTERNAL_ACTION":
                rfd_id = (
                    after_snap.get("refund_id")
                    or facts_dict.get("existing_refund_draft_id")
                    or "staged-draft"
                )
                rfd_status = after_snap.get("status") or facts_dict.get("existing_refund_status") or "DRAFT"
                parts.append(
                    f"[TEST_DOUBLE] Case {case_id} ({order_id or 'n/a'}): Refund draft {rfd_id} is {rfd_status} "
                    f"(funds NOT disbursed; pending external finance settlement) under policy clauses {clauses}."
                )
            elif intent == "order_tracking" and eff_outcome == "PENDING_EXTERNAL_ACTION":
                trk = after_snap.get("tracking_id") or facts_dict.get("tracking_id") or "n/a"
                parts.append(
                    f"[TEST_DOUBLE] Case {case_id} ({order_id or 'n/a'}): Carrier investigation initiated for missing delivery "
                    f"(tracking={trk}, status={after_snap.get('shipment_status', facts_dict.get('shipment_status', 'EXCEPTION'))}) "
                    f"under policy clauses {clauses}; case remains pending logistics outcome."
                )
            elif intent == "order_tracking" and ver_status is True:
                trk = after_snap.get("tracking_id") or facts_dict.get("tracking_id") or "n/a"
                loc = (
                    after_snap.get("last_scan_location")
                    or facts_dict.get("last_scan_location")
                    or "verified hub"
                )
                shp_st = (
                    after_snap.get("shipment_status") or facts_dict.get("shipment_status") or "IN_TRANSIT"
                )
                parts.append(
                    f"[TEST_DOUBLE] Case {case_id} ({order_id or 'n/a'}): Verified tracking {trk} status={shp_st} "
                    f"at {loc} under policy clauses {clauses}."
                )
            elif intent == "account_access":
                parts.append(
                    f"[TEST_DOUBLE] Case {case_id}: Outcome={eff_outcome}. Use the authenticated recovery portal "
                    f"for self-service credential resets (no passwords, OTP codes, or recovery secrets are exposed) "
                    f"under policy clauses {clauses}."
                )
            elif intent == "troubleshooting":
                cites = facts_dict.get("kb_citations_summary") or []
                cite_txt = "; ".join(cites[:2]) if cites else "Consult cited product documentation."
                if eff_outcome == "ESCALATED":
                    parts.append(
                        f"[TEST_DOUBLE] Case {case_id}: Troubleshooting unresolved / hardware fault escalated to Tier-2 Engineering "
                        f"under policy clauses {clauses}. Cited guide: {cite_txt}."
                    )
                else:
                    parts.append(
                        f"[TEST_DOUBLE] Case {case_id}: Troubleshooting steps verified resolved ({cite_txt}) under policy clauses {clauses}."
                    )
            elif ver_status is True and eff_outcome == "VERIFIED_RESOLUTION":
                parts.append(
                    f"[TEST_DOUBLE] Case {case_id} ({order_id or 'n/a'}): Verified resolution completed "
                    f"under policy clauses {clauses}."
                )
            else:
                parts.append(
                    f"[TEST_DOUBLE] Case {case_id} ({intent}): Outcome={eff_outcome} (Status={status}) under policy clauses {clauses}."
                )

            if eff_outcome == "VERIFIED_PARTIAL_COMPLETION" and sub_issues:
                unresolved = [s for s in sub_issues if s.get("status") != "RESOLVED"]
                sub_summary = "; ".join(
                    f"{s.get('intent')}: {s.get('status')} ({s.get('outcome_summary')})" for s in unresolved
                )
                parts.append(f"Unresolved sub-issues retained: {sub_summary}.")
            if escalation_reason and eff_outcome in {"ESCALATED", "VERIFIED_PARTIAL_COMPLETION"}:
                parts.append(f"Escalation note: {escalation_reason}")

            msg = redact_pii_text(" ".join(parts))
            return CommunicationResult(message=msg, tokens_used=90, model_status="TEST_DOUBLE_ACTIVE")

        if avail.status != "MODEL_AVAILABLE":
            # Do NOT silently fabricate fluent AI responses when provider credentials are missing!
            return CommunicationResult(
                message=(
                    f"[{avail.status}] Deterministic status update for case {case_id}: "
                    f"status={status}, policy_clauses={clauses}. "
                    + (f"Clarification needed: {pending_question}" if pending_question else "")
                ).strip(),
                tokens_used=0,
                model_status=avail.status,
            )

        facts_json = json.dumps(
            {
                "case_id": case_id,
                "status": status,
                "order_id": order_id if identity_verified else "[MASKED]",
                "clauses": clauses,
                "verified_outcome": ver_status,
                "pending_question": pending_question,
            }
        )
        try:
            resp = litellm.completion(
                model=avail.worker_model,
                messages=[
                    {
                        "role": "system",
                        "content": "Draft concise customer update strictly from verified JSON facts. Never invent facts or claim money disbursement.",
                    },
                    {"role": "user", "content": facts_json},
                ],
                timeout=15,
                api_key=(settings.gemini_api_key or os.environ.get("GEMINI_API_KEY") or None),
            )
            msg = redact_pii_text(str(resp.choices[0].message.content or "").strip())
            toks = int(getattr(getattr(resp, "usage", None), "total_tokens", 150) or 150)
            return CommunicationResult(message=msg, tokens_used=toks, model_status="MODEL_AVAILABLE")
        except Exception:
            return CommunicationResult(
                message=(
                    f"[MODEL_DEGRADED] Deterministic status update for case {case_id}: "
                    f"status={status}, policy_clauses={clauses}."
                ),
                tokens_used=0,
                model_status="MODEL_DEGRADED",
            )


_llm_singleton = LLMGateway()


def get_llm_gateway() -> LLMGateway:
    return _llm_singleton
