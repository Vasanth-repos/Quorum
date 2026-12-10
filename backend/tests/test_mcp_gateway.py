import pytest

from app.db.session import session_scope
from app.services.chaos import chaos_board
from app.services.mcp_gateway import ToolPermissionError, mcp_gateway
from app.services.tokens import mint_approval_token


def test_agent_allowlist_and_t2_token_enforcement(client):
    with session_scope() as db:
        # Retrieval agent cannot call write tool
        with pytest.raises(ToolPermissionError):
            mcp_gateway.invoke(
                db,
                agent="retrieval",
                case_id="T-MCP-1",
                tool_name="oms_create_replacement_request",
                arguments={
                    "ticket_id": "T-MCP-1",
                    "order_id": "#8842",
                    "customer_id": "CUST-102",
                    "sku": "ACC-HUB-7N1",
                    "reason": "test",
                },
                idempotency_key="mcp-test-allowlist",
            )

        # Executor cannot execute T2 refund draft without token
        with pytest.raises(ToolPermissionError):
            mcp_gateway.invoke(
                db,
                agent="executor",
                case_id="T-MCP-1",
                tool_name="payments_stage_refund_draft",
                arguments={
                    "ticket_id": "T-MCP-1",
                    "order_id": "#8844",
                    "customer_id": "CUST-102",
                    "amount": 4500,
                    "reason": "test",
                    "approver_1": "supervisor-1",
                },
                idempotency_key="mcp-test-notok",
                require_t2_token=True,
                token_amount=4500,
            )

        # Mint valid single-use token; turn on payment_timeout Chaos switch to test idempotent retry
        tok = mint_approval_token(
            db,
            approval_id="APR-MCP",
            case_id="T-MCP-1",
            action="stage_refund_draft",
            amount=4500,
            approver="supervisor-1",
        )
        chaos_board.update(payment_timeout=True)
        res = mcp_gateway.invoke(
            db,
            agent="executor",
            case_id="T-MCP-1",
            tool_name="payments_stage_refund_draft",
            arguments={
                "ticket_id": "T-MCP-1",
                "order_id": "#8844",
                "customer_id": "CUST-102",
                "amount": 4500,
                "reason": "test retry",
                "approver_1": "supervisor-1",
            },
            idempotency_key="mcp-test-retry-1",
            require_t2_token=True,
            approval_token=tok,
            token_amount=4500,
        )
        assert res["ok"] is True
        assert res["attempts"] == 2
        assert res["data"]["status"] == "DRAFT"

        # Single-use token cannot be reused on a different idempotency key
        with pytest.raises(ToolPermissionError):
            mcp_gateway.invoke(
                db,
                agent="executor",
                case_id="T-MCP-1",
                tool_name="payments_stage_refund_draft",
                arguments={
                    "ticket_id": "T-MCP-1",
                    "order_id": "#8844",
                    "customer_id": "CUST-102",
                    "amount": 4500,
                    "reason": "replay attack",
                    "approver_1": "supervisor-1",
                },
                idempotency_key="mcp-test-replay-2",
                require_t2_token=True,
                approval_token=tok,
                token_amount=4500,
            )
