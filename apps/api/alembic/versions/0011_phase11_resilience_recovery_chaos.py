"""Phase 11 resilience recovery jobs, dead-letter queue, incidents, and operational alerts."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011_phase11_resilience_recovery_chaos"
down_revision = "0010_phase10_verification_proof_ledger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "recovery_jobs",
        sa.Column("job_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("workflow_id", sa.String(length=64), nullable=True),
        sa.Column("operation_id", sa.String(length=64), nullable=True),
        sa.Column("job_type", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status in ('QUEUED', 'RUNNING', 'RECONCILED', 'RETRY_SCHEDULED', 'DEAD_LETTERED')",
            name="ck_recovery_job_status",
        ),
    )
    op.create_index("ix_recovery_jobs_tenant_id", "recovery_jobs", ["tenant_id"])
    op.create_index("ix_recovery_jobs_case_id", "recovery_jobs", ["case_id"])
    op.create_index("ix_recovery_jobs_workflow_id", "recovery_jobs", ["workflow_id"])
    op.create_index("ix_recovery_jobs_tenant_status", "recovery_jobs", ["tenant_id", "status"])

    op.create_table(
        "dead_letter_jobs",
        sa.Column("dlq_id", sa.String(length=64), primary_key=True),
        sa.Column("job_id", sa.String(length=64), nullable=False, unique=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("job_type", sa.String(length=48), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("error_summary", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_dead_letter_jobs_tenant_id", "dead_letter_jobs", ["tenant_id"])
    op.create_index("ix_dead_letter_jobs_case_id", "dead_letter_jobs", ["case_id"])

    op.create_table(
        "incident_records",
        sa.Column("incident_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("workflow_id", sa.String(length=64), nullable=True),
        sa.Column("incident_type", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("evidence_pack_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("severity in ('P1', 'P2', 'P3')", name="ck_incident_severity"),
        sa.CheckConstraint("status in ('OPEN', 'ESCALATED', 'RESOLVED')", name="ck_incident_status"),
    )
    op.create_index("ix_incident_records_tenant_id", "incident_records", ["tenant_id"])
    op.create_index("ix_incident_records_case_id", "incident_records", ["case_id"])
    op.create_index("ix_incident_tenant_status", "incident_records", ["tenant_id", "status"])

    op.create_table(
        "operational_alerts",
        sa.Column("alert_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("component", sa.String(length=48), nullable=False),
        sa.Column("alert_type", sa.String(length=64), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("acknowledged", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("severity in ('INFO', 'WARN', 'HIGH', 'CRITICAL')", name="ck_alert_severity"),
    )
    op.create_index("ix_operational_alerts_tenant_id", "operational_alerts", ["tenant_id"])
    op.create_index("ix_alerts_tenant_created", "operational_alerts", ["tenant_id", "created_at"])


def downgrade() -> None:
    op.drop_table("operational_alerts")
    op.drop_table("incident_records")
    op.drop_table("dead_letter_jobs")
    op.drop_table("recovery_jobs")
