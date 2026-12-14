from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel
from quorum_contracts import (
    AgentIdentity,
    BillingInvoiceLookupArgs,
    CarrierOpenInvestigationArgs,
    CarrierTrackingLookupArgs,
    CRMAccountUpdateArgs,
    CRMCustomerLookupArgs,
    KBHybridSearchArgs,
    MCPToolDefinitionOut,
    OMSCancelReplacementArgs,
    OMSCreateReplacementArgs,
    OMSOrderLookupArgs,
    OMSUpdateAddressArgs,
    PaymentsRefundStatusLookupArgs,
    PaymentsStageRefundDraftArgs,
    RiskTier,
    TicketingHistoryLookupArgs,
    TicketingUpdateArgs,
)

# Official MCP SDK (2.3.0 / 2026-07-28 revision) server exposing Quorum enterprise tool definitions.
# Note: Execution through the standalone MCP server validates tool names and schemas, while
# stateful enterprise mutations route through MCPToolGateway with full 7-step authorization.
quorum_mcp_server = MCPServer("Quorum Enterprise Tools")

FORBIDDEN_TOOL_NAMES = frozenset(
    {
        "release_refund",
        "payments_release_refund",
        "disburse_funds",
        "execute_sql",
        "run_sql",
        "run_shell",
        "shell_exec",
        "exec_command",
        "http_request",
        "unrestricted_http",
    }
)


@dataclass(frozen=True)
class MCPToolSpec:
    tool_name: str
    domain: Literal["crm", "oms", "billing", "carrier", "knowledge", "ticketing", "payments"]
    description: str
    args_schema: type[BaseModel]
    permitted_agents: frozenset[AgentIdentity]
    required_permissions: tuple[str, ...]
    risk_tier: RiskTier
    timeout_seconds: float
    is_write: bool
    idempotency_required: bool
    policy_required: bool
    policy_action: str | None
    verification_strategy: str
    supports_remote_reconciliation: bool


