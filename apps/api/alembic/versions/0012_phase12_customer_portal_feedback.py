"""Phase 12 customer portal feedback persistence."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012_phase12_customer_portal_feedback"
down_revision = "0011_phase11_resilience_recovery_chaos"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "case_feedback",
        sa.Column("feedback_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("workflow_id", sa.String(length=64), nullable=False),
        sa.Column("ticket_id", sa.String(length=64), nullable=True),
        sa.Column("customer_id", sa.String(length=64), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("resolved_confirmed", sa.Boolean(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("rating >= 1 AND rating <= 5", name="ck_case_feedback_rating"),
    )
    op.create_index("ix_case_feedback_tenant_id", "case_feedback", ["tenant_id"])
    op.create_index("ix_case_feedback_workflow_id", "case_feedback", ["workflow_id"])
    op.create_index("ix_case_feedback_customer_id", "case_feedback", ["customer_id"])
    op.create_index("ix_case_feedback_tenant_workflow", "case_feedback", ["tenant_id", "workflow_id"])


def downgrade() -> None:
    op.drop_index("ix_case_feedback_tenant_workflow", table_name="case_feedback")
    op.drop_index("ix_case_feedback_customer_id", table_name="case_feedback")
    op.drop_index("ix_case_feedback_workflow_id", table_name="case_feedback")
    op.drop_index("ix_case_feedback_tenant_id", table_name="case_feedback")
    op.drop_table("case_feedback")
