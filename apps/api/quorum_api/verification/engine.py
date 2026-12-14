from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from quorum_contracts import MCPToolInvokeRequest, VerificationOutcomeStatus
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.mcp import get_mcp_gateway
from quorum_api.sandbox_db import (
    SandboxCarrierShipment,
    SandboxOMSOrder,
    SandboxOMSReplacement,
    SandboxPaymentRefundDraft,
)
from quorum_api.security.rbac import Principal


@dataclass
class VerificationEvaluation:
    outcome: VerificationOutcomeStatus
    matched: bool
    verification_strategy: str
    expected_postconditions: dict[str, Any]
    after_snapshot: dict[str, Any]
    state_diff: dict[str, Any]
    poll_attempts: int
    compensation: dict[str, Any] = field(default_factory=lambda: {"status": "NONE_REQUIRED"})
    mismatch_reason: str | None = None
    source_identifiers: dict[str, Any] = field(default_factory=dict)


def build_expected_postconditions(
    *,
    action: str,
    before_snapshot: dict[str, Any],
    order_id: str | None,
    sku: str | None,
    new_shipping_address: str | None,
    account_operation: str | None,
) -> dict[str, Any]:
    """Define explicit expected source-system postconditions BEFORE any write executes."""
    if action == "create_replacement_request":
        return {
            "replacement_status": "CREATED",
            "min_replacement_count": int(before_snapshot.get("replacement_count", 0)) + 1,
            "order_id": order_id,
            "sku": sku,
        }
    if action == "stage_refund_draft":
        return {
            "refund_status": "DRAFT",
            "funds_released": False,
            "min_refund_draft_count": int(before_snapshot.get("refund_draft_count", 0)) + 1,
            "order_id": order_id,
        }
    if action == "update_shipping_address":
        return {
            "shipping_address_updated": True,
            "expected_address": new_shipping_address or "42 Verified Corridor Rd, Bengaluru 560001",
            "min_version": int(before_snapshot.get("version", 1)) + 1,
        }
    if action == "open_logistics_exception_handoff":
        return {
            "exception_code": "INVESTIGATION_OPEN",
            "min_event_count": int(before_snapshot.get("carrier_event_count", 0)) + 1,
        }
    if action == "open_ownership_review":
        return {
            "expected_account_status": (
                "ACTIVE"
                if account_operation == "unlock_account"
                else before_snapshot.get("account_status", "ACTIVE")
            ),
            "secrets_exposed": False,
        }
    if action == "open_tier2_engineering_handoff":
        return {"ticket_escalated": True}
    return {"read_only_confirmed": True}


