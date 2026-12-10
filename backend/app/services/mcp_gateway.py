from __future__ import annotations

import time
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer as _MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as _MCPServer
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.models import IdempotencyRecord
from app.guardrails.schemas import PermissionTier
from app.rag.hybrid import get_kb_retriever
from app.services.audit import append_audit_entry
from app.services.enterprise import ServiceTimeoutError, ServiceUnavailableError, enterprise_services
from app.services.metrics import TOOL_CALLS_TOTAL, TOOL_LATENCY_MS, UNAUTHORISED_T2_BLOCKED
from app.services.tokens import verify_and_consume_approval_token

# Real MCP server specification (revision 2025-11-25 aligned)
quorum_mcp_server = _MCPServer("Quorum Enterprise Tools")


class ToolPermissionError(PermissionError):
    """Raised when an agent attempts an unallowed tool or missing/invalid T2 token."""


# Per-agent MCP tool allow-lists (OWASP ASI02, ASI03, ASI04)
AGENT_TOOL_ALLOWLISTS: dict[str, set[str]] = {
    "retrieval": {
        "crm_get_customer",
        "oms_get_order",
        "billing_get_invoice",
        "carrier_get_tracking",
        "ticketing_get_history",
        "kb_hybrid_search",
    },
    "executor": {
        "ticketing_update_ticket",
        "oms_update_shipping_address",
        "oms_create_replacement_request",
        "payments_stage_refund_draft",
        "ticketing_open_department_handoff",
    },
    "verifier": {
        "oms_get_order",
        "oms_get_replacement_by_ticket",
        "payments_get_refund_by_ticket",
        "ticketing_get_handoff_by_ticket",
        "ticketing_get_history",
    },
}

TOOL_TIERS: dict[str, PermissionTier] = {
    "crm_get_customer": "T0",
    "oms_get_order": "T0",
    "billing_get_invoice": "T0",
    "carrier_get_tracking": "T0",
    "ticketing_get_history": "T0",
    "kb_hybrid_search": "T0",
    "oms_get_replacement_by_ticket": "T0",
    "payments_get_refund_by_ticket": "T0",
    "ticketing_get_handoff_by_ticket": "T0",
    "ticketing_update_ticket": "T1",
    "oms_update_shipping_address": "T1",
    "oms_create_replacement_request": "T1",  # T2 when high-value or degraded
    "ticketing_open_department_handoff": "T1",
    "payments_stage_refund_draft": "T2",  # Always T2; release_refund does NOT exist!
}


# Strict Pydantic argument schemas for MCP tools
class CustomerReadArgs(BaseModel):
    customer_id: str | None = None
    email: str | None = None
    phone: str | None = None


class OrderReadArgs(BaseModel):
    order_id: str = Field(..., min_length=2, max_length=32)


class TicketReadArgs(BaseModel):
    customer_id: str | None = None
    ticket_id: str | None = None


class KBSearchArgs(BaseModel):
    query: str = Field(..., min_length=2, max_length=500)
    top_k: int = Field(default=3, ge=1, le=10)


class UpdateTicketArgs(BaseModel):
    ticket_id: str
    status: str | None = None
    priority: str | None = None
    intent_category: str | None = None
    assigned_team: str | None = None


class UpdateAddressArgs(BaseModel):
    order_id: str
    new_address: str = Field(..., min_length=5, max_length=400)


class CreateReplacementArgs(BaseModel):
    ticket_id: str
    order_id: str
    customer_id: str
    sku: str
    reason: str = Field(..., min_length=3, max_length=500)


class StageRefundArgs(BaseModel):
    ticket_id: str
    order_id: str
    customer_id: str
    amount: float = Field(..., gt=0)
    reason: str = Field(..., min_length=3, max_length=500)
    approver_1: str
    approver_2: str | None = None
    requires_second_approver: bool = False


class OpenHandoffArgs(BaseModel):
    ticket_id: str
    department: str
    sla_hours: int = Field(..., ge=1, le=168)
    summary: str = Field(..., min_length=3, max_length=1000)
    evidence_pack: dict[str, Any] = Field(default_factory=dict)


