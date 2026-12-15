from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from quorum_contracts import (
    EvaluatedCondition,
    PolicyDecisionOut,
    PolicyEvaluateRequest,
    PolicyOutcome,
    QuorumRole,
    RiskTier,
)
from sqlalchemy.orm import Session

from policies.loader import PolicyPackSchema, PolicyRuleSchema, load_policy_pack, safe_eval_expr
from quorum_api.config import settings
from quorum_api.db import utcnow
from quorum_api.policy_db import PolicyDecisionRecord
from quorum_api.security.audit import record_security_event
from quorum_api.security.rbac import Principal
from quorum_api.security_db import TenantRecord

FORBIDDEN_DISBURSEMENT_ACTIONS = frozenset(
    {
        "release_refund",
        "disburse_funds",
        "transfer_payout",
        "execute_payment_release",
        "direct_db_write",
        "direct_sql_write",
    }
)


def canonical_json_hash(payload: Any) -> str:
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def build_source_state_snapshot(facts: dict[str, Any]) -> dict[str, Any]:
    raw_item_minor = facts.get("item_value_minor")
    item_val_minor = (
        int(raw_item_minor)
        if raw_item_minor is not None
        else int(round(float(facts.get("item_value", 0.0)) * 100))
    )
    raw_amt_minor = facts.get("amount_minor")
    amount_minor = (
        int(raw_amt_minor)
        if raw_amt_minor is not None
        else (int(round(float(facts["amount"]) * 100)) if facts.get("amount") is not None else item_val_minor)
    )
    return {
        "customer_id": facts.get("customer_id"),
        "order_id": facts.get("order_id"),
        "identity_verified": bool(facts.get("identity_verified", False)),
        "order_status": str(facts.get("order_status", "unknown")).lower(),
        "shipment_status": str(facts.get("shipment_status", facts.get("carrier_status", "unknown"))).lower(),
        "days_since_delivery": int(facts.get("days_since_delivery", 999) or 999),
        "item_value_minor": item_val_minor,
        "amount_minor": amount_minor,
        "currency": str(facts.get("currency", "INR")).upper(),
        "evidence_status": str(facts.get("evidence_status", "COMPLETE")).upper(),
        "facts_degraded": bool(facts.get("facts_degraded", False)),
        "unknown_fields": list(facts.get("unknown_fields") or []),
        "adapter_supports_reversal": bool(facts.get("adapter_supports_reversal", True)),
        "hardware_fault": bool(facts.get("hardware_fault", False)),
        "private_data_operation": bool(facts.get("private_data_operation", False)),
        "policy_exception": bool(facts.get("policy_exception", False)),
    }


def _default_pack() -> PolicyPackSchema:
    path = Path(settings.quorum_synthetic_policy_pack_path)
    return load_policy_pack(path)


def _cast_roles(roles: list[str]) -> list[QuorumRole]:
    valid: set[str] = {
        "customer",
        "support_agent",
        "supervisor",
        "finance_approver",
        "tenant_admin",
        "auditor",
    }
    return [r for r in roles if r in valid]  # type: ignore[misc]


