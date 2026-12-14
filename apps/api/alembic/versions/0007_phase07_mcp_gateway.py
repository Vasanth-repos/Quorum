"""Phase 07 persistent MCP tool gateway operations and idempotency schema.

Revision ID: 0007_phase07_mcp_gateway
Revises: 0006_phase06_policy_approvals
Create Date: 2026-12-14
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007_phase07_mcp_gateway"
down_revision = "0006_phase06_policy_approvals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mcp_operations",
        sa.Column("operation_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("workflow_id", sa.String(length=64), nullable=False),
        sa.Column("agent_id", sa.String(length=32), nullable=False),
        sa.Column("actor_user_id", sa.String(length=64), nullable=False),
        sa.Column("actor_role", sa.String(length=32), nullable=False),
        sa.Column("tool_name", sa.String(length=80), nullable=False),
        sa.Column("risk_tier", sa.String(length=4), nullable=False),
        sa.Column("policy_decision_id", sa.String(length=64), nullable=True),
        sa.Column("approval_id", sa.String(length=64), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("request_hash", sa.String(length=128), nullable=False),
        sa.Column("redacted_input_json", sa.JSON(), nullable=False),
        sa.Column("redacted_output_json", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("verification_strategy", sa.String(length=64), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "tool_name", "idempotency_key", name="uq_mcp_op_tenant_tool_idem"),
        sa.CheckConstraint("risk_tier in ('T0', 'T1', 'T2')", name="ck_mcp_op_tier"),
        sa.CheckConstraint(
            "status in ('SUCCEEDED', 'DENIED', 'FAILED', 'OUTCOME_UNCERTAIN', 'RECONCILED')",
            name="ck_mcp_op_status",
        ),
    )
    op.create_index("ix_mcp_operations_tenant_id", "mcp_operations", ["tenant_id"])
    op.create_index("ix_mcp_operations_case_id", "mcp_operations", ["case_id"])
    op.create_index("ix_mcp_operations_workflow_id", "mcp_operations", ["workflow_id"])
    op.create_index("ix_mcp_op_tenant_case_wf", "mcp_operations", ["tenant_id", "case_id", "workflow_id"])


def downgrade() -> None:
    op.drop_index("ix_mcp_op_tenant_case_wf", table_name="mcp_operations")
    op.drop_index("ix_mcp_operations_workflow_id", table_name="mcp_operations")
    op.drop_index("ix_mcp_operations_case_id", table_name="mcp_operations")
    op.drop_index("ix_mcp_operations_tenant_id", table_name="mcp_operations")
    op.drop_table("mcp_operations")