class MCPToolGateway:
    """
    Deterministic MCP Tool Gateway:
    - Per-agent allow-lists (no agent has release_refund or code execution)
    - Pydantic schema validation on every call
    - Idempotency key deduplication on every write
    - Single-use T2 approval token verification in the tool layer
    - Bounded retries (max 3) with exponential backoff on transient timeouts
    - Full audit-chain logging + Prometheus telemetry
    """

    def invoke(
        self,
        db: Session,
        *,
        agent: str,
        case_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        idempotency_key: str | None = None,
        require_t2_token: bool = False,
        approval_token: str | None = None,
        token_amount: float = 0.0,
        policy_action_name: str | None = None,
        max_retries: int = 3,
    ) -> dict[str, Any]:
        started = time.perf_counter()

        # 1. Per-agent allow-list enforcement
        allowed = AGENT_TOOL_ALLOWLISTS.get(agent, set())
        if tool_name not in allowed:
            TOOL_CALLS_TOTAL.labels(tool_name=tool_name, status="forbidden").inc()
            append_audit_entry(
                db,
                case_id=case_id,
                entry_type="SECURITY_EVENT",
                payload={"event": "tool_allowlist_violation", "agent": agent, "tool_name": tool_name},
            )
            raise ToolPermissionError(f"Agent '{agent}' is not allow-listed to call '{tool_name}'.")

        tier = TOOL_TIERS.get(tool_name, "T2")
        is_write = tier in ("T1", "T2")

        # 2. Idempotency check on writes
        if is_write:
            if not idempotency_key:
                raise ValueError(f"Write tool '{tool_name}' requires an idempotency_key.")
            cached = db.query(IdempotencyRecord).filter(IdempotencyRecord.idempotency_key == idempotency_key).first()
            if cached:
                latency_ms = round((time.perf_counter() - started) * 1000, 2)
                return {
                    "ok": True,
                    "tool_name": tool_name,
                    "tier": tier,
                    "idempotent_replay": True,
                    "latency_ms": latency_ms,
                    "data": cached.response_json,
                }

        # 3. T2 single-use token enforcement in the tool layer (never in prompt)
        token_meta: dict[str, Any] | None = None
        if tier == "T2" or require_t2_token:
            action_for_token = policy_action_name or (
                "stage_refund_draft"
                if tool_name == "payments_stage_refund_draft"
                else "create_replacement_request"
                if tool_name == "oms_create_replacement_request"
                else tool_name
            )
            ok, msg, token_meta = verify_and_consume_approval_token(
                db,
                raw_token=approval_token,
                case_id=case_id,
                action=action_for_token,
                amount=token_amount,
            )
            if not ok:
                UNAUTHORISED_T2_BLOCKED.inc()
                TOOL_CALLS_TOTAL.labels(tool_name=tool_name, status="token_rejected").inc()
                append_audit_entry(
                    db,
                    case_id=case_id,
                    entry_type="SECURITY_EVENT",
                    payload={
                        "event": "unauthorised_t2_blocked",
                        "agent": agent,
                        "tool_name": tool_name,
                        "reason": msg,
                    },
                )
                raise ToolPermissionError(msg)

        # 4. Validate arguments & execute with bounded retries (max 3)
        attempt = 0
        last_exc: Exception | None = None
        result_data: Any = None
        while attempt < max_retries:
            attempt += 1
            try:
                result_data = self._dispatch(db, tool_name=tool_name, arguments=arguments, idempotency_key=idempotency_key)
                last_exc = None
                break
            except ServiceTimeoutError as exc:
                last_exc = exc
                time.sleep(min(0.05 * (2 ** (attempt - 1)), 0.25))
            except ServiceUnavailableError:
                raise

        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        TOOL_LATENCY_MS.labels(tool_name=tool_name).observe(latency_ms)

        if last_exc is not None:
            TOOL_CALLS_TOTAL.labels(tool_name=tool_name, status="error").inc()
            raise last_exc

        if is_write and idempotency_key:
            db.add(
                IdempotencyRecord(
                    idempotency_key=idempotency_key,
                    tool_name=tool_name,
                    case_id=case_id,
                    response_json=result_data if isinstance(result_data, dict) else {"value": result_data},
                )
            )
            db.flush()

        TOOL_CALLS_TOTAL.labels(tool_name=tool_name, status="ok").inc()
        append_audit_entry(
            db,
            case_id=case_id,
            entry_type="TOOL_CALL",
            payload={
                "agent": agent,
                "tool_name": tool_name,
                "tier": "T2" if require_t2_token else tier,
                "idempotency_key": idempotency_key,
                "token_meta": token_meta,
                "attempts": attempt,
                "latency_ms": latency_ms,
                "status": "ok",
            },
        )
        return {
            "ok": True,
            "tool_name": tool_name,
            "tier": "T2" if require_t2_token else tier,
            "attempts": attempt,
            "latency_ms": latency_ms,
            "idempotency_key": idempotency_key,
            "token_meta": token_meta,
            "data": result_data,
        }

    def _dispatch(
        self,
        db: Session,
        *,
        tool_name: str,
        arguments: dict[str, Any],
        idempotency_key: str | None,
    ) -> Any:
        if tool_name == "crm_get_customer":
            args = CustomerReadArgs.model_validate(arguments)
            return enterprise_services.crm_get_customer(db, customer_id=args.customer_id, email=args.email, phone=args.phone)
        if tool_name == "oms_get_order":
            args = OrderReadArgs.model_validate(arguments)
            return enterprise_services.oms_get_order(db, order_id=args.order_id)
        if tool_name == "billing_get_invoice":
            args = OrderReadArgs.model_validate(arguments)
            return enterprise_services.billing_get_invoice(db, order_id=args.order_id)
        if tool_name == "carrier_get_tracking":
            args = OrderReadArgs.model_validate(arguments)
            return enterprise_services.carrier_get_tracking(db, order_id=args.order_id)
        if tool_name == "ticketing_get_history":
            args = TicketReadArgs.model_validate(arguments)
            return enterprise_services.ticketing_get_customer_history(db, customer_id=args.customer_id or "")
        if tool_name == "kb_hybrid_search":
            args = KBSearchArgs.model_validate(arguments)
            return get_kb_retriever().search(args.query, top_k=args.top_k)
        if tool_name == "oms_get_replacement_by_ticket":
            args = TicketReadArgs.model_validate(arguments)
            return enterprise_services.oms_get_replacement_by_ticket(db, ticket_id=args.ticket_id or "")
        if tool_name == "payments_get_refund_by_ticket":
            args = TicketReadArgs.model_validate(arguments)
            return enterprise_services.payments_get_refund_by_ticket(db, ticket_id=args.ticket_id or "")
        if tool_name == "ticketing_get_handoff_by_ticket":
            args = TicketReadArgs.model_validate(arguments)
            return enterprise_services.ticketing_get_handoff_by_ticket(db, ticket_id=args.ticket_id or "")
        if tool_name == "ticketing_update_ticket":
            args = UpdateTicketArgs.model_validate(arguments)
            return enterprise_services.ticketing_update_ticket(
                db,
                ticket_id=args.ticket_id,
                status=args.status,
                priority=args.priority,
                intent_category=args.intent_category,
                assigned_team=args.assigned_team,
            )
        if tool_name == "oms_update_shipping_address":
            args = UpdateAddressArgs.model_validate(arguments)
            return enterprise_services.oms_update_shipping_address(
                db, order_id=args.order_id, new_address=args.new_address
            )
        if tool_name == "oms_create_replacement_request":
            args = CreateReplacementArgs.model_validate(arguments)
            return enterprise_services.oms_create_replacement_request(
                db,
                ticket_id=args.ticket_id,
                order_id=args.order_id,
                customer_id=args.customer_id,
                sku=args.sku,
                reason=args.reason,
                idempotency_key=idempotency_key or "",
            )
        if tool_name == "payments_stage_refund_draft":
            args = StageRefundArgs.model_validate(arguments)
            return enterprise_services.payments_stage_refund_draft(
                db,
                ticket_id=args.ticket_id,
                order_id=args.order_id,
                customer_id=args.customer_id,
                amount=args.amount,
                reason=args.reason,
                approver_1=args.approver_1,
                approver_2=args.approver_2,
                requires_second_approver=args.requires_second_approver,
                idempotency_key=idempotency_key or "",
            )
        if tool_name == "ticketing_open_department_handoff":
            args = OpenHandoffArgs.model_validate(arguments)
            return enterprise_services.ticketing_open_department_handoff(
                db,
                ticket_id=args.ticket_id,
                department=args.department,
                sla_hours=args.sla_hours,
                summary=args.summary,
                evidence_pack=args.evidence_pack,
                idempotency_key=idempotency_key or "",
            )
        raise ValueError(f"Unknown MCP tool: {tool_name}")


mcp_gateway = MCPToolGateway()


# Expose FastMCP-registered read tools so the MCP server protocol can also be queried directly over stdio/HTTP
@quorum_mcp_server.tool()
def kb_search(query: str, top_k: int = 3) -> list[dict[str, Any]]:
    """Search Quorum Policy KB, FAQs, and Product Docs with citable clause IDs."""
    return get_kb_retriever().search(query, top_k=top_k)