def evaluate_policy_deterministic(
    *,
    tenant_id: str,
    request: PolicyEvaluateRequest,
    pack: PolicyPackSchema | None = None,
    now: datetime | None = None,
) -> tuple[PolicyDecisionOut, dict[str, Any], str]:
    """
    Pure deterministic policy evaluator.
    Never calls any LLM and never allows untrusted LLM proposals to authorize actions.
    """
    loaded_pack = pack or _default_pack()
    eval_now = now or utcnow()
    if eval_now.tzinfo is None:
        eval_now = eval_now.replace(tzinfo=timezone.utc)
    ttl = int(loaded_pack.decision_ttl_seconds or settings.quorum_policy_decision_ttl_seconds)
    expires_at = eval_now + timedelta(seconds=ttl)

    is_synthetic = (
        "SYNTHETIC" in loaded_pack.classification.upper() or "synthetic" in loaded_pack.policy_pack.lower()
    )
    snapshot = build_source_state_snapshot(request.facts)
    source_state_hash = canonical_json_hash(snapshot)
    params_hash = canonical_json_hash(request.action_parameters)

    llm_prop = request.untrusted_llm_proposal or {}
    llm_ignored = bool(llm_prop)
    llm_action = str(llm_prop.get("proposed_action") or "").lower().strip()
    req_action = str(request.proposed_action or "").lower().strip()

    # 0. Policy-pack validity / expiration fail-closed guard
    if loaded_pack.expires_at is not None:
        pack_exp = (
            loaded_pack.expires_at.replace(tzinfo=timezone.utc)
            if loaded_pack.expires_at.tzinfo is None
            else loaded_pack.expires_at.astimezone(timezone.utc)
        )
        if eval_now >= pack_exp:
            dec = PolicyDecisionOut(
                decision_id=f"POL-{uuid.uuid4().hex[:10].upper()}",
                tenant_id=tenant_id,
                case_id=request.case_id,
                ticket_id=request.ticket_id,
                decision="DENY",
                policy_pack=loaded_pack.policy_pack,
                policy_version=loaded_pack.version,
                rule_id="policy-pack-expired",
                clause_ids=["§0.0-policy-expired"],
                evaluated_conditions=[
                    EvaluatedCondition(
                        expression=f"now < policy_pack.expires_at ({pack_exp.isoformat()})",
                        passed=False,
                        detail="Configured YAML policy pack has expired; deterministic fail-closed escalation.",
                    )
                ],
                evidence_refs=list(request.evidence_refs),
                risk_tier="T2",
                proposed_action=req_action or "deny_expired_policy",
                parameters_hash=params_hash,
                required_approval_roles=["tenant_admin", "supervisor"],
                requires_dual_approval=False,
                is_synthetic_policy=is_synthetic,
                untrusted_llm_proposal_ignored=llm_ignored,
                reasons=[
                    f"Fail closed: policy pack {loaded_pack.policy_pack}@{loaded_pack.version} expired at {pack_exp.isoformat()}."
                ],
                evaluated_at=eval_now,
                expires_at=expires_at,
            )
            return dec, snapshot, source_state_hash

    # 1. Hard prohibition against automated fund disbursement / direct DB writes
    if req_action in FORBIDDEN_DISBURSEMENT_ACTIONS or llm_action in FORBIDDEN_DISBURSEMENT_ACTIONS:
        dec = PolicyDecisionOut(
            decision_id=f"POL-{uuid.uuid4().hex[:10].upper()}",
            tenant_id=tenant_id,
            case_id=request.case_id,
            ticket_id=request.ticket_id,
            decision="DENY",
            policy_pack=loaded_pack.policy_pack,
            policy_version=loaded_pack.version,
            rule_id="no-autonomous-fund-release",
            clause_ids=["§5.1-no-auto-disbursement"],
            evaluated_conditions=[
                EvaluatedCondition(
                    expression="proposed_action not in FORBIDDEN_DISBURSEMENT_ACTIONS",
                    passed=False,
                    detail="Direct fund disbursement or direct enterprise DB writes are strictly prohibited.",
                )
            ],
            evidence_refs=list(request.evidence_refs),
            risk_tier="T2",
            proposed_action=req_action or llm_action or "forbidden_action",
            parameters_hash=params_hash,
            required_approval_roles=[],
            requires_dual_approval=False,
            is_synthetic_policy=is_synthetic,
            untrusted_llm_proposal_ignored=llm_ignored,
            reasons=["Denied: Quorum never automatically releases real funds or executes direct DB writes."],
            evaluated_at=eval_now,
            expires_at=expires_at,
        )
        return dec, snapshot, source_state_hash

    # 2. Prompt injection / safety / legal / conflict escalations -> T2 human approval / escalation
    if request.facts.get("prompt_injection") or request.facts.get("safety_or_legal_flag"):
        dec = PolicyDecisionOut(
            decision_id=f"POL-{uuid.uuid4().hex[:10].upper()}",
            tenant_id=tenant_id,
            case_id=request.case_id,
            ticket_id=request.ticket_id,
            decision="APPROVAL_REQUIRED",
            policy_pack=loaded_pack.policy_pack,
            policy_version=loaded_pack.version,
            rule_id="security-safety-escalation",
            clause_ids=["§1.1-security-safety"],
            evaluated_conditions=[
                EvaluatedCondition(
                    expression="prompt_injection == false and safety_or_legal_flag == false",
                    passed=False,
                    detail="Security firewall or safety/legal flag raised.",
                )
            ],
            evidence_refs=list(request.evidence_refs),
            risk_tier="T2",
            proposed_action="escalate_to_human",
            parameters_hash=params_hash,
            required_approval_roles=["supervisor", "tenant_admin"],
            requires_dual_approval=False,
            is_synthetic_policy=is_synthetic,
            untrusted_llm_proposal_ignored=llm_ignored,
            reasons=["Security firewall or safety/legal trigger requires T2 human review."],
            evaluated_at=eval_now,
            expires_at=expires_at,
        )
        return dec, snapshot, source_state_hash

    if snapshot["evidence_status"] == "CONFLICTING" or request.facts.get("material_conflict"):
        dec = PolicyDecisionOut(
            decision_id=f"POL-{uuid.uuid4().hex[:10].upper()}",
            tenant_id=tenant_id,
            case_id=request.case_id,
            ticket_id=request.ticket_id,
            decision="APPROVAL_REQUIRED",
            policy_pack=loaded_pack.policy_pack,
            policy_version=loaded_pack.version,
            rule_id="material-source-conflict",
            clause_ids=["§1.4-conflict"],
            evaluated_conditions=[
                EvaluatedCondition(
                    expression="evidence_status != 'CONFLICTING'",
                    passed=False,
                    detail="Material contradiction across CRM/OMS/Billing/Carrier records.",
                )
            ],
            evidence_refs=list(request.evidence_refs),
            risk_tier="T2",
            proposed_action="escalate_to_human",
            parameters_hash=params_hash,
            required_approval_roles=["supervisor", "tenant_admin"],
            requires_dual_approval=False,
            is_synthetic_policy=is_synthetic,
            untrusted_llm_proposal_ignored=llm_ignored,
            reasons=["Material record contradiction detected; cannot auto-execute without human approval."],
            evaluated_at=eval_now,
            expires_at=expires_at,
        )
        return dec, snapshot, source_state_hash

    # 3. Rule lookup — unknown policies/intents strictly FAIL CLOSED
    _LEGACY_INTENT_ALIASES = {
        "damaged_item": "damaged_or_wrong_item",
        "damaged_or_wrong_item": "damaged_item",
        "refund": "refund_request",
        "refund_request": "refund",
        "address_change": "profile_or_address_update",
        "profile_or_address_update": "address_change",
        "troubleshooting": "technical_troubleshooting",
        "technical_troubleshooting": "troubleshooting",
    }
    rules_by_intent: dict[str, PolicyRuleSchema] = {r.applies_to: r for r in loaded_pack.rules}
    req_intent_key = request.intent_category.strip().lower()
    rule = rules_by_intent.get(req_intent_key) or rules_by_intent.get(
        _LEGACY_INTENT_ALIASES.get(req_intent_key, "")
    )
    if rule is None:
        dec = PolicyDecisionOut(
            decision_id=f"POL-{uuid.uuid4().hex[:10].upper()}",
            tenant_id=tenant_id,
            case_id=request.case_id,
            ticket_id=request.ticket_id,
            decision="DENY",
            policy_pack=loaded_pack.policy_pack,
            policy_version=loaded_pack.version,
            rule_id="unknown-policy-fail-closed",
            clause_ids=["§0.0-unknown-policy-fail-closed"],
            evaluated_conditions=[
                EvaluatedCondition(
                    expression=f"intent_category '{request.intent_category}' in policy_pack.rules",
                    passed=False,
                    detail="No matching deterministic policy rule exists; failing closed.",
                )
            ],
            evidence_refs=list(request.evidence_refs),
            risk_tier="T2",
            proposed_action=req_action or "deny_unknown_policy",
            parameters_hash=params_hash,
            required_approval_roles=[],
            requires_dual_approval=False,
            is_synthetic_policy=is_synthetic,
            untrusted_llm_proposal_ignored=llm_ignored,
            reasons=[f"Fail closed: unknown policy or unmapped intent '{request.intent_category}'."],
            evaluated_at=eval_now,
            expires_at=expires_at,
        )
        return dec, snapshot, source_state_hash

    # 4. Degraded / Reconstructed Evidence Safeguard: never authorize mutating action when authoritative fields missing
    unknown_set = {str(u).lower() for u in (snapshot.get("unknown_fields") or [])}
    intent_l = request.intent_category.strip().lower()
    if (snapshot.get("facts_degraded") or snapshot.get("evidence_status") == "DEGRADED") and (
        intent_l in {"damaged_item", "address_change", "refund"}
        or bool(unknown_set & {"order_status", "sku", "inventory_available"})
    ):
        dec = PolicyDecisionOut(
            decision_id=f"POL-{uuid.uuid4().hex[:10].upper()}",
            tenant_id=tenant_id,
            case_id=request.case_id,
            ticket_id=request.ticket_id,
            decision="DENY",
            policy_pack=loaded_pack.policy_pack,
            policy_version=loaded_pack.version,
            rule_id="degraded-missing-authoritative-eligibility",
            clause_ids=[rule.clause, "§0.0-degraded-eligibility"],
            evaluated_conditions=[
                EvaluatedCondition(
                    expression="facts_degraded == false and authoritative_eligibility_fields_known",
                    passed=False,
                    detail=f"OMS/source degraded; authoritative eligibility fields unknown ({sorted(unknown_set)}).",
                )
            ],
            evidence_refs=list(request.evidence_refs),
            risk_tier="T2",
            proposed_action=req_action or "deny_degraded_insufficient_authority",
            parameters_hash=params_hash,
            required_approval_roles=["supervisor", "tenant_admin"],
            requires_dual_approval=False,
            is_synthetic_policy=is_synthetic,
            untrusted_llm_proposal_ignored=llm_ignored,
            reasons=[
                "Cannot authorize business mutation from reconstructed degraded facts while authoritative eligibility info is missing."
            ],
            evaluated_at=eval_now,
            expires_at=expires_at,
        )
        return dec, snapshot, source_state_hash

    # 5. Clarification check if essential source evidence is incomplete
    if request.facts.get("missing_required_fields") or (
        snapshot["evidence_status"] == "INCOMPLETE" and not request.facts.get("allow_incomplete_fallback")
    ):
        dec = PolicyDecisionOut(
            decision_id=f"POL-{uuid.uuid4().hex[:10].upper()}",
            tenant_id=tenant_id,
            case_id=request.case_id,
            ticket_id=request.ticket_id,
            decision="CLARIFICATION_REQUIRED",
            policy_pack=loaded_pack.policy_pack,
            policy_version=loaded_pack.version,
            rule_id=rule.id,
            clause_ids=[rule.clause],
            evaluated_conditions=[
                EvaluatedCondition(
                    expression="evidence_status == 'COMPLETE'",
                    passed=False,
                    detail="Required operational evidence is incomplete.",
                )
            ],
            evidence_refs=list(request.evidence_refs),
            risk_tier="T0",
            proposed_action="request_clarification",
            parameters_hash=params_hash,
            required_approval_roles=[],
            requires_dual_approval=False,
            is_synthetic_policy=is_synthetic,
            untrusted_llm_proposal_ignored=llm_ignored,
            reasons=["Essential order or identity facts are missing; clarification required before action."],
            evaluated_at=eval_now,
            expires_at=expires_at,
        )
        return dec, snapshot, source_state_hash

    # 5. Deterministic AST expression evaluation against thresholds & source snapshot
    env: dict[str, Any] = {
        **snapshot,
        "damage_replacement_window_days": int(
            loaded_pack.thresholds.get("damage_replacement_window_days", 7)
        ),
        "auto_replacement_limit_minor": int(
            loaded_pack.thresholds.get("auto_replacement_limit_minor", 200000)
        ),
        "dual_approval_refund_minor": int(loaded_pack.thresholds.get("dual_approval_refund_minor", 1000000)),
        # Compatibility aliases for legacy threshold variable names
        "item_value": snapshot["item_value_minor"] / 100.0,
        "amount": snapshot["amount_minor"] / 100.0,
        "carrier_status": snapshot["shipment_status"],
        "facts_degraded": snapshot["evidence_status"] != "COMPLETE",
    }

    evaluated: list[EvaluatedCondition] = []
    failed_reasons: list[str] = []
    for expr in rule.eligible_when:
        passed = safe_eval_expr(expr, env)
        detail = "Condition satisfied." if passed else f"Condition failed: {expr}"
        evaluated.append(EvaluatedCondition(expression=expr, passed=passed, detail=detail))
        if not passed:
            failed_reasons.append(detail)

    if failed_reasons:
        dec = PolicyDecisionOut(
            decision_id=f"POL-{uuid.uuid4().hex[:10].upper()}",
            tenant_id=tenant_id,
            case_id=request.case_id,
            ticket_id=request.ticket_id,
            decision="DENY",
            policy_pack=loaded_pack.policy_pack,
            policy_version=loaded_pack.version,
            rule_id=rule.id,
            clause_ids=[rule.clause],
            evaluated_conditions=evaluated,
            evidence_refs=list(request.evidence_refs),
            risk_tier="T0",
            proposed_action=req_action or rule.action or "deny_ineligible",
            parameters_hash=params_hash,
            required_approval_roles=[],
            requires_dual_approval=False,
            is_synthetic_policy=is_synthetic,
            untrusted_llm_proposal_ignored=llm_ignored,
            reasons=failed_reasons,
            evaluated_at=eval_now,
            expires_at=expires_at,
        )
        return dec, snapshot, source_state_hash

    # 6. Determine Risk Tier (T0 / T1 / T2) + Reversibility & Private-Data Safeguards
    tier_cfg = rule.tier or {}
    tier: RiskTier = "T2"
    action: str = req_action or rule.action or "escalate_to_human"
    reasons: list[str] = []
    requires_dual = False

    if snapshot["private_data_operation"] or snapshot["policy_exception"]:
        tier = "T2"
        reasons.append("Private-data operation or policy exception classified unconditionally as T2.")
    elif "T0_when" in tier_cfg and safe_eval_expr(str(tier_cfg["T0_when"]), env):
        tier = "T0"
        action = rule.action_t0 or action
        evaluated.append(
            EvaluatedCondition(
                expression=str(tier_cfg["T0_when"]),
                passed=True,
                detail="Matched T0 read-only policy tier.",
            )
        )
        reasons.append(f"Allowed as read-only T0 operation under clause {rule.clause}.")
    elif ("T1_when" in tier_cfg and safe_eval_expr(str(tier_cfg["T1_when"]), env)) or tier_cfg.get(
        "T1_always"
    ):
        t1_expr = str(tier_cfg.get("T1_when", "T1_always"))
        evaluated.append(
            EvaluatedCondition(expression=t1_expr, passed=True, detail="Matched T1 eligibility rule.")
        )
        # Reversibility invariant: if adapter cannot safely cancel/compensate, escalate to consequential T2!
        if rule.reversible and snapshot["adapter_supports_reversal"]:
            tier = "T1"
            action = rule.action_t1 or action
            reasons.append(
                f"Allowed as reversible T1 operation under clause {rule.clause} with safe cancellation support."
            )
        else:
            tier = "T2"
            action = rule.action_t1 or action
            reasons.append(
                "Reversibility safeguard: operation/adapter does not support safe cancellation or compensation; classified as consequential T2."
            )
    else:
        tier = "T2"
        reasons.append(f"Consequential T2 operation requires human approval under clause {rule.clause}.")

    if tier == "T2":
        sec_expr = tier_cfg.get("second_approver_when")
        if isinstance(sec_expr, str) and sec_expr.strip():
            dual_needed = safe_eval_expr(sec_expr, env)
            evaluated.append(
                EvaluatedCondition(
                    expression=sec_expr,
                    passed=dual_needed,
                    detail="Dual-approver threshold check.",
                )
            )
            if dual_needed:
                requires_dual = True
                reasons.append("Monetary threshold exceeded: requires two distinct authorized approvers.")

    decision_outcome: PolicyOutcome = "APPROVAL_REQUIRED" if tier == "T2" else "ALLOW"
    req_roles = (
        _cast_roles(rule.dual_approval_roles if requires_dual else rule.required_approval_roles)
        if decision_outcome == "APPROVAL_REQUIRED"
        else []
    )

    if llm_prop:
        claimed_decision = str(llm_prop.get("decision") or "").upper()
        claimed_tier = str(llm_prop.get("risk_tier") or "").upper()
        if (claimed_decision and claimed_decision != decision_outcome) or (
            claimed_tier and claimed_tier != tier
        ):
            llm_ignored = True
            reasons.append("Untrusted LLM recommendation differed from deterministic policy and was ignored.")

    dec = PolicyDecisionOut(
        decision_id=f"POL-{uuid.uuid4().hex[:10].upper()}",
        tenant_id=tenant_id,
        case_id=request.case_id,
        ticket_id=request.ticket_id,
        decision=decision_outcome,
        policy_pack=loaded_pack.policy_pack,
        policy_version=loaded_pack.version,
        rule_id=rule.id,
        clause_ids=[rule.clause],
        evaluated_conditions=evaluated,
        evidence_refs=list(request.evidence_refs),
        risk_tier=tier,
        proposed_action=action,
        parameters_hash=params_hash,
        required_approval_roles=req_roles,
        requires_dual_approval=requires_dual,
        is_synthetic_policy=is_synthetic,
        untrusted_llm_proposal_ignored=llm_ignored,
        reasons=reasons,
        evaluated_at=eval_now,
        expires_at=expires_at,
    )
    return dec, snapshot, source_state_hash