def _poll_source_once(
    db: Session,
    *,
    principal: Principal,
    case_id: str,
    workflow_id: str,
    order_id: str | None,
    customer_id: str | None,
    action: str,
    intent: str,
    before: dict[str, Any],
    expected: dict[str, Any],
    new_shipping_address: str | None,
    simulate_missing: bool,
    budget_remaining: bool,
) -> tuple[bool, bool, dict[str, Any], dict[str, Any], dict[str, Any], int, str | None]:
    """Perform a single independent authoritative read-back & comparison against expected postconditions."""
    calls_used = 0
    after: dict[str, Any] = {}
    diff: dict[str, Any] = {}
    src_ids: dict[str, Any] = {"order_id": order_id, "customer_id": customer_id}

    if simulate_missing and action in {
        "create_replacement_request",
        "stage_refund_draft",
        "update_shipping_address",
        "open_logistics_exception_handoff",
    }:
        return (
            False,
            False,
            {"simulated_lag_or_missing": True},
            {},
            src_ids,
            0,
            "Authoritative source read-back did not observe expected write record yet.",
        )

    if order_id and budget_remaining:
        if action in {"provide_verified_tracking", "open_logistics_exception_handoff"}:
            lookup_tool = "carrier_get_tracking"
        elif action == "stage_refund_draft" or intent == "refund":
            lookup_tool = "payments_get_refund_status"
        else:
            lookup_tool = "oms_get_order"

        try:
            mcp_ver = get_mcp_gateway().invoke(
                db,
                principal=principal,
                request=MCPToolInvokeRequest(
                    agent_id="verifier",
                    case_id=case_id,
                    workflow_id=workflow_id,
                    tool_name=lookup_tool,
                    arguments={"order_id": order_id},
                ),
            )
            calls_used += 1
            after = dict(mcp_ver.data or {})
        except HTTPException as exc:
            return (
                False,
                True,  # permanent read-back error
                {},
                {},
                src_ids,
                calls_used,
                f"Authoritative source read-back error ({exc.status_code}): {exc.detail}",
            )

        if action == "create_replacement_request":
            rep = (
                db.query(SandboxOMSReplacement)
                .filter(
                    SandboxOMSReplacement.tenant_id == principal.tenant_id,
                    SandboxOMSReplacement.order_id == order_id,
                )
                .order_by(SandboxOMSReplacement.created_at.desc())
                .first()
            )
            rep_count = (
                db.query(SandboxOMSReplacement)
                .filter(
                    SandboxOMSReplacement.tenant_id == principal.tenant_id,
                    SandboxOMSReplacement.order_id == order_id,
                )
                .count()
            )
            after["replacement_count"] = rep_count
            if rep is not None:
                after["replacement_id"] = rep.replacement_id
                after["replacement_status"] = rep.status
                after["tracking_id"] = rep.tracking_id
                after["sku"] = rep.sku
                src_ids["replacement_id"] = rep.replacement_id
                src_ids["tracking_id"] = rep.tracking_id

            exp_cnt = int(expected.get("min_replacement_count", 1))
            if rep is None or rep_count < exp_cnt:
                return (
                    False,
                    False,
                    after,
                    diff,
                    src_ids,
                    calls_used,
                    "Expected replacement record missing on OMS read-back.",
                )
            if rep.status != expected.get("replacement_status", "CREATED") or (
                expected.get("sku") and rep.sku != expected["sku"]
            ):
                return (
                    False,
                    True,
                    after,
                    diff,
                    src_ids,
                    calls_used,
                    f"OMS replacement state mismatch (status={rep.status}, sku={rep.sku}).",
                )
            diff["replacement_count"] = f"{before.get('replacement_count', 0)} -> {rep_count}"
            diff["replacement_id"] = rep.replacement_id

        elif action == "stage_refund_draft" or lookup_tool == "payments_get_refund_status":
            draft = (
                db.query(SandboxPaymentRefundDraft)
                .filter(
                    SandboxPaymentRefundDraft.tenant_id == principal.tenant_id,
                    SandboxPaymentRefundDraft.order_id == order_id,
                )
                .first()
            )
            if draft is None or after.get("funds_released") is not False:
                return (
                    False,
                    False,
                    after,
                    diff,
                    src_ids,
                    calls_used,
                    "Expected refund draft missing or funds_released check failed on Payments read-back.",
                )
            src_ids["refund_id"] = draft.refund_id
            src_ids["invoice_id"] = draft.invoice_id
            after["refund_id"] = draft.refund_id
            after["status"] = draft.status
            diff["refund_draft"] = f"{draft.refund_id} status={draft.status} funds_released=False"

        elif action == "open_logistics_exception_handoff":
            src_ids["tracking_id"] = after.get("tracking_id")
            if after.get("exception_code") != expected.get("exception_code", "INVESTIGATION_OPEN"):
                return (
                    False,
                    False,
                    after,
                    diff,
                    src_ids,
                    calls_used,
                    "Carrier investigation exception_code not observed on read-back.",
                )
            diff["carrier_investigation"] = (
                f"{before.get('shipment_exception_code')} -> {after.get('exception_code')}"
            )

        elif action == "provide_verified_tracking":
            src_ids["tracking_id"] = after.get("tracking_id")
            diff["tracking"] = f"{after.get('tracking_id')}:{after.get('shipment_status')}"

        elif action == "update_shipping_address":
            oms_live = (
                db.query(SandboxOMSOrder)
                .filter(
                    SandboxOMSOrder.tenant_id == principal.tenant_id,
                    SandboxOMSOrder.order_id == order_id,
                )
                .first()
            )
            exp_addr = new_shipping_address or expected.get("expected_address")
            actual_addr = oms_live.shipping_address if oms_live else after.get("shipping_address")
            if actual_addr != exp_addr:
                return (
                    False,
                    True,
                    after,
                    diff,
                    src_ids,
                    calls_used,
                    "OMS shipping address mismatch against expected updated address.",
                )
            diff["shipping_address"] = f"updated -> {str(exp_addr)[:32]}"

    if action == "open_ownership_review" and customer_id and budget_remaining:
        mcp_crm = get_mcp_gateway().invoke(
            db,
            principal=principal,
            request=MCPToolInvokeRequest(
                agent_id="verifier",
                case_id=case_id,
                workflow_id=workflow_id,
                tool_name="crm_get_customer",
                arguments={"customer_id": customer_id},
            ),
        )
        calls_used += 1
        after = dict(mcp_crm.data or {})
        if (
            expected.get("expected_account_status")
            and after.get("account_status") != expected["expected_account_status"]
        ):
            return (
                False,
                True,
                after,
                diff,
                src_ids,
                calls_used,
                f"CRM account status mismatch (expected {expected['expected_account_status']}, got {after.get('account_status')}).",
            )
        diff["account_status"] = f"{before.get('account_status', 'ACTIVE')} -> {after.get('account_status')}"

    if action == "open_tier2_engineering_handoff":
        shp_tkt_id = before.get("sandbox_ticket_id")
        if shp_tkt_id and budget_remaining:
            mcp_tkt = get_mcp_gateway().invoke(
                db,
                principal=principal,
                request=MCPToolInvokeRequest(
                    agent_id="verifier",
                    case_id=case_id,
                    workflow_id=workflow_id,
                    tool_name="ticketing_get_history",
                    arguments={"ticket_id": shp_tkt_id},
                ),
            )
            calls_used += 1
            after = dict(mcp_tkt.data or {})
        diff["tier2_escalation"] = "ESCALATED"

    return True, False, after, diff, src_ids, calls_used, None


