from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from pydantic import ValidationError
from quorum_contracts import (
    BillingInvoiceLookupArgs,
    CarrierOpenInvestigationArgs,
    CarrierTrackingLookupArgs,
    CRMAccountUpdateArgs,
    CRMCustomerLookupArgs,
    KBHybridSearchArgs,
    MCPOperationRecordOut,
    MCPToolInvokeRequest,
    MCPToolInvokeResponse,
    MinimalCustomerView,
    OMSCancelReplacementArgs,
    OMSCreateReplacementArgs,
    OMSOrderLookupArgs,
    OMSUpdateAddressArgs,
    PaymentsRefundStatusLookupArgs,
    PaymentsStageRefundDraftArgs,
    PolicyEvaluateRequest,
    RiskTier,
    TicketingHistoryLookupArgs,
    TicketingUpdateArgs,
)
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from quorum_api.db import utcnow
from quorum_api.integrations_service import (
    enforce_connector_capabilities_for_tool,
    try_execute_external_mcp_tool,
)
from quorum_api.knowledge import hybrid_kb_search
from quorum_api.logging import correlation_id_var
from quorum_api.mcp.registry import FORBIDDEN_TOOL_NAMES, MCPToolSpec, TOOL_CATALOG
from quorum_api.mcp_db import MCPOperationRecord
from quorum_api.observability.metrics import record_mcp_tool_metric
from quorum_api.policy.approvals import (
    _re_evaluate_live_source_state,
    _sign_credential_binding,
)
from quorum_api.policy.evaluator import canonical_json_hash, evaluate_policy_deterministic
from quorum_api.policy_db import ApprovalCredentialRecord, ApprovalRequestRecord, PolicyDecisionRecord
from quorum_api.resilience import (
    CircuitOpenError,
    ConcurrencyLimitError,
    DeadlineExceededError,
    TransientAdapterError,
    emit_operational_alert,
    enqueue_recovery_job,
    get_chaos_switchboard,
    retry_with_exponential_backoff,
)
from quorum_api.sandbox_db import (
    SandboxBillingInvoice,
    SandboxCarrierEvent,
    SandboxCarrierShipment,
    SandboxCRMCustomer,
    SandboxOMSInventory,
    SandboxOMSOrder,
    SandboxOMSOrderItem,
    SandboxOMSReplacement,
    SandboxPaymentRefundDraft,
    SandboxTicket,
    SandboxTicketMessage,
    SandboxTicketStatusHistory,
)
from quorum_api.security.audit import record_security_event
from quorum_api.security.pii import mask_email, mask_phone, redact_pii_value
from quorum_api.security.rbac import Principal
from quorum_api.security_db import TenantRecord

logger = logging.getLogger("quorum.mcp.gateway")

_GATEWAY_SECRET_FIELDS = frozenset(
    {
        "credential_token",
        "new_shipping_address",
        "shipping_address",
        "email",
        "phone",
        "address",
    }
)


def redact_tool_payload(payload: Any) -> Any:
    """Scrub sensitive credentials and PII from logged or persisted MCP tool payloads."""
    if isinstance(payload, dict):
        cleaned: dict[str, Any] = {}
        for k, v in payload.items():
            kl = str(k).lower()
            if kl in _GATEWAY_SECRET_FIELDS and isinstance(v, str):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = redact_tool_payload(v)
        return cleaned
    if isinstance(payload, list):
        return [redact_tool_payload(x) for x in payload]
    return redact_pii_value(payload)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _record_denied_operation(
    db: Session,
    *,
    principal: Principal,
    request: MCPToolInvokeRequest,
    risk_tier: RiskTier,
    verification_strategy: str,
    event_type: str,
    reason: str,
    started: float,
) -> None:
    latency_ms = max(1, int((time.perf_counter() - started) * 1000))
    redacted_in = redact_tool_payload(request.arguments)
    db.add(
        MCPOperationRecord(
            operation_id=f"MCPOP-{uuid.uuid4().hex[:10].upper()}",
            tenant_id=principal.tenant_id,
            case_id=request.case_id,
            workflow_id=request.workflow_id,
            agent_id=request.agent_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            tool_name=request.tool_name,
            risk_tier=risk_tier,
            policy_decision_id=request.policy_decision_id,
            approval_id=request.approval_id,
            idempotency_key=None,  # Never consume an idempotency slot on a denied pre-flight check
            request_hash=canonical_json_hash(request.arguments),
            redacted_input_json=redacted_in if isinstance(redacted_in, dict) else {"value": redacted_in},
            redacted_output_json=None,
            status="DENIED",
            verification_strategy=verification_strategy,
            latency_ms=latency_ms,
            error_detail=reason[:500],
            created_at=utcnow(),
            updated_at=utcnow(),
        )
    )
    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type=event_type,
        resource_type="mcp_tool",
        resource_id=request.tool_name,
        outcome="DENIED",
        metadata={
            "agent_id": request.agent_id,
            "case_id": request.case_id,
            "workflow_id": request.workflow_id,
            "reason": reason,
        },
    )
    logger.warning(
        "MCP tool invocation denied",
        extra={
            "tool_name": request.tool_name,
            "agent_id": request.agent_id,
            "case_id": request.case_id,
            "workflow_id": request.workflow_id,
            "correlation_id": correlation_id_var.get("-"),
            "reason": reason,
        },
    )
    record_mcp_tool_metric(request.tool_name, risk_tier, "DENIED", float(latency_ms))
    db.commit()