TOOL_CATALOG: dict[str, MCPToolSpec] = {
    "crm_get_customer": MCPToolSpec(
        tool_name="crm_get_customer",
        domain="crm",
        description="Scoped customer lookup (masks PII when unverified or caller lacks crm:read_full).",
        args_schema=CRMCustomerLookupArgs,
        permitted_agents=frozenset({"intake", "retrieval", "verifier", "communicator"}),
        required_permissions=("crm:read_full", "crm:read_minimal", "crm:read_own"),
        risk_tier="T0",
        timeout_seconds=5.0,
        is_write=False,
        idempotency_required=False,
        policy_required=False,
        policy_action=None,
        verification_strategy="read_only_crm_scope",
        supports_remote_reconciliation=False,
    ),
    "oms_get_order": MCPToolSpec(
        tool_name="oms_get_order",
        domain="oms",
        description="Scoped OMS order and line-item lookup.",
        args_schema=OMSOrderLookupArgs,
        permitted_agents=frozenset({"intake", "retrieval", "verifier", "policy_verifier"}),
        required_permissions=("oms:read", "oms:read_own"),
        risk_tier="T0",
        timeout_seconds=5.0,
        is_write=False,
        idempotency_required=False,
        policy_required=False,
        policy_action=None,
        verification_strategy="read_only_oms_order",
        supports_remote_reconciliation=False,
    ),
    "billing_get_invoice": MCPToolSpec(
        tool_name="billing_get_invoice",
        domain="billing",
        description="Scoped billing invoice lookup by order ID.",
        args_schema=BillingInvoiceLookupArgs,
        permitted_agents=frozenset({"retrieval", "verifier", "policy_verifier"}),
        required_permissions=("billing:read", "billing:read_own"),
        risk_tier="T0",
        timeout_seconds=5.0,
        is_write=False,
        idempotency_required=False,
        policy_required=False,
        policy_action=None,
        verification_strategy="read_only_billing_invoice",
        supports_remote_reconciliation=False,
    ),
    "carrier_get_tracking": MCPToolSpec(
        tool_name="carrier_get_tracking",
        domain="carrier",
        description="Scoped carrier shipment and scan telemetry lookup.",
        args_schema=CarrierTrackingLookupArgs,
        permitted_agents=frozenset({"retrieval", "verifier", "communicator"}),
        required_permissions=("carrier:read", "carrier:read_own"),
        risk_tier="T0",
        timeout_seconds=5.0,
        is_write=False,
        idempotency_required=False,
        policy_required=False,
        policy_action=None,
        verification_strategy="read_only_carrier_tracking",
        supports_remote_reconciliation=False,
    ),
    "kb_hybrid_search": MCPToolSpec(
        tool_name="kb_hybrid_search",
        domain="knowledge",
        description="Pre-filtered tenant & access-level hybrid KB search (pgvector + BM25).",
        args_schema=KBHybridSearchArgs,
        permitted_agents=frozenset({"retrieval", "policy_verifier", "communicator"}),
        required_permissions=("kb:read", "kb:read_public"),
        risk_tier="T0",
        timeout_seconds=6.0,
        is_write=False,
        idempotency_required=False,
        policy_required=False,
        policy_action=None,
        verification_strategy="read_only_kb_citations",
        supports_remote_reconciliation=False,
    ),
    "ticketing_get_history": MCPToolSpec(
        tool_name="ticketing_get_history",
        domain="ticketing",
        description="Scoped ticket conversation and lifecycle history lookup.",
        args_schema=TicketingHistoryLookupArgs,
        permitted_agents=frozenset({"intake", "retrieval", "verifier", "communicator"}),
        required_permissions=("ticketing:read", "ticketing:read_own"),
        risk_tier="T0",
        timeout_seconds=5.0,
        is_write=False,
        idempotency_required=False,
        policy_required=False,
        policy_action=None,
        verification_strategy="read_only_ticket_history",
        supports_remote_reconciliation=False,
    ),
    "ticketing_update_ticket": MCPToolSpec(
        tool_name="ticketing_update_ticket",
        domain="ticketing",
        description="Reversible ticket lifecycle status transition with optimistic concurrency.",
        args_schema=TicketingUpdateArgs,
        permitted_agents=frozenset({"executor"}),
        required_permissions=("ticketing:write",),
        risk_tier="T1",
        timeout_seconds=8.0,
        is_write=True,
        idempotency_required=True,
        policy_required=False,
        policy_action=None,
        verification_strategy="read_back_ticket_status_version",
        supports_remote_reconciliation=True,
    ),
    "oms_create_replacement_request": MCPToolSpec(
        tool_name="oms_create_replacement_request",
        domain="oms",
        description="Create bounded replacement order (T1 <= INR 2,000; T2 > INR 2,000 or non-reversible).",
        args_schema=OMSCreateReplacementArgs,
        permitted_agents=frozenset({"executor"}),
        required_permissions=("oms:write_replacement",),
        risk_tier="T1",
        timeout_seconds=10.0,
        is_write=True,
        idempotency_required=True,
        policy_required=True,
        policy_action="create_replacement_request",
        verification_strategy="read_back_replacement_by_order_sku",
        supports_remote_reconciliation=True,
    ),
    "oms_cancel_replacement_request": MCPToolSpec(
        tool_name="oms_cancel_replacement_request",
        domain="oms",
        description="Cancel a non-dispatched replacement order cleanly (compensating action).",
        args_schema=OMSCancelReplacementArgs,
        permitted_agents=frozenset({"executor"}),
        required_permissions=("oms:write_replacement",),
        risk_tier="T1",
        timeout_seconds=10.0,
        is_write=True,
        idempotency_required=True,
        policy_required=False,
        policy_action=None,
        verification_strategy="read_back_replacement_cancelled",
        supports_remote_reconciliation=True,
    ),
    "oms_update_shipping_address": MCPToolSpec(
        tool_name="oms_update_shipping_address",
        domain="oms",
        description="Eligible pre-dispatch shipping address update (PLACED/PACKED orders only).",
        args_schema=OMSUpdateAddressArgs,
        permitted_agents=frozenset({"executor"}),
        required_permissions=("oms:write_address",),
        risk_tier="T1",
        timeout_seconds=8.0,
        is_write=True,
        idempotency_required=True,
        policy_required=True,
        policy_action="update_shipping_address",
        verification_strategy="read_back_oms_shipping_address",
        supports_remote_reconciliation=True,
    ),
    "payments_stage_refund_draft": MCPToolSpec(
        tool_name="payments_stage_refund_draft",
        domain="payments",
        description="Stage DRAFT refund record only (always T2 with single-use bound credential; never releases funds).",
        args_schema=PaymentsStageRefundDraftArgs,
        permitted_agents=frozenset({"executor"}),
        required_permissions=("payments:stage_draft",),
        risk_tier="T2",
        timeout_seconds=10.0,
        is_write=True,
        idempotency_required=True,
        policy_required=True,
        policy_action="stage_refund_draft",
        verification_strategy="read_back_refund_draft_status",
        supports_remote_reconciliation=True,
    ),
    "payments_get_refund_status": MCPToolSpec(
        tool_name="payments_get_refund_status",
        domain="payments",
        description="Read-only lookup of staged refund draft status.",
        args_schema=PaymentsRefundStatusLookupArgs,
        permitted_agents=frozenset({"retrieval", "verifier", "communicator"}),
        required_permissions=("payments:read_eligibility", "billing:read_own"),
        risk_tier="T0",
        timeout_seconds=5.0,
        is_write=False,
        idempotency_required=False,
        policy_required=False,
        policy_action=None,
        verification_strategy="read_only_refund_draft_status",
        supports_remote_reconciliation=False,
    ),
    "carrier_open_investigation": MCPToolSpec(
        tool_name="carrier_open_investigation",
        domain="carrier",
        description="Initiate a permitted Logistics Ops missing-delivery / exception investigation (T1).",
        args_schema=CarrierOpenInvestigationArgs,
        permitted_agents=frozenset({"executor"}),
        required_permissions=("carrier:write_event",),
        risk_tier="T1",
        timeout_seconds=8.0,
        is_write=True,
        idempotency_required=True,
        policy_required=True,
        policy_action="open_logistics_exception_handoff",
        verification_strategy="read_back_carrier_investigation_event",
        supports_remote_reconciliation=True,
    ),
    "crm_update_account_access": MCPToolSpec(
        tool_name="crm_update_account_access",
        domain="crm",
        description="Execute authorized T2 account unlock, recovery verification, or ownership review (never exposes secrets).",
        args_schema=CRMAccountUpdateArgs,
        permitted_agents=frozenset({"executor"}),
        required_permissions=("crm:write_status",),
        risk_tier="T2",
        timeout_seconds=8.0,
        is_write=True,
        idempotency_required=True,
        policy_required=True,
        policy_action="open_ownership_review",
        verification_strategy="read_back_crm_account_status",
        supports_remote_reconciliation=True,
    ),
}


