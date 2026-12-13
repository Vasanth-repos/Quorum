"""Phase 01 engineering foundation schema.

Revision ID: 0001_phase01_foundation
Revises:
Create Date: 2026-12-13
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_phase01_foundation"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "worker_jobs",
        sa.Column("job_id", sa.String(length=64), primary_key=True),
        sa.Column("task_id", sa.String(length=128), nullable=False),
        sa.Column("job_type", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_worker_jobs_task_id", "worker_jobs", ["task_id"])
    op.create_index("ix_worker_jobs_correlation_id", "worker_jobs", ["correlation_id"])

    op.create_table(
        "system_events",
        sa.Column("event_id", sa.String(length=64), primary_key=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_system_events_event_type", "system_events", ["event_type"])
    op.create_index("ix_system_events_correlation_id", "system_events", ["correlation_id"])


def downgrade() -> None:
    op.drop_index("ix_system_events_correlation_id", table_name="system_events")
    op.drop_index("ix_system_events_event_type", table_name="system_events")
    op.drop_table("system_events")

    op.drop_index("ix_worker_jobs_correlation_id", table_name="worker_jobs")
    op.drop_index("ix_worker_jobs_task_id", table_name="worker_jobs")
    op.drop_table("worker_jobs")