def run_independent_verification(
    db: Session,
    *,
    principal: Principal,
    case_id: str,
    workflow_id: str,
    order_id: str | None,
    customer_id: str | None,
    action: str,
    intent: str,
    before_snapshot: dict[str, Any],
    expected_postconditions: dict[str, Any],
    operation_results: list[dict[str, Any]],
    unresolved_dependencies: list[dict[str, Any]],
    new_shipping_address: str | None,
    adapter_supports_reversal: bool,
    force_verification_mismatch: bool,
    simulate_eventual_consistency_polls: int,
    simulate_http_200_missing_record: bool,
    simulate_unknown_external_outcome: bool,
    tool_calls_used: int,
    tool_call_budget: int,
) -> tuple[VerificationEvaluation, int]:
    """
    Independently verify authoritative source-system postconditions using bounded polling.
    Never retries consequential writes solely on timeout; safely compensates where supported.
    """
    latest_op = operation_results[-1] if operation_results else {}
    if simulate_unknown_external_outcome or latest_op.get("status") == "OUTCOME_UNCERTAIN":
        return (
            VerificationEvaluation(
                outcome="UNKNOWN_EXTERNAL_OUTCOME",
                matched=False,
                verification_strategy="uncertain_external_outcome_guard",
                expected_postconditions=expected_postconditions,
                after_snapshot={"external_outcome": "UNCERTAIN"},
                state_diff={},
                poll_attempts=1,
                compensation={
                    "status": "NOT_SAFE_ESCALATED",
                    "detail": "Consequential write never blindly retried when external outcome is uncertain.",
                },
                mismatch_reason="External system returned uncertain outcome; manual reconciliation required.",
                source_identifiers={"order_id": order_id, "customer_id": customer_id},
            ),
            0,
        )

    max_polls = max(1, int(settings.quorum_verification_poll_max_attempts))
    interval_s = max(0.0, int(settings.quorum_verification_poll_interval_ms) / 1000.0)
    extra_calls = 0
    attempts = 0
    matched = False
    hard_mismatch = False
    after: dict[str, Any] = {}
    diff: dict[str, Any] = {}
    src_ids: dict[str, Any] = {"order_id": order_id, "customer_id": customer_id}
    reason: str | None = None

    for poll_idx in range(1, max_polls + 1):
        attempts = poll_idx
        sim_lag = poll_idx <= simulate_eventual_consistency_polls or simulate_http_200_missing_record
        matched, hard_mismatch, after, diff, src_ids, c_used, reason = _poll_source_once(
            db,
            principal=principal,
            case_id=case_id,
            workflow_id=workflow_id,
            order_id=order_id,
            customer_id=customer_id,
            action=action,
            intent=intent,
            before=before_snapshot,
            expected=expected_postconditions,
            new_shipping_address=new_shipping_address,
            simulate_missing=sim_lag,
            budget_remaining=(tool_calls_used + extra_calls) < tool_call_budget,
        )
        extra_calls += c_used
        if matched or hard_mismatch:
            break
        if poll_idx < max_polls and interval_s > 0:
            time.sleep(interval_s)

    if force_verification_mismatch:
        matched = False
        hard_mismatch = True
        reason = "Source-system read-back contradicted expected postcondition."

    # Also ensure carrier tracking ID is captured in source_identifiers if present
    if order_id and not src_ids.get("tracking_id"):
        shp = (
            db.query(SandboxCarrierShipment)
            .filter(
                SandboxCarrierShipment.tenant_id == principal.tenant_id,
                SandboxCarrierShipment.order_id == order_id,
            )
            .first()
        )
        if shp:
            src_ids["tracking_id"] = shp.tracking_id

    if matched:
        outcome: VerificationOutcomeStatus = (
            "PARTIAL_COMPLETION" if unresolved_dependencies else "VERIFIED_SUCCESS"
        )
        return (
            VerificationEvaluation(
                outcome=outcome,
                matched=True,
                verification_strategy="bounded_poll_source_read_back",
                expected_postconditions=expected_postconditions,
                after_snapshot=after,
                state_diff=diff,
                poll_attempts=attempts,
                compensation={"status": "NONE_REQUIRED"},
                mismatch_reason=None,
                source_identifiers=src_ids,
            ),
            extra_calls,
        )

    # Verification failed or remained pending after bounded polling:
    # Distinguish missing record (VERIFICATION_FAILURE) vs eventual-consistency timeout (VERIFICATION_PENDING) vs STATE_MISMATCH
    compensation: dict[str, Any] = {"status": "NOT_SAFE_ESCALATED"}
    if simulate_http_200_missing_record:
        fail_outcome: VerificationOutcomeStatus = "VERIFICATION_FAILURE"
        reason = (
            "HTTP 200 reported by executor but expected replacement/business record missing in source system."
        )
    elif simulate_eventual_consistency_polls >= max_polls and not hard_mismatch:
        fail_outcome = "VERIFICATION_PENDING"
        reason = (
            f"Source system did not surface expected transition within {max_polls} bounded verification polls; "
            "retry suppressed to avoid duplicate consequential write."
        )
    elif hard_mismatch:
        fail_outcome = "STATE_MISMATCH"
    else:
        fail_outcome = "VERIFICATION_FAILURE"

    # Operation-specific safe compensation where supported (only for non-dispatched OMS replacement!)
    if (
        action == "create_replacement_request"
        and fail_outcome == "STATE_MISMATCH"
        and adapter_supports_reversal
        and after.get("replacement_id")
        and after.get("replacement_status") == "CREATED"
    ):
        try:
            comp_res = get_mcp_gateway().invoke(
                db,
                principal=principal,
                request=MCPToolInvokeRequest(
                    agent_id="executor",
                    case_id=case_id,
                    workflow_id=workflow_id,
                    tool_name="oms_cancel_replacement_request",
                    arguments={
                        "replacement_id": after["replacement_id"],
                        "reason": "Safe compensating cancellation after verification state mismatch",
                    },
                    idempotency_key=f"comp-{workflow_id}-{after['replacement_id']}",
                ),
            )
            extra_calls += 1
            compensation = {
                "status": "COMPENSATED",
                "tool_name": "oms_cancel_replacement_request",
                "operation_id": comp_res.operation_id,
                "replacement_id": after["replacement_id"],
            }
        except HTTPException as exc:
            compensation = {
                "status": "COMPENSATION_FAILED",
                "detail": str(exc.detail),
            }

    return (
        VerificationEvaluation(
            outcome=fail_outcome,
            matched=False,
            verification_strategy="bounded_poll_source_read_back",
            expected_postconditions=expected_postconditions,
            after_snapshot=after,
            state_diff=diff,
            poll_attempts=attempts,
            compensation=compensation,
            mismatch_reason=reason,
            source_identifiers=src_ids,
        ),
        extra_calls,
    )
