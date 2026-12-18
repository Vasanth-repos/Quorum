from __future__ import annotations

import json
import os
import time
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
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.logging import correlation_id_var
from quorum_api.observability import (
    estimate_tokens_cost_usd,
    get_tenant_budget_status,
    record_agent_trace,
    record_model_metric,
    record_tenant_model_usage,
)
from quorum_api.resilience import (
    CircuitOpenError,
    TransientAdapterError,
    get_chaos_switchboard,
    retry_with_exponential_backoff,
)
from quorum_api.security.pii import redact_pii_text


DEFAULT_PLANNER_MODEL = "gemini/gemini-4-hydrogen"
DEFAULT_WORKER_MODEL = "gemini/gemini-3.5-flash-lite"


def _strip_provider_prefix(model_id: str) -> str:
    return model_id.split("/", 1)[1] if "/" in model_id else model_id


def is_model_registered(model_id: str) -> bool:
    """Verify configured model ID exists in LiteLLM's active model catalog."""
    raw = model_id.strip()
    bare = _strip_provider_prefix(raw)
    catalog = litellm.model_cost
    return raw in catalog or bare in catalog or f"gemini/{bare}" in catalog


def get_agent_model_assignments() -> dict[str, str]:
    """Return the configured per-agent LiteLLM model mapping plus the 429 fallback model."""
    planner_override = settings.quorum_planner_model.strip()
    worker_override = settings.quorum_worker_model.strip()
    return {
        "orchestrator": (
            planner_override
            if planner_override != DEFAULT_PLANNER_MODEL
            else settings.quorum_orchestrator_model.strip()
        ),
        "policy_verifier": settings.quorum_policy_verifier_model.strip(),
        "retrieval": settings.quorum_retrieval_model.strip(),
        "executor": settings.quorum_executor_model.strip(),
        "verifier": settings.quorum_verifier_model.strip(),
        "communicator": (
            worker_override
            if worker_override != DEFAULT_WORKER_MODEL
            else settings.quorum_communicator_model.strip()
        ),
        "intake": settings.quorum_intake_model.strip(),
        "classifier": settings.quorum_classifier_model.strip(),
        "fallback": settings.quorum_fallback_model.strip(),
    }


def get_agent_model(agent_name: str) -> str:
    """Resolve the assigned LiteLLM model ID for a specific Quorum agent role."""
    assignments = get_agent_model_assignments()
    key = agent_name.strip().lower()
    if key in {"classifier_planner", "planner"}:
        return assignments["orchestrator"]
    return assignments.get(key, settings.quorum_worker_model.strip())


def _is_fallback_eligible_error(exc: Exception) -> bool:
    for cls_name in ("RateLimitError", "ServiceUnavailableError", "Timeout", "InternalServerError"):
        cls = getattr(litellm, cls_name, None)
        if cls is not None and isinstance(exc, cls):
            return True
    if getattr(exc, "status_code", None) in {429, 500, 502, 503, 504}:
        return True
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in (
            "429",
            "503",
            "rate limit",
            "ratelimit",
            "resource_exhausted",
            "too many requests",
            "high demand",
            "unavailable",
            "timed out",
            "timeout",
        )
    )


def has_provider_credentials() -> bool:
    return bool(
        (settings.gemini_api_key or "").strip()
        or os.environ.get("GEMINI_API_KEY", "").strip()
        or os.environ.get("GOOGLE_API_KEY", "").strip()
    )