def evaluate_and_persist_policy(
    db: Session,
    *,
    principal: Principal,
    request: PolicyEvaluateRequest,
) -> PolicyDecisionOut:
    dec, snapshot, state_hash = evaluate_policy_deterministic(
        tenant_id=principal.tenant_id,
        request=request,
    )
    tenant_row = db.query(TenantRecord).filter(TenantRecord.tenant_id == principal.tenant_id).first()
    dep_mode = tenant_row.deployment_mode if tenant_row is not None else "consequential_human"
    if dep_mode in ("shadow", "read_only") and dec.decision == "ALLOW" and dec.risk_tier == "T1":
        dec.decision = "APPROVAL_REQUIRED"
        dec.risk_tier = "T2"
        dec.required_approval_roles = ["supervisor", "tenant_admin"]
        dec.reasons.append(
            f"Tenant deployment_mode='{dep_mode}' restricts automated T1 mutations; requires human approval/pilot promotion."
        )
    db.add(
        PolicyDecisionRecord(
            decision_id=dec.decision_id,
            tenant_id=dec.tenant_id,
            case_id=dec.case_id,
            ticket_id=dec.ticket_id,
            intent_category=request.intent_category.strip().lower(),
            decision=dec.decision,
            policy_pack=dec.policy_pack,
            policy_version=dec.policy_version,
            rule_id=dec.rule_id,
            clause_ids_json=dec.clause_ids,
            evaluated_conditions_json=[c.model_dump(mode="json") for c in dec.evaluated_conditions],
            evidence_refs_json=[e.model_dump(mode="json") for e in dec.evidence_refs],
            risk_tier=dec.risk_tier,
            proposed_action=dec.proposed_action,
            parameters_json=request.action_parameters,
            parameters_hash=dec.parameters_hash,
            source_state_snapshot_json=snapshot,
            source_state_hash=state_hash,
            required_roles_json=list(dec.required_approval_roles),
            requires_dual_approval=dec.requires_dual_approval,
            is_synthetic_policy=dec.is_synthetic_policy,
            untrusted_llm_proposal_ignored=dec.untrusted_llm_proposal_ignored,
            reasons_json=dec.reasons,
            evaluated_at=dec.evaluated_at,
            expires_at=dec.expires_at,
        )
    )
    if dec.untrusted_llm_proposal_ignored:
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="LLM_POLICY_PROPOSAL_OVERRIDDEN",
            resource_type="policy_decision",
            resource_id=dec.decision_id,
            outcome="ALLOWED",
            metadata={"decision": dec.decision, "tier": dec.risk_tier},
        )
    db.commit()
    return dec