def list_tool_definitions() -> list[MCPToolDefinitionOut]:
    out: list[MCPToolDefinitionOut] = []
    for spec in TOOL_CATALOG.values():
        out.append(
            MCPToolDefinitionOut(
                tool_name=spec.tool_name,
                domain=spec.domain,
                description=spec.description,
                permitted_agents=sorted(spec.permitted_agents),  # type: ignore[arg-type]
                required_permissions=list(spec.required_permissions),
                risk_tier=spec.risk_tier,
                timeout_seconds=spec.timeout_seconds,
                is_write=spec.is_write,
                idempotency_required=spec.idempotency_required,
                policy_required=spec.policy_required,
                verification_strategy=spec.verification_strategy,
                supports_remote_reconciliation=spec.supports_remote_reconciliation,
                input_schema=spec.args_schema.model_json_schema(),
            )
        )
    return out


# Register official MCP SDK tools matching TOOL_CATALOG metadata so standard MCP clients
# inspect the exact same schema catalog. Direct stateless invocation without gateway auth is denied.
def _register_mcp_sdk_tools() -> None:
    def _make_stub(spec: MCPToolSpec):
        def _blocked_direct_tool(**kwargs: Any) -> dict[str, Any]:
            del kwargs
            raise PermissionError(
                f"MCP tool '{spec.tool_name}' requires authenticated MCPToolGateway invocation with tenant/policy/approval checks."
            )

        _blocked_direct_tool.__name__ = spec.tool_name
        _blocked_direct_tool.__doc__ = spec.description
        return _blocked_direct_tool

    for spec in TOOL_CATALOG.values():
        quorum_mcp_server.add_tool(
            _make_stub(spec),
            name=spec.tool_name,
            description=spec.description,
        )


_register_mcp_sdk_tools()
