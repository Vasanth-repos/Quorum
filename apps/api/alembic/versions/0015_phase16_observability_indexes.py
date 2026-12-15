"""Phase 16 observability tables and query performance composite indexes."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0015_phase16_observability_indexes"
down_revision = "0014_phase14_enterprise_integrations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tenant_model_budgets",
        sa.Column("tenant_id", sa.String(length=64), primary_key=True),
        sa.Column("daily_token_limit", sa.Integer(), nullable=False, server_default="500000"),
        sa.Column("daily_cost_limit_usd", sa.Float(), nullable=False, server_default="25.0"),
        sa.Column("updated_by", sa.String(length=64), nullable=False, server_default="system"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "tenant_model_usage",
        sa.Column("usage_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("window_date", sa.String(length=16), nullable=False),
        sa.Column("tokens_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("request_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("alert_emitted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "window_date", name="uq_tenant_model_usage_day"),
    )
    op.create_index("ix_tenant_model_usage_tenant_id", "tenant_model_usage", ["tenant_id"])
    op.create_index("ix_tenant_model_usage_window_date", "tenant_model_usage", ["window_date"])
    op.create_index(
        "ix_tenant_model_usage_tenant_day",
        "tenant_model_usage",
        ["tenant_id", "window_date"],
    )

    op.create_table(
        "telemetry_traces",
        sa.Column("trace_id", sa.String(length=64), primary_key=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=True),
        sa.Column("workflow_id", sa.String(length=64), nullable=True),
        sa.Column("agent_name", sa.String(length=64), nullable=False),
        sa.Column("model_id", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("latency_ms", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("tokens_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("sampled_for_export", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("exported", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("redacted_input_preview", sa.Text(), nullable=False, server_default=""),
        sa.Column("redacted_output_preview", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_telemetry_traces_tenant_created", "telemetry_traces", ["tenant_id", "created_at"])
    op.create_index("ix_telemetry_traces_corr", "telemetry_traces", ["correlation_id"])

    # Hot-path composite query indexes identified from ingestion, approval, SLA & worker polling
    op.create_index(
        "ix_intake_tickets_tenant_status_updated",
        "intake_tickets",
        ["tenant_id", "status", "updated_at"],
    )
    op.create_index(
        "ix_intake_tickets_tenant_sla",
        "intake_tickets",
        ["tenant_id", "sla_resolution_due_at"],
    )
    op.create_index(
        "ix_workflow_runs_tenant_status_updated",
        "workflow_runs",
        ["tenant_id", "status", "updated_at"],
    )
    op.create_index(
        "ix_approval_requests_tenant_status_created",
        "approval_requests",
        ["tenant_id", "status", "created_at"],
    )
    op.create_index(
        "ix_mcp_operations_tenant_case_created",
        "mcp_operations",
        ["tenant_id", "case_id", "created_at"],
    )
    op.create_index(
        "ix_worker_jobs_status_created",
        "worker_jobs",
        ["status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_worker_jobs_status_created", table_name="worker_jobs")
    op.drop_index("ix_mcp_operations_tenant_case_created", table_name="mcp_operations")
    op.drop_index("ix_approval_requests_tenant_status_created", table_name="approval_requests")
    op.drop_index("ix_workflow_runs_tenant_status_updated", table_name="workflow_runs")
    op.drop_index("ix_intake_tickets_tenant_sla", table_name="intake_tickets")
    op.drop_index("ix_intake_tickets_tenant_status_updated", table_name="intake_tickets")
    op.drop_index("ix_telemetry_traces_corr", table_name="telemetry_traces")
    op.drop_index("ix_telemetry_traces_tenant_created", table_name="telemetry_traces")
    op.drop_table("telemetry_traces")
    op.drop_index("ix_tenant_model_usage_tenant_day", table_name="tenant_model_usage")
    op.drop_index("ix_tenant_model_usage_window_date", table_name="tenant_model_usage")
    op.drop_index("ix_tenant_model_usage_tenant_id", table_name="tenant_model_usage")
    op.drop_table("tenant_model_usage")
    op.drop_table("tenant_model_budgets")
