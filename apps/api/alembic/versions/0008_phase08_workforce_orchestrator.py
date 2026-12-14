"""Phase 08 multi-agent LangGraph workflow runs persistence schema.

Revision ID: 0008_phase08_workforce_orchestrator
Revises: 0007_phase07_mcp_gateway
Create Date: 2026-12-14
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008_phase08_workforce_orchestrator"
down_revision = "0007_phase07_mcp_gateway"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workflow_runs",
        sa.Column("workflow_id", sa.String(length=64), primary_key=True),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("thread_id", sa.String(length=80), nullable=False),
        sa.Column("status", sa.String(length=36), nullable=False),
        sa.Column("active_agent", sa.String(length=32), nullable=False),
        sa.Column("intent", sa.String(length=64), nullable=True),
        sa.Column("priority", sa.String(length=8), nullable=True),
        sa.Column("order_id", sa.String(length=64), nullable=True),
        sa.Column("model_status", sa.String(length=36), nullable=False),
        sa.Column("planner_model", sa.String(length=120), nullable=False),
        sa.Column("worker_model", sa.String(length=120), nullable=False),
        sa.Column("replan_count", sa.Integer(), nullable=False),
        sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("tokens_used", sa.Integer(), nullable=False),
        sa.Column("token_budget", sa.Integer(), nullable=False),
        sa.Column("tool_calls_used", sa.Integer(), nullable=False),
        sa.Column("tool_call_budget", sa.Integer(), nullable=False),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cancelled", sa.Boolean(), nullable=False),
        sa.Column("customer_reply", sa.Text(), nullable=True),
        sa.Column("state_snapshot_json", sa.JSON(), nullable=False),
        sa.Column("operational_events_json", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("thread_id", name="uq_wf_runs_thread_id"),
        sa.CheckConstraint(
            "status in ('RUNNING', 'AWAITING_CUSTOMER', 'AWAITING_APPROVAL', 'COMPLETED', "
            "'ESCALATED', 'CANCELLED', 'FAILED', 'DEGRADED_MODEL_UNAVAILABLE')",
            name="ck_wf_runs_status",
        ),
    )
    op.create_index("ix_workflow_runs_case_id", "workflow_runs", ["case_id"])
    op.create_index("ix_workflow_runs_tenant_id", "workflow_runs", ["tenant_id"])
    op.create_index("ix_wf_runs_tenant_case", "workflow_runs", ["tenant_id", "case_id"])


def downgrade() -> None:
    op.drop_index("ix_wf_runs_tenant_case", table_name="workflow_runs")
    op.drop_index("ix_workflow_runs_tenant_id", table_name="workflow_runs")
    op.drop_index("ix_workflow_runs_case_id", table_name="workflow_runs")
    op.drop_table("workflow_runs")