class MCPToolGateway:
    """
    Centralized 7-step authorization, validation, policy, approval, and idempotency gateway
    for all enterprise MCP tool invocations.
    """

    def invoke(
        self,
        db: Session,
        *,
        principal: Principal,
        request: MCPToolInvokeRequest,
    ) -> MCPToolInvokeResponse:
        started = time.perf_counter()

        # Step 1 & 2: Reject forbidden or unknown tools & enforce per-agent tool allow-list
        if request.tool_name in FORBIDDEN_TOOL_NAMES or request.tool_name not in TOOL_CATALOG:
            _record_denied_operation(
                db,
                principal=principal,
                request=request,
                risk_tier="T2",
                verification_strategy="blocked_forbidden_or_unknown",
                event_type="MCP_FORBIDDEN_TOOL_BLOCKED",
                reason=f"Tool '{request.tool_name}' is prohibited or unregistered.",
                started=started,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Tool '{request.tool_name}' is disallowed by MCP gateway policy.",
            )

        spec: MCPToolSpec = TOOL_CATALOG[request.tool_name]
        tenant_row = db.query(TenantRecord).filter(TenantRecord.tenant_id == principal.tenant_id).first()
        dep_mode = tenant_row.deployment_mode if tenant_row is not None else "consequential_human"
        if dep_mode in ("shadow", "read_only") and spec.risk_tier != "T0":
            _record_denied_operation(
                db,
                principal=principal,
                request=request,
                risk_tier=spec.risk_tier,
                verification_strategy=spec.verification_strategy,
                event_type="MCP_DEPLOYMENT_MODE_BLOCKED",
                reason=f"Tenant deployment_mode='{dep_mode}' blocks write tool '{request.tool_name}'.",
                started=started,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Tenant deployment_mode='{dep_mode}' prohibits business write tool '{request.tool_name}'.",
            )
        if request.agent_id not in spec.permitted_agents:
            _record_denied_operation(
                db,
                principal=principal,
                request=request,
                risk_tier=spec.risk_tier,
                verification_strategy=spec.verification_strategy,
                event_type="MCP_ALLOWLIST_DENIED",
                reason=f"Agent '{request.agent_id}' is not allowed to invoke '{request.tool_name}'.",
                started=started,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Agent '{request.agent_id}' lacks allow-list permission for '{request.tool_name}'.",
            )

        # Step 3: Strict Pydantic argument schema validation (extra='forbid')
        try:
            validated_args = spec.args_schema.model_validate(request.arguments)
        except ValidationError as exc:
            _record_denied_operation(
                db,
                principal=principal,
                request=request,
                risk_tier=spec.risk_tier,
                verification_strategy=spec.verification_strategy,
                event_type="MCP_SCHEMA_VALIDATION_FAILED",
                reason=f"Invalid tool arguments: {exc.errors()}",
                started=started,
            )
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid arguments for '{request.tool_name}': {exc.errors()}",
            ) from exc

        # Step 4: Caller RBAC permission & customer resource ownership checks
        if not any(perm in principal.permissions for perm in spec.required_permissions):
            _record_denied_operation(
                db,
                principal=principal,
                request=request,
                risk_tier=spec.risk_tier,
                verification_strategy=spec.verification_strategy,
                event_type="ACCESS_DENIED",
                reason=f"Caller role '{principal.role}' lacks permissions {spec.required_permissions}.",
                started=started,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{principal.role}' cannot invoke '{request.tool_name}'.",
            )

        self._enforce_resource_scope(
            db, principal=principal, spec=spec, args=validated_args, request=request, started=started
        )

        # Step 7 (Pre-check for Idempotency & Uncertain Outcome Reconciliation BEFORE side effects)
        req_hash = canonical_json_hash({"tool": request.tool_name, "args": request.arguments})
        if spec.idempotency_required:
            if not request.idempotency_key:
                _record_denied_operation(
                    db,
                    principal=principal,
                    request=request,
                    risk_tier=spec.risk_tier,
                    verification_strategy=spec.verification_strategy,
                    event_type="MCP_MISSING_IDEMPOTENCY_KEY",
                    reason="Write tool requires a non-empty Idempotency-Key.",
                    started=started,
                )
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Write tool calls require 'idempotency_key'.",
                )
            existing_op = (
                db.query(MCPOperationRecord)
                .filter(
                    MCPOperationRecord.tenant_id == principal.tenant_id,
                    MCPOperationRecord.tool_name == request.tool_name,
                    MCPOperationRecord.idempotency_key == request.idempotency_key,
                )
                .first()
            )
            if existing_op is not None:
                if existing_op.request_hash != req_hash:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Idempotency-Key reused with different tool arguments.",
                    )
                if existing_op.status == "OUTCOME_UNCERTAIN":
                    return self._reconcile_uncertain_operation(
                        db, existing_op=existing_op, spec=spec, validated_args=validated_args, started=started
                    )
                if existing_op.status in {"SUCCEEDED", "RECONCILED"}:
                    return MCPToolInvokeResponse(
                        operation_id=existing_op.operation_id,
                        tenant_id=existing_op.tenant_id,
                        case_id=existing_op.case_id,
                        workflow_id=existing_op.workflow_id,
                        agent_id=request.agent_id,
                        tool_name=existing_op.tool_name,
                        risk_tier=existing_op.risk_tier,  # type: ignore[arg-type]
                        status=existing_op.status,  # type: ignore[arg-type]
                        idempotent_replay=True,
                        verification_strategy=existing_op.verification_strategy,
                        latency_ms=max(1, int((time.perf_counter() - started) * 1000)),
                        data=dict(existing_op.redacted_output_json or {}),
                        created_at=existing_op.created_at,
                    )

        # Step 5: Deterministic policy authorization
        effective_tier = self._evaluate_deterministic_policy_gate(
            db, principal=principal, spec=spec, args=validated_args, request=request, started=started
        )

        # Step 6: Human approval & single-use bound credential validation if effective_tier == "T2"
        consumed_cred_id: str | None = None
        if effective_tier == "T2":
            consumed_cred_id = self._validate_and_consume_t2_approval(
                db, principal=principal, spec=spec, args=validated_args, request=request, started=started
            )

        # Step 7 (Remote uncertain simulation / chaos check before mutating DB or repeating non-idempotent write)
        now = utcnow()
        payment_chaos_timeout = (
            spec.tool_name == "payments_stage_refund_draft"
            and get_chaos_switchboard().is_active("payment_draft_timeout", tenant_id=principal.tenant_id)
        )
        if spec.is_write and (request.simulate_uncertain_remote_outcome or payment_chaos_timeout):
            op_id = f"MCPOP-{uuid.uuid4().hex[:10].upper()}"
            redacted_in = redact_tool_payload(request.arguments)
            uncertain_rec = MCPOperationRecord(
                operation_id=op_id,
                tenant_id=principal.tenant_id,
                case_id=request.case_id,
                workflow_id=request.workflow_id,
                agent_id=request.agent_id,
                actor_user_id=principal.user_id,
                actor_role=principal.role,
                tool_name=request.tool_name,
                risk_tier=effective_tier,
                policy_decision_id=request.policy_decision_id,
                approval_id=request.approval_id,
                idempotency_key=request.idempotency_key,
                request_hash=req_hash,
                redacted_input_json=redacted_in if isinstance(redacted_in, dict) else {"value": redacted_in},
                redacted_output_json={"outcome": "uncertain_remote_timeout"},
                status="OUTCOME_UNCERTAIN",
                verification_strategy=spec.verification_strategy,
                latency_ms=max(1, int((time.perf_counter() - started) * 1000)),
                error_detail="Remote provider timeout; write outcome uncertain — reconcile before retrying.",
                created_at=now,
                updated_at=now,
            )
            db.add(uncertain_rec)
            enqueue_recovery_job(
                db,
                tenant_id=principal.tenant_id,
                case_id=request.case_id,
                workflow_id=request.workflow_id,
                operation_id=op_id,
                job_type="RECONCILE_UNCERTAIN_OP",
                payload={"tool_name": spec.tool_name, "order_id": request.arguments.get("order_id")},
                last_error="Remote provider timeout during write",
            )
            emit_operational_alert(
                db,
                tenant_id=principal.tenant_id,
                severity="HIGH",
                component=f"mcp:{spec.domain}",
                alert_type="MCP_OUTCOME_UNCERTAIN",
                message=f"Uncertain remote write outcome on {spec.tool_name} ({op_id}); recovery job queued.",
                metadata={"operation_id": op_id, "case_id": request.case_id},
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Remote outcome uncertain (OUTCOME_UNCERTAIN); do not blindly repeat write — reconcile first.",
            )

        # Execute typed tool operation safely (bounded retries strictly for reads only; zero blind write retries!)
        try:
            raw_output, _rep = retry_with_exponential_backoff(
                lambda: self._execute_tool_impl(
                    db, principal=principal, spec=spec, args=validated_args, request=request
                ),
                service=spec.domain,
                idempotent=not spec.is_write,
                deadline_seconds=spec.timeout_seconds,
            )
        except (
            CircuitOpenError,
            ConcurrencyLimitError,
            DeadlineExceededError,
            TransientAdapterError,
        ) as exc:
            db.rollback()
            emit_operational_alert(
                db,
                tenant_id=principal.tenant_id,
                severity="HIGH",
                component=f"mcp:{spec.domain}",
                alert_type="MCP_ADAPTER_DEGRADED",
                message=f"Adapter/circuit resilience safeguard triggered on {spec.tool_name}: {exc}",
                metadata={"tool_name": spec.tool_name, "case_id": request.case_id},
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Upstream system temporarily unavailable for '{spec.tool_name}': {exc}",
            ) from exc
        except IntegrityError as exc:
            db.rollback()
            # Concurrent duplicate race hit database UNIQUE constraint -> return conflict/replay cleanly
            existing_race = (
                db.query(MCPOperationRecord)
                .filter(
                    MCPOperationRecord.tenant_id == principal.tenant_id,
                    MCPOperationRecord.tool_name == request.tool_name,
                    MCPOperationRecord.idempotency_key == request.idempotency_key,
                )
                .first()
            )
            if existing_race and existing_race.request_hash == req_hash:
                return MCPToolInvokeResponse(
                    operation_id=existing_race.operation_id,
                    tenant_id=existing_race.tenant_id,
                    case_id=existing_race.case_id,
                    workflow_id=existing_race.workflow_id,
                    agent_id=request.agent_id,
                    tool_name=existing_race.tool_name,
                    risk_tier=existing_race.risk_tier,  # type: ignore[arg-type]
                    status=existing_race.status,  # type: ignore[arg-type]
                    idempotent_replay=True,
                    verification_strategy=existing_race.verification_strategy,
                    latency_ms=max(1, int((time.perf_counter() - started) * 1000)),
                    data=dict(existing_race.redacted_output_json or {}),
                    created_at=existing_race.created_at,
                )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Database concurrency/uniqueness violation prevented duplicate business write: {exc.orig}",
            ) from exc

        latency_ms = max(1, int((time.perf_counter() - started) * 1000))
        op_id = f"MCPOP-{uuid.uuid4().hex[:10].upper()}"
        redacted_in = redact_tool_payload(request.arguments)
        redacted_out = redact_tool_payload(raw_output)

        op_rec = MCPOperationRecord(
            operation_id=op_id,
            tenant_id=principal.tenant_id,
            case_id=request.case_id,
            workflow_id=request.workflow_id,
            agent_id=request.agent_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            tool_name=request.tool_name,
            risk_tier=effective_tier,
            policy_decision_id=request.policy_decision_id,
            approval_id=request.approval_id,
            idempotency_key=request.idempotency_key,
            request_hash=req_hash,
            redacted_input_json=redacted_in if isinstance(redacted_in, dict) else {"value": redacted_in},
            redacted_output_json=redacted_out if isinstance(redacted_out, dict) else {"value": redacted_out},
            status="SUCCEEDED",
            verification_strategy=spec.verification_strategy,
            latency_ms=latency_ms,
            created_at=now,
            updated_at=now,
        )
        db.add(op_rec)
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="MCP_TOOL_INVOKED",
            resource_type="mcp_operation",
            resource_id=op_id,
            outcome="ALLOWED",
            metadata={
                "tool_name": request.tool_name,
                "agent_id": request.agent_id,
                "case_id": request.case_id,
                "workflow_id": request.workflow_id,
                "risk_tier": effective_tier,
                "credential_id": consumed_cred_id,
                "correlation_id": correlation_id_var.get("-"),
            },
        )
        logger.info(
            "MCP tool invocation succeeded",
            extra={
                "operation_id": op_id,
                "tool_name": request.tool_name,
                "agent_id": request.agent_id,
                "case_id": request.case_id,
                "workflow_id": request.workflow_id,
                "risk_tier": effective_tier,
                "correlation_id": correlation_id_var.get("-"),
                "input_summary": redacted_in,
            },
        )
        record_mcp_tool_metric(request.tool_name, effective_tier, "SUCCEEDED", float(latency_ms))
        db.commit()

        return MCPToolInvokeResponse(
            operation_id=op_id,
            tenant_id=principal.tenant_id,
            case_id=request.case_id,
            workflow_id=request.workflow_id,
            agent_id=request.agent_id,
            tool_name=request.tool_name,
            risk_tier=effective_tier,
            status="SUCCEEDED",
            idempotent_replay=False,
            verification_strategy=spec.verification_strategy,
            latency_ms=latency_ms,
            data=raw_output,
            created_at=now,
        )

    def _enforce_resource_scope(
        self,
        db: Session,
        *,
        principal: Principal,
        spec: MCPToolSpec,
        args: Any,
        request: MCPToolInvokeRequest,
        started: float,
    ) -> None:
        if principal.role != "customer" and not principal.user_id.startswith("quorum-autonomous-executor:"):
            return
        cid = principal.customer_id or "__none__"
        arg_cust = getattr(args, "customer_id", None)
        if arg_cust and arg_cust != cid:
            _record_denied_operation(
                db,
                principal=principal,
                request=request,
                risk_tier=spec.risk_tier,
                verification_strategy=spec.verification_strategy,
                event_type="MCP_SCOPE_DENIED",
                reason="Customer attempted cross-customer MCP access.",
                started=started,
            )
            raise HTTPException(status_code=403, detail="Cross-customer MCP access denied")
        arg_order = getattr(args, "order_id", None)
        if arg_order:
            oms = (
                db.query(SandboxOMSOrder)
                .filter(
                    SandboxOMSOrder.tenant_id == principal.tenant_id,
                    SandboxOMSOrder.order_id == arg_order,
                )
                .first()
            )
            if oms and oms.customer_id != cid:
                _record_denied_operation(
                    db,
                    principal=principal,
                    request=request,
                    risk_tier=spec.risk_tier,
                    verification_strategy=spec.verification_strategy,
                    event_type="MCP_SCOPE_DENIED",
                    reason="Customer attempted MCP access to another customer's order.",
                    started=started,
                )
                raise HTTPException(status_code=403, detail="Cannot access another customer's order")

    def _evaluate_deterministic_policy_gate(
        self,
        db: Session,
        *,
        principal: Principal,
        spec: MCPToolSpec,
        args: Any,
        request: MCPToolInvokeRequest,
        started: float,
    ) -> RiskTier:
        effective_tier: RiskTier = spec.risk_tier
        if not spec.is_write or not spec.policy_required:
            return effective_tier

        # If caller supplied policy_decision_id, validate ownership, expiry & non-DENY outcome
        if request.policy_decision_id:
            dec_rec = (
                db.query(PolicyDecisionRecord)
                .filter(
                    PolicyDecisionRecord.tenant_id == principal.tenant_id,
                    PolicyDecisionRecord.decision_id == request.policy_decision_id,
                )
                .first()
            )
            if dec_rec is None:
                _record_denied_operation(
                    db,
                    principal=principal,
                    request=request,
                    risk_tier="T2",
                    verification_strategy=spec.verification_strategy,
                    event_type="MCP_POLICY_DENIED",
                    reason="Referenced policy_decision_id not found in tenant.",
                    started=started,
                )
                raise HTTPException(status_code=403, detail="Policy decision not found")
            if _as_utc(dec_rec.expires_at) <= utcnow():
                raise HTTPException(status_code=409, detail="Referenced policy decision expired")
            if dec_rec.decision in {"DENY", "CLARIFICATION_REQUIRED"}:
                raise HTTPException(
                    status_code=403, detail=f"Policy decision blocked execution ({dec_rec.decision})"
                )
            effective_tier = dec_rec.risk_tier  # type: ignore[assignment]

        # Always re-verify live source facts deterministically for policy-controlled OMS/Payment actions
        order_id = getattr(args, "order_id", None)
        if order_id and spec.policy_action:
            oms = (
                db.query(SandboxOMSOrder)
                .filter(
                    SandboxOMSOrder.tenant_id == principal.tenant_id,
                    SandboxOMSOrder.order_id == order_id,
                )
                .first()
            )
            if oms is None:
                raise HTTPException(status_code=404, detail=f"Order {order_id} not found")
            intent_map = {
                "create_replacement_request": "damaged_item",
                "update_shipping_address": "address_change",
                "stage_refund_draft": "refund",
                "open_logistics_exception_handoff": "order_tracking",
                "open_ownership_review": "account_access",
            }
            shp = (
                db.query(SandboxCarrierShipment)
                .filter(
                    SandboxCarrierShipment.tenant_id == principal.tenant_id,
                    SandboxCarrierShipment.order_id == order_id,
                )
                .first()
            )
            days_since = max(0, (utcnow() - _as_utc(oms.delivered_at)).days) if oms.delivered_at else 0
            live_eval, _, _ = evaluate_policy_deterministic(
                tenant_id=principal.tenant_id,
                request=PolicyEvaluateRequest(
                    case_id=request.case_id,
                    intent_category=intent_map[spec.policy_action],
                    proposed_action=spec.policy_action,
                    action_parameters=request.arguments,
                    facts={
                        "order_id": order_id,
                        "customer_id": oms.customer_id,
                        "identity_verified": True,
                        "order_status": oms.order_status.lower(),
                        "shipment_status": shp.shipment_status.lower() if shp else "unknown",
                        "days_since_delivery": days_since,
                        "item_value_minor": oms.total_minor,
                        "amount_minor": getattr(args, "amount_minor", oms.total_minor),
                        "currency": oms.currency,
                        "evidence_status": "COMPLETE",
                    },
                ),
            )
            if live_eval.decision in {"DENY", "CLARIFICATION_REQUIRED"}:
                _record_denied_operation(
                    db,
                    principal=principal,
                    request=request,
                    risk_tier="T2",
                    verification_strategy=spec.verification_strategy,
                    event_type="MCP_POLICY_DENIED",
                    reason="; ".join(live_eval.reasons),
                    started=started,
                )
                raise HTTPException(
                    status_code=403,
                    detail=f"Deterministic policy denied '{request.tool_name}': {'; '.join(live_eval.reasons)}",
                )
            if live_eval.risk_tier == "T2":
                effective_tier = "T2"

        return effective_tier

    def _validate_and_consume_t2_approval(
        self,
        db: Session,
        *,
        principal: Principal,
        spec: MCPToolSpec,
        args: Any,
        request: MCPToolInvokeRequest,
        started: float,
    ) -> str:
        if not request.approval_id or not request.credential_token:
            _record_denied_operation(
                db,
                principal=principal,
                request=request,
                risk_tier="T2",
                verification_strategy=spec.verification_strategy,
                event_type="MCP_MISSING_T2_APPROVAL",
                reason="T2 consequential tool call requires approval_id and single-use credential_token.",
                started=started,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="T2 consequential tool requires valid approval_id and credential_token.",
            )

        req = (
            db.query(ApprovalRequestRecord)
            .filter(ApprovalRequestRecord.approval_id == request.approval_id)
            .first()
        )
        if req is None or req.tenant_id != principal.tenant_id:
            raise HTTPException(status_code=403, detail="Approval request not found in tenant")
        if req.status != "APPROVED":
            raise HTTPException(status_code=409, detail=f"Approval status is {req.status}, not APPROVED")
        now = utcnow()
        if _as_utc(req.expires_at) <= now:
            req.status = "EXPIRED"
            db.commit()
            raise HTTPException(status_code=409, detail="Approval request expired")

        import hashlib
        import hmac

        tok_hash = hashlib.sha256(request.credential_token.encode("utf-8")).hexdigest()
        cred = (
            db.query(ApprovalCredentialRecord).filter(ApprovalCredentialRecord.token_hash == tok_hash).first()
        )
        if cred is None or cred.tenant_id != principal.tenant_id or cred.approval_id != req.approval_id:
            raise HTTPException(status_code=403, detail="Invalid or cross-tenant approval credential")
        if cred.used:
            raise HTTPException(
                status_code=409, detail="Approval credential already consumed (replay blocked)"
            )
        if cred.revoked or _as_utc(cred.expires_at) <= now:
            raise HTTPException(status_code=409, detail="Approval credential revoked or expired")

        expected_hmac = _sign_credential_binding(
            credential_id=cred.credential_id,
            tenant_id=cred.tenant_id,
            approval_id=cred.approval_id,
            case_id=cred.case_id,
            proposed_action=cred.proposed_action,
            parameters_hash=cred.parameters_hash,
            amount_minor=cred.amount_minor,
            currency=cred.currency,
            policy_version=cred.policy_version,
            expires_at=cred.expires_at,
        )
        if not hmac.compare_digest(cred.binding_hmac, expected_hmac):
            raise HTTPException(status_code=403, detail="Approval credential HMAC mismatch")

        if cred.case_id != request.case_id or cred.proposed_action != spec.policy_action:
            raise HTTPException(status_code=403, detail="Credential bound to different case or action")

        arg_amount = getattr(args, "amount_minor", None)
        if arg_amount is not None and int(arg_amount) != cred.amount_minor:
            raise HTTPException(
                status_code=403,
                detail=f"Approved amount mismatch ({arg_amount} != {cred.amount_minor})",
            )

        # Pre-execution live re-evaluation against originating decision
        dec_record = (
            db.query(PolicyDecisionRecord).filter(PolicyDecisionRecord.decision_id == req.decision_id).first()
        )
        if dec_record is not None:
            still_valid, _live_dec, msg = _re_evaluate_live_source_state(db, req=req, dec_record=dec_record)
            if not still_valid:
                req.status = "INVALIDATED"
                cred.revoked = True
                db.commit()
                raise HTTPException(status_code=409, detail=f"Approval invalidated pre-execution: {msg}")

        consume_stmt = (
            update(ApprovalCredentialRecord)
            .where(
                ApprovalCredentialRecord.credential_id == cred.credential_id,
                ApprovalCredentialRecord.used.is_(False),
                ApprovalCredentialRecord.revoked.is_(False),
            )
            .values(used=True, used_at=now)
        )
        if getattr(db.execute(consume_stmt), "rowcount", 0) == 0:
            db.rollback()
            raise HTTPException(status_code=409, detail="Concurrent approval credential replay blocked")

        req.status = "EXECUTED"
        req.version += 1
        req.updated_at = now
        return cred.credential_id

    def _reconcile_uncertain_operation(
        self,
        db: Session,
        *,
        existing_op: MCPOperationRecord,
        spec: MCPToolSpec,
        validated_args: Any,
        started: float,
    ) -> MCPToolInvokeResponse:
        """
        Never blindly repeat a non-idempotent write when prior outcome was uncertain;
        reconcile via read-back against source state first.
        """
        reconciled_data: dict[str, Any] | None = None
        if spec.tool_name == "oms_create_replacement_request":
            rep = (
                db.query(SandboxOMSReplacement)
                .filter(
                    SandboxOMSReplacement.tenant_id == existing_op.tenant_id,
                    SandboxOMSReplacement.order_id == validated_args.order_id,
                    SandboxOMSReplacement.sku == validated_args.sku,
                )
                .first()
            )
            if rep:
                reconciled_data = {
                    "replacement_id": rep.replacement_id,
                    "status": rep.status,
                    "reconciled": True,
                }
        elif spec.tool_name == "payments_stage_refund_draft":
            draft = (
                db.query(SandboxPaymentRefundDraft)
                .filter(
                    SandboxPaymentRefundDraft.tenant_id == existing_op.tenant_id,
                    SandboxPaymentRefundDraft.order_id == validated_args.order_id,
                )
                .first()
            )
            if draft:
                reconciled_data = {
                    "refund_id": draft.refund_id,
                    "status": draft.status,
                    "reconciled": True,
                }

        if reconciled_data is not None:
            existing_op.status = "RECONCILED"
            existing_op.redacted_output_json = reconciled_data
            existing_op.updated_at = utcnow()
            db.commit()
            return MCPToolInvokeResponse(
                operation_id=existing_op.operation_id,
                tenant_id=existing_op.tenant_id,
                case_id=existing_op.case_id,
                workflow_id=existing_op.workflow_id,
                agent_id=existing_op.agent_id,  # type: ignore[arg-type]
                tool_name=existing_op.tool_name,
                risk_tier=existing_op.risk_tier,  # type: ignore[arg-type]
                status="RECONCILED",
                idempotent_replay=True,
                verification_strategy=existing_op.verification_strategy,
                latency_ms=max(1, int((time.perf_counter() - started) * 1000)),
                data=reconciled_data,
                created_at=existing_op.created_at,
            )

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Operation {existing_op.operation_id} is OUTCOME_UNCERTAIN and no matching persisted "
                "record was found during read-back reconciliation; mint a fresh operation key after manual check."
            ),
        )

    def _execute_tool_impl(
        self,
        db: Session,
        *,
        principal: Principal,
        spec: MCPToolSpec,
        args: Any,
        request: MCPToolInvokeRequest,
    ) -> dict[str, Any]:
        tid = principal.tenant_id
        now = utcnow()
        enforce_connector_capabilities_for_tool(
            db,
            tenant_id=tid,
            tool_name=spec.tool_name,
            is_write=spec.risk_tier != "T0",
        )
        ext_res = try_execute_external_mcp_tool(
            db,
            principal=principal,
            tool_name=spec.tool_name,
            args=args,
            idempotency_key=request.idempotency_key or "",
            ticket_id=getattr(args, "ticket_id", None),
        )
        if ext_res is not None:
            return ext_res

        if isinstance(args, CRMCustomerLookupArgs):
            q = db.query(SandboxCRMCustomer).filter(SandboxCRMCustomer.tenant_id == tid)
            if args.customer_id:
                q = q.filter(SandboxCRMCustomer.customer_id == args.customer_id)
            elif args.email:
                q = q.filter(SandboxCRMCustomer.email == args.email.lower())
            elif args.phone:
                q = q.filter(SandboxCRMCustomer.phone == args.phone)
            cust = q.first()
            if cust is None:
                raise HTTPException(status_code=404, detail="Customer not found")
            if "crm:read_full" in principal.permissions or principal.role == "customer":
                return {
                    "customer_id": cust.customer_id,
                    "full_name": cust.full_name,
                    "email": cust.email,
                    "phone": cust.phone,
                    "account_status": cust.account_status,
                    "tier": cust.tier,
                }
            return MinimalCustomerView(
                customer_id=cust.customer_id,
                tenant_id=cust.tenant_id,
                account_status=cust.account_status,
                tier=cust.tier,
                email_masked=mask_email(cust.email),
                phone_masked=mask_phone(cust.phone),
                email_verified=bool((cust.verified_contacts or {}).get("email", True)),
                phone_verified=bool((cust.verified_contacts or {}).get("phone", True)),
            ).model_dump()

        if isinstance(args, OMSOrderLookupArgs):
            oms = (
                db.query(SandboxOMSOrder)
                .filter(SandboxOMSOrder.tenant_id == tid, SandboxOMSOrder.order_id == args.order_id)
                .first()
            )
            if oms is None:
                raise HTTPException(status_code=404, detail="Order not found")
            items = (
                db.query(SandboxOMSOrderItem)
                .filter(
                    SandboxOMSOrderItem.tenant_id == tid,
                    SandboxOMSOrderItem.order_id == oms.order_id,
                )
                .all()
            )
            return {
                "order_id": oms.order_id,
                "customer_id": oms.customer_id,
                "order_status": oms.order_status,
                "total_minor": oms.total_minor,
                "currency": oms.currency,
                "version": oms.version,
                "items": [{"sku": i.sku, "quantity": i.quantity} for i in items],
            }

        if isinstance(args, BillingInvoiceLookupArgs):
            inv = (
                db.query(SandboxBillingInvoice)
                .filter(
                    SandboxBillingInvoice.tenant_id == tid,
                    SandboxBillingInvoice.order_id == args.order_id,
                )
                .first()
            )
            if inv is None:
                raise HTTPException(status_code=404, detail="Invoice not found")
            return {
                "invoice_id": inv.invoice_id,
                "order_id": inv.order_id,
                "amount_minor": inv.amount_minor,
                "currency": inv.currency,
                "payment_status": inv.payment_status,
            }

        if isinstance(args, CarrierTrackingLookupArgs):
            q_ship = db.query(SandboxCarrierShipment).filter(SandboxCarrierShipment.tenant_id == tid)
            if args.tracking_id:
                q_ship = q_ship.filter(SandboxCarrierShipment.tracking_id == args.tracking_id)
            elif args.order_id:
                q_ship = q_ship.filter(SandboxCarrierShipment.order_id == args.order_id)
            shp = q_ship.first()
            if shp is None:
                raise HTTPException(status_code=404, detail="Shipment not found")
            ev_count = (
                db.query(SandboxCarrierEvent)
                .filter(
                    SandboxCarrierEvent.tenant_id == tid,
                    SandboxCarrierEvent.tracking_id == shp.tracking_id,
                )
                .count()
            )
            return {
                "tracking_id": shp.tracking_id,
                "order_id": shp.order_id,
                "shipment_status": shp.shipment_status,
                "last_scan_location": shp.last_scan_location,
                "exception_code": shp.exception_code,
                "event_count": ev_count,
            }

        if isinstance(args, CarrierOpenInvestigationArgs):
            q_ship = db.query(SandboxCarrierShipment).filter(
                SandboxCarrierShipment.tenant_id == tid,
                SandboxCarrierShipment.order_id == args.order_id,
            )
            if args.tracking_id:
                q_ship = q_ship.filter(SandboxCarrierShipment.tracking_id == args.tracking_id)
            shp = q_ship.first()
            if shp is None:
                raise HTTPException(status_code=404, detail="Shipment not found for investigation")
            ev_id = f"CAR-INV-{uuid.uuid4().hex[:8].upper()}"
            db.add(
                SandboxCarrierEvent(
                    event_id=ev_id,
                    tenant_id=tid,
                    tracking_id=shp.tracking_id,
                    status="EXCEPTION",
                    location=shp.last_scan_location,
                    description=f"Logistics Ops investigation opened ({args.ticket_id}): {args.reason}",
                    occurred_at=now,
                )
            )
            shp.exception_code = "INVESTIGATION_OPEN"
            shp.version += 1
            shp.updated_at = now
            db.flush()
            return {
                "investigation_event_id": ev_id,
                "tracking_id": shp.tracking_id,
                "order_id": shp.order_id,
                "exception_code": shp.exception_code,
                "status": "INVESTIGATION_OPEN",
            }

        if isinstance(args, CRMAccountUpdateArgs):
            cust = (
                db.query(SandboxCRMCustomer)
                .filter(
                    SandboxCRMCustomer.tenant_id == tid,
                    SandboxCRMCustomer.customer_id == args.customer_id,
                )
                .first()
            )
            if cust is None:
                raise HTTPException(status_code=404, detail="Customer not found")
            prev_status = cust.account_status
            refs = dict(cust.identity_refs or {})
            if args.operation == "unlock_account":
                cust.account_status = "ACTIVE"
                refs["last_authorized_unlock_ticket"] = args.ticket_id
            elif args.operation == "verify_recovery_contact":
                vc = dict(cust.verified_contacts or {})
                vc["recovery_channel_verified"] = True
                cust.verified_contacts = vc
                refs["last_recovery_ticket"] = args.ticket_id
            else:
                refs["ownership_review_ticket"] = args.ticket_id
                refs["ownership_review_status"] = "STAGED_FOR_ADMIN_SIGNOFF"
            cust.identity_refs = refs
            cust.version += 1
            cust.updated_at = now
            db.flush()
            return {
                "customer_id": cust.customer_id,
                "operation": args.operation,
                "previous_account_status": prev_status,
                "account_status": cust.account_status,
                "secrets_exposed": False,
                "version": cust.version,
            }

        if isinstance(args, KBHybridSearchArgs):
            res = hybrid_kb_search(
                db,
                tenant_id=tid,
                role=principal.role,
                query=args.query,
                top_k=args.top_k,
                clause_id=args.clause_id,
            )
            return res.model_dump(mode="json")

        if isinstance(args, TicketingHistoryLookupArgs):
            q_tkt = db.query(SandboxTicket).filter(SandboxTicket.tenant_id == tid)
            if principal.role == "customer":
                q_tkt = q_tkt.filter(SandboxTicket.customer_id == (principal.customer_id or "__none__"))
            if args.ticket_id:
                q_tkt = q_tkt.filter(SandboxTicket.ticket_id == args.ticket_id)
            elif args.order_id:
                q_tkt = q_tkt.filter(SandboxTicket.order_id == args.order_id)
            elif args.customer_id:
                q_tkt = q_tkt.filter(SandboxTicket.customer_id == args.customer_id)
            tkts = q_tkt.limit(10).all()
            out_tkts = []
            for t in tkts:
                msg_count = (
                    db.query(SandboxTicketMessage)
                    .filter(
                        SandboxTicketMessage.tenant_id == tid, SandboxTicketMessage.ticket_id == t.ticket_id
                    )
                    .count()
                )
                out_tkts.append(
                    {
                        "ticket_id": t.ticket_id,
                        "status": t.status,
                        "priority": t.priority,
                        "version": t.version,
                        "message_count": msg_count,
                    }
                )
            return {"tickets": out_tkts}

        if isinstance(args, TicketingUpdateArgs):
            tkt = (
                db.query(SandboxTicket)
                .filter(SandboxTicket.tenant_id == tid, SandboxTicket.ticket_id == args.ticket_id)
                .first()
            )
            if tkt is None:
                raise HTTPException(status_code=404, detail="Ticket not found")
            stmt = (
                update(SandboxTicket)
                .where(
                    SandboxTicket.tenant_id == tid,
                    SandboxTicket.ticket_id == args.ticket_id,
                    SandboxTicket.version == args.expected_version,
                )
                .values(status=args.to_status, version=args.expected_version + 1, updated_at=now)
            )
            if getattr(db.execute(stmt), "rowcount", 0) == 0:
                raise HTTPException(status_code=409, detail="Optimistic concurrency version conflict")
            db.add(
                SandboxTicketStatusHistory(
                    history_id=f"HST-MCP-{uuid.uuid4().hex[:8].upper()}",
                    tenant_id=tid,
                    ticket_id=tkt.ticket_id,
                    from_status=tkt.status,
                    to_status=args.to_status,
                    actor=f"mcp:{request.agent_id}",
                    reason=args.reason,
                    changed_at=now,
                )
            )
            return {
                "ticket_id": args.ticket_id,
                "status": args.to_status,
                "version": args.expected_version + 1,
            }

        if isinstance(args, OMSCreateReplacementArgs):
            oms_inv = (
                db.query(SandboxOMSInventory)
                .filter(SandboxOMSInventory.tenant_id == tid, SandboxOMSInventory.sku == args.sku)
                .first()
            )
            if oms_inv is None or oms_inv.stock_on_hand < args.quantity:
                raise HTTPException(status_code=409, detail="Insufficient inventory for replacement")
            rep_id = f"REP-MCP-{uuid.uuid4().hex[:8].upper()}"
            trk_id = f"TRK-MCP-{uuid.uuid4().hex[:8].upper()}"
            db.add(
                SandboxOMSReplacement(
                    replacement_id=rep_id,
                    tenant_id=tid,
                    order_id=args.order_id,
                    ticket_id=args.ticket_id,
                    customer_id=args.customer_id,
                    sku=args.sku,
                    quantity=args.quantity,
                    reason=args.reason,
                    status="CREATED",
                    tracking_id=trk_id,
                    idempotency_key=f"mcp:{request.idempotency_key}",
                    version=1,
                    created_at=now,
                    updated_at=now,
                )
            )
            db.flush()
            return {"replacement_id": rep_id, "tracking_id": trk_id, "status": "CREATED"}

        if isinstance(args, OMSCancelReplacementArgs):
            rep = (
                db.query(SandboxOMSReplacement)
                .filter(
                    SandboxOMSReplacement.tenant_id == tid,
                    SandboxOMSReplacement.replacement_id == args.replacement_id,
                )
                .first()
            )
            if rep is None:
                raise HTTPException(status_code=404, detail="Replacement not found")
            if rep.status != "CREATED":
                raise HTTPException(
                    status_code=409, detail=f"Cannot cancel replacement in status {rep.status}"
                )
            rep.status = "CANCELLED"
            rep.version += 1
            rep.updated_at = now
            return {"replacement_id": rep.replacement_id, "status": "CANCELLED"}

        if isinstance(args, OMSUpdateAddressArgs):
            oms = (
                db.query(SandboxOMSOrder)
                .filter(SandboxOMSOrder.tenant_id == tid, SandboxOMSOrder.order_id == args.order_id)
                .first()
            )
            if oms is None:
                raise HTTPException(status_code=404, detail="Order not found")
            stmt = (
                update(SandboxOMSOrder)
                .where(
                    SandboxOMSOrder.tenant_id == tid,
                    SandboxOMSOrder.order_id == args.order_id,
                    SandboxOMSOrder.version == args.expected_version,
                )
                .values(
                    shipping_address=args.new_shipping_address,
                    version=args.expected_version + 1,
                    updated_at=now,
                )
            )
            if getattr(db.execute(stmt), "rowcount", 0) == 0:
                raise HTTPException(status_code=409, detail="Stale order version")
            return {
                "order_id": args.order_id,
                "version": args.expected_version + 1,
                "address_updated": True,
            }

        if isinstance(args, PaymentsStageRefundDraftArgs):
            oms = (
                db.query(SandboxOMSOrder)
                .filter(SandboxOMSOrder.tenant_id == tid, SandboxOMSOrder.order_id == args.order_id)
                .first()
            )
            inv = (
                db.query(SandboxBillingInvoice)
                .filter(
                    SandboxBillingInvoice.tenant_id == tid, SandboxBillingInvoice.order_id == args.order_id
                )
                .first()
            )
            if oms is None or inv is None:
                raise HTTPException(status_code=404, detail="Order or invoice not found")
            sb_tkt = (
                db.query(SandboxTicket)
                .filter(SandboxTicket.tenant_id == tid, SandboxTicket.ticket_id == args.ticket_id)
                .first()
            )
            if sb_tkt is None:
                sb_tkt = (
                    db.query(SandboxTicket)
                    .filter(SandboxTicket.tenant_id == tid, SandboxTicket.order_id == args.order_id)
                    .first()
                )
            if sb_tkt is None:
                sb_tkt = SandboxTicket(
                    ticket_id=args.ticket_id,
                    tenant_id=tid,
                    customer_id=oms.customer_id,
                    order_id=args.order_id,
                    channel="web_form",
                    subject=f"Refund draft tracking for {args.order_id}",
                    status="AWAITING_APPROVAL",
                    priority="P2",
                    sla_deadline=now,
                )
                db.add(sb_tkt)
                db.flush()
            draft_id = f"RFD-MCP-{uuid.uuid4().hex[:8].upper()}"
            db.add(
                SandboxPaymentRefundDraft(
                    refund_id=draft_id,
                    tenant_id=tid,
                    invoice_id=inv.invoice_id,
                    order_id=args.order_id,
                    ticket_id=sb_tkt.ticket_id,
                    customer_id=oms.customer_id,
                    amount_minor=args.amount_minor,
                    currency=args.currency.upper(),
                    eligibility_ref=f"MCP-{request.approval_id or 'POL'}",
                    reason=args.reason,
                    status="DRAFT",
                    requires_second_approver=args.amount_minor > 1000000,
                    approver_1=None,
                    approver_2=None,
                    idempotency_key=f"mcp:{request.idempotency_key}",
                    version=1,
                    created_at=now,
                    updated_at=now,
                )
            )
            db.flush()
            return {"refund_id": draft_id, "status": "DRAFT", "funds_released": False}

        if isinstance(args, PaymentsRefundStatusLookupArgs):
            q_rfd = db.query(SandboxPaymentRefundDraft).filter(SandboxPaymentRefundDraft.tenant_id == tid)
            if args.refund_id:
                q_rfd = q_rfd.filter(SandboxPaymentRefundDraft.refund_id == args.refund_id)
            elif args.order_id:
                q_rfd = q_rfd.filter(SandboxPaymentRefundDraft.order_id == args.order_id)
            draft = q_rfd.first()
            if draft is None:
                raise HTTPException(status_code=404, detail="Refund draft not found")
            return {
                "refund_id": draft.refund_id,
                "order_id": draft.order_id,
                "amount_minor": draft.amount_minor,
                "currency": draft.currency,
                "status": draft.status,
                "funds_released": False,
            }

        raise HTTPException(status_code=500, detail=f"Unhandled MCP tool schema {spec.tool_name}")


_gateway_singleton = MCPToolGateway()


def get_mcp_gateway() -> MCPToolGateway:
    return _gateway_singleton


def to_operation_out(row: MCPOperationRecord) -> MCPOperationRecordOut:
    return MCPOperationRecordOut(
        operation_id=row.operation_id,
        tenant_id=row.tenant_id,
        case_id=row.case_id,
        workflow_id=row.workflow_id,
        agent_id=row.agent_id,
        actor_user_id=row.actor_user_id,
        actor_role=row.actor_role,
        tool_name=row.tool_name,
        risk_tier=row.risk_tier,  # type: ignore[arg-type]
        policy_decision_id=row.policy_decision_id,
        approval_id=row.approval_id,
        idempotency_key=row.idempotency_key,
        redacted_input=dict(row.redacted_input_json or {}),
        redacted_output=dict(row.redacted_output_json) if row.redacted_output_json else None,
        status=row.status,  # type: ignore[arg-type]
        verification_strategy=row.verification_strategy,
        latency_ms=row.latency_ms,
        error_detail=row.error_detail,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
