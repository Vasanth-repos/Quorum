from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError
from quorum_contracts import (
    CRMCustomerLookupArgs,
    OMSCreateReplacementArgs,
    PaymentsStageRefundDraftArgs,
)

from quorum_api.mcp import (
    FORBIDDEN_TOOL_NAMES,
    TOOL_CATALOG,
    list_tool_definitions,
    quorum_mcp_server,
)


def test_official_mcp_sdk_catalog_parity_and_forbidden_exclusions():
    sdk_tools = asyncio.run(quorum_mcp_server.list_tools())
    sdk_names = {t.name for t in sdk_tools}
    catalog_names = set(TOOL_CATALOG.keys())

    assert sdk_names == catalog_names
    assert len(sdk_names) == 14

    required_tools = {
        "crm_get_customer",
        "crm_update_account_access",
        "oms_get_order",
        "billing_get_invoice",
        "carrier_get_tracking",
        "carrier_open_investigation",
        "kb_hybrid_search",
        "ticketing_get_history",
        "ticketing_update_ticket",
        "oms_create_replacement_request",
        "oms_cancel_replacement_request",
        "oms_update_shipping_address",
        "payments_stage_refund_draft",
        "payments_get_refund_status",
    }
    assert required_tools == catalog_names

    # Disallowed dangerous capabilities must NEVER exist in tool catalog or SDK server
    assert not (FORBIDDEN_TOOL_NAMES & sdk_names)
    assert not (FORBIDDEN_TOOL_NAMES & catalog_names)

    defs = list_tool_definitions()
    assert len(defs) == 14
    for d in defs:
        assert d.timeout_seconds > 0
        assert d.verification_strategy
        assert "properties" in d.input_schema
        if d.is_write:
            assert d.idempotency_required is True
            assert "retrieval" not in d.permitted_agents


def test_mcp_strict_pydantic_schemas_reject_extra_fields():
    with pytest.raises(ValidationError):
        CRMCustomerLookupArgs.model_validate({"customer_id": "CUST-1001", "injected_sql": "DROP TABLE"})

    with pytest.raises(ValidationError):
        OMSCreateReplacementArgs.model_validate(
            {
                "order_id": "#8841",
                "ticket_id": "TKT-1",
                "customer_id": "CUST-1001",
                "sku": "SKU-LAP-Z15",
                "reason": "Cracked",
                "bypass_approval": True,
            }
        )

    with pytest.raises(ValidationError):
        PaymentsStageRefundDraftArgs.model_validate(
            {
                "order_id": "#8841",
                "ticket_id": "TKT-1",
                "amount_minor": -100,
                "reason": "negative refund",
            }
        )