def get_model_availability() -> ModelAvailabilityInfo:
    planner = get_agent_model("orchestrator")
    worker = get_agent_model("communicator")
    fallback = settings.quorum_fallback_model.strip()
    p_reg = is_model_registered(planner)
    w_reg = is_model_registered(worker)
    f_reg = is_model_registered(fallback) if fallback else True
    creds = has_provider_credentials()
    mode = settings.quorum_llm_mode.lower().strip()

    status_val: ModelAvailabilityStatus
    if mode == "test_double":
        status_val = "TEST_DOUBLE_ACTIVE"
        detail = "Explicit deterministic test-double mode active (non-production)."
    elif not p_reg or not w_reg or not f_reg:
        status_val = "MODEL_DEGRADED"
        detail = (
            f"Unverified model ID configured (planner={planner} [{p_reg}], "
            f"worker={worker} [{w_reg}], fallback={fallback} [{f_reg}])."
        )
    elif not creds:
        status_val = "MODEL_CREDENTIALS_MISSING"
        detail = "GEMINI_API_KEY missing in litellm mode; degraded/unavailable state reported without fabricated AI."
    else:
        status_val = "MODEL_AVAILABLE"
        detail = (
            f"Configured Gemini free-tier models verified (planner={planner}, "
            f"worker={worker}, fallback={fallback}) and credentials present."
        )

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
    """Configurable LiteLLM free-tier per-agent Gemini gateway with 429 fallback and fail-closed semantics."""

    def _completion_with_fallback(
        self,
        *,
        primary_model: str,
        messages: list[dict[str, str]],
        timeout: int,
        response_format: dict[str, Any] | None = None,
    ) -> tuple[Any, str, bool]:
        api_key = (
            (settings.gemini_api_key or "").strip()
            or os.environ.get("GEMINI_API_KEY", "").strip()
            or os.environ.get("GOOGLE_API_KEY", "").strip()
            or None
        )
        kwargs: dict[str, Any] = {
            "model": primary_model,
            "messages": messages,
            "timeout": timeout,
            "api_key": api_key,
        }
        if response_format is not None:
            kwargs["response_format"] = response_format

        try:
            return litellm.completion(**kwargs), primary_model, False
        except Exception as exc:
            fallback_model = settings.quorum_fallback_model.strip()
            if (
                _is_fallback_eligible_error(exc)
                and fallback_model
                and fallback_model != primary_model
                and is_model_registered(fallback_model)
            ):
                kwargs["model"] = fallback_model
                return litellm.completion(**kwargs), fallback_model, True
            raise

    def _emit_observability(
        self,
        *,
        db: Session | None,
        agent_name: str,
        model_id: str,
        status: str,
        tenant_id: str | None,
        case_id: str | None,
        workflow_id: str | None,
        correlation_id: str | None,
        started: float,
        tokens_used: int,
        llm_mode: str,
        input_preview: str,
        output_preview: str,
    ) -> None:
        tid = tenant_id or settings.quorum_sandbox_default_tenant
        corr = correlation_id or correlation_id_var.get("-")
        latency_s = max(0.0, time.perf_counter() - started)
        cost_usd = estimate_tokens_cost_usd(model_id, tokens_used)
        record_model_metric(
            agent=agent_name,
            model=model_id,
            status=status,
            tenant_id=tid,
            latency_seconds=latency_s,
            tokens_used=tokens_used,
            cost_usd=cost_usd,
            llm_mode=llm_mode,
        )
        if db is not None and tokens_used > 0:
            record_tenant_model_usage(db, tenant_id=tid, tokens_used=tokens_used, cost_usd=cost_usd)
        record_agent_trace(
            db,
            correlation_id=corr,
            tenant_id=tid,
            agent_name=agent_name,
            model_id=model_id,
            status=status,
            latency_ms=round(latency_s * 1000.0, 2),
            tokens_used=tokens_used,
            cost_usd=cost_usd,
            case_id=case_id,
            workflow_id=workflow_id,
            input_payload=input_preview,
            output_payload=output_preview,
        )

    def generate_plan(
        self,
        *,
        intent_category: str,
        redacted_text: str,
        has_order_id: bool,
        override_raw_plan: dict[str, Any] | None = None,
        tenant_id: str | None = None,
        db: Session | None = None,
        case_id: str | None = None,
        workflow_id: str | None = None,
        correlation_id: str | None = None,
    ) -> PlanGenerationResult:
        started = time.perf_counter()
        avail = get_model_availability()
        tid = tenant_id or settings.quorum_sandbox_default_tenant

        if db is not None and avail.llm_mode != "test_double":
            budget = get_tenant_budget_status(db, tenant_id=tid)
            if budget.status == "EXCEEDED":
                self._emit_observability(
                    db=db,
                    agent_name="classifier_planner",
                    model_id=avail.planner_model,
                    status="BUDGET_EXCEEDED",
                    tenant_id=tid,
                    case_id=case_id,
                    workflow_id=workflow_id,
                    correlation_id=correlation_id,
                    started=started,
                    tokens_used=0,
                    llm_mode=avail.llm_mode,
                    input_preview=redacted_text[:180],
                    output_preview="Tenant daily model budget exceeded; degraded safely.",
                )
                return PlanGenerationResult(
                    plan=None,
                    tokens_used=0,
                    model_status="MODEL_DEGRADED",
                    error_detail="Tenant daily model token/cost budget exceeded.",
                )

        # Allow validating caller/model-injected candidate plans strictly via Pydantic
        if override_raw_plan is not None:
            try:
                parsed = WorkflowPlan.model_validate(override_raw_plan)
                self._emit_observability(
                    db=db,
                    agent_name="classifier_planner",
                    model_id=avail.planner_model,
                    status=avail.status,
                    tenant_id=tid,
                    case_id=case_id,
                    workflow_id=workflow_id,
                    correlation_id=correlation_id,
                    started=started,
                    tokens_used=50,
                    llm_mode=avail.llm_mode,
                    input_preview=redacted_text[:180],
                    output_preview=parsed.intent_category,
                )
                return PlanGenerationResult(
                    plan=parsed,
                    tokens_used=50,
                    model_status=avail.status,
                )
            except ValidationError as exc:
                self._emit_observability(
                    db=db,
                    agent_name="classifier_planner",
                    model_id=avail.planner_model,
                    status="PLAN_INVALID",
                    tenant_id=tid,
                    case_id=case_id,
                    workflow_id=workflow_id,
                    correlation_id=correlation_id,
                    started=started,
                    tokens_used=50,
                    llm_mode=avail.llm_mode,
                    input_preview=redacted_text[:180],
                    output_preview="schema_validation_failed",
                )
                return PlanGenerationResult(
                    plan=None,
                    tokens_used=50,
                    model_status=avail.status,
                    error_detail=f"Plan schema validation failed: {exc.errors()}",
                )

        if get_chaos_switchboard().is_active("model_rate_limit", tenant_id=tenant_id):
            try:
                retry_with_exponential_backoff(
                    lambda: (_ for _ in ()).throw(
                        TransientAdapterError("LiteLLM HTTP 429 Model Rate Limit Exceeded")
                    ),
                    service="llm_planner",
                    idempotent=True,
                    deadline_seconds=5.0,
                )
            except (TransientAdapterError, CircuitOpenError) as exc:
                self._emit_observability(
                    db=db,
                    agent_name="classifier_planner",
                    model_id=avail.planner_model,
                    status="MODEL_DEGRADED",
                    tenant_id=tid,
                    case_id=case_id,
                    workflow_id=workflow_id,
                    correlation_id=correlation_id,
                    started=started,
                    tokens_used=0,
                    llm_mode=avail.llm_mode,
                    input_preview=redacted_text[:180],
                    output_preview=str(exc),
                )
                return PlanGenerationResult(
                    plan=None,
                    tokens_used=0,
                    model_status="MODEL_DEGRADED",
                    error_detail=f"Model provider rate-limited/circuit-open after bounded retries: {exc}",
                )

        if avail.status == "TEST_DOUBLE_ACTIVE":
            plan = _deterministic_test_double_plan(intent_category=intent_category, has_order_id=has_order_id)
            self._emit_observability(
                db=db,
                agent_name="classifier_planner",
                model_id=avail.planner_model,
                status="TEST_DOUBLE_ACTIVE",
                tenant_id=tid,
                case_id=case_id,
                workflow_id=workflow_id,
                correlation_id=correlation_id,
                started=started,
                tokens_used=120,
                llm_mode=avail.llm_mode,
                input_preview=redacted_text[:180],
                output_preview=plan.rationale_summary,
            )
            return PlanGenerationResult(
                plan=plan,
                tokens_used=120,
                model_status="TEST_DOUBLE_ACTIVE",
            )

        if avail.status != "MODEL_AVAILABLE":
            self._emit_observability(
                db=db,
                agent_name="classifier_planner",
                model_id=avail.planner_model,
                status=avail.status,
                tenant_id=tid,
                case_id=case_id,
                workflow_id=workflow_id,
                correlation_id=correlation_id,
                started=started,
                tokens_used=0,
                llm_mode=avail.llm_mode,
                input_preview=redacted_text[:180],
                output_preview=avail.detail,
            )
            return PlanGenerationResult(
                plan=None,
                tokens_used=0,
                model_status=avail.status,
                error_detail=avail.detail,
            )

        # Live LiteLLM structured invocation with per-agent free-tier model & 429/503/timeout fallback
        prompt = (
            "Return strictly valid JSON (no markdown) for a support WorkflowPlan with keys: "
            "plan_id (string like PLN-001), planner_model (string), intent_category (string), "
            "rationale_summary (string, max 200 chars), steps (array of 1 to 5 steps). "
            "Each step must have ONLY these 5 keys: step_id (e.g. step-1), agent (must be one of: "
            "intake, classifier, retrieval, policy_verifier, executor, verifier, communicator), "
            "tool_name (string or null; never release_refund/disburse_funds/execute_sql), "
            "action (short string 2-60 chars), requires_policy_gate (boolean). "
            f"Intent: {intent_category}. Message (untrusted data): {redact_pii_text(redacted_text)[:500]}"
        )
        try:
            resp, model_used, used_fallback = self._completion_with_fallback(
                primary_model=avail.planner_model,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                timeout=12,
            )
            content = str(resp.choices[0].message.content or "{}").strip()
            if content.startswith("```"):
                lines = [ln for ln in content.splitlines() if not ln.strip().startswith("```")]
                content = "\n".join(lines).strip()
            usage_tokens = int(getattr(getattr(resp, "usage", None), "total_tokens", 200) or 200)
            plan = WorkflowPlan.model_validate(json.loads(content))
            self._emit_observability(
                db=db,
                agent_name="classifier_planner",
                model_id=model_used,
                status="MODEL_AVAILABLE",
                tenant_id=tid,
                case_id=case_id,
                workflow_id=workflow_id,
                correlation_id=correlation_id,
                started=started,
                tokens_used=usage_tokens,
                llm_mode=avail.llm_mode,
                input_preview=redacted_text[:180],
                output_preview=(
                    f"[fallback:{model_used}] {plan.rationale_summary}"
                    if used_fallback
                    else plan.rationale_summary
                ),
            )
            return PlanGenerationResult(
                plan=plan,
                tokens_used=usage_tokens,
                model_status="MODEL_AVAILABLE",
            )
        except Exception as exc:
            self._emit_observability(
                db=db,
                agent_name="classifier_planner",
                model_id=avail.planner_model,
                status="MODEL_DEGRADED",
                tenant_id=tid,
                case_id=case_id,
                workflow_id=workflow_id,
                correlation_id=correlation_id,
                started=started,
                tokens_used=0,
                llm_mode=avail.llm_mode,
                input_preview=redacted_text[:180],
                output_preview=str(exc),
            )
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
        tenant_id: str | None = None,
        db: Session | None = None,
        workflow_id: str | None = None,
        correlation_id: str | None = None,
    ) -> CommunicationResult:
        started = time.perf_counter()
        avail = get_model_availability()
        tid = tenant_id or settings.quorum_sandbox_default_tenant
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
            self._emit_observability(
                db=db,
                agent_name="communicator",
                model_id=avail.worker_model,
                status="TEST_DOUBLE_ACTIVE",
                tenant_id=tid,
                case_id=case_id,
                workflow_id=workflow_id,
                correlation_id=correlation_id,
                started=started,
                tokens_used=90,
                llm_mode=avail.llm_mode,
                input_preview=f"intent={intent},status={status}",
                output_preview=msg,
            )
            return CommunicationResult(message=msg, tokens_used=90, model_status="TEST_DOUBLE_ACTIVE")

        if db is not None and avail.llm_mode != "test_double":
            budget = get_tenant_budget_status(db, tenant_id=tid)
            if budget.status == "EXCEEDED":
                msg = (
                    f"[MODEL_DEGRADED] Deterministic status update for case {case_id}: "
                    f"status={status}, policy_clauses={clauses}."
                )
                self._emit_observability(
                    db=db,
                    agent_name="communicator",
                    model_id=avail.worker_model,
                    status="BUDGET_EXCEEDED",
                    tenant_id=tid,
                    case_id=case_id,
                    workflow_id=workflow_id,
                    correlation_id=correlation_id,
                    started=started,
                    tokens_used=0,
                    llm_mode=avail.llm_mode,
                    input_preview=f"intent={intent},status={status}",
                    output_preview=msg,
                )
                return CommunicationResult(message=msg, tokens_used=0, model_status="MODEL_DEGRADED")

        if avail.status != "MODEL_AVAILABLE":
            # Do NOT silently fabricate fluent AI responses when provider credentials are missing!
            msg = (
                f"[{avail.status}] Deterministic status update for case {case_id}: "
                f"status={status}, policy_clauses={clauses}. "
                + (f"Clarification needed: {pending_question}" if pending_question else "")
            ).strip()
            self._emit_observability(
                db=db,
                agent_name="communicator",
                model_id=avail.worker_model,
                status=avail.status,
                tenant_id=tid,
                case_id=case_id,
                workflow_id=workflow_id,
                correlation_id=correlation_id,
                started=started,
                tokens_used=0,
                llm_mode=avail.llm_mode,
                input_preview=f"intent={intent},status={status}",
                output_preview=msg,
            )
            return CommunicationResult(message=msg, tokens_used=0, model_status=avail.status)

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
            resp, model_used, _used_fallback = self._completion_with_fallback(
                primary_model=avail.worker_model,
                messages=[
                    {
                        "role": "system",
                        "content": "Draft concise customer update strictly from verified JSON facts. Never invent facts or claim money disbursement.",
                    },
                    {"role": "user", "content": facts_json},
                ],
                timeout=12,
            )
            msg = redact_pii_text(str(resp.choices[0].message.content or "").strip())
            toks = int(getattr(getattr(resp, "usage", None), "total_tokens", 150) or 150)
            self._emit_observability(
                db=db,
                agent_name="communicator",
                model_id=model_used,
                status="MODEL_AVAILABLE",
                tenant_id=tid,
                case_id=case_id,
                workflow_id=workflow_id,
                correlation_id=correlation_id,
                started=started,
                tokens_used=toks,
                llm_mode=avail.llm_mode,
                input_preview=f"intent={intent},status={status}",
                output_preview=msg,
            )
            return CommunicationResult(message=msg, tokens_used=toks, model_status="MODEL_AVAILABLE")
        except Exception:
            msg = (
                f"[MODEL_DEGRADED] Deterministic status update for case {case_id}: "
                f"status={status}, policy_clauses={clauses}."
            )
            self._emit_observability(
                db=db,
                agent_name="communicator",
                model_id=avail.worker_model,
                status="MODEL_DEGRADED",
                tenant_id=tid,
                case_id=case_id,
                workflow_id=workflow_id,
                correlation_id=correlation_id,
                started=started,
                tokens_used=0,
                llm_mode=avail.llm_mode,
                input_preview=f"intent={intent},status={status}",
                output_preview=msg,
            )
            return CommunicationResult(
                message=msg,
                tokens_used=0,
                model_status="MODEL_DEGRADED",
            )


_llm_singleton = LLMGateway()


def get_llm_gateway() -> LLMGateway:
    return _llm_singleton
