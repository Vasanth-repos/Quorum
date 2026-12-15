"""Phase 13 operations escalation ticket assignment fields."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0013_phase13_ops_ticket_assignment"
down_revision = "0012_phase12_customer_portal_feedback"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "intake_tickets",
        sa.Column("assigned_to_user_id", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "intake_tickets",
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_intake_tickets_assigned_to_user_id", "intake_tickets", ["assigned_to_user_id"])


def downgrade() -> None:
    op.drop_index("ix_intake_tickets_assigned_to_user_id", table_name="intake_tickets")
    op.drop_column("intake_tickets", "assigned_at")
    op.drop_column("intake_tickets", "assigned_to_user_id")
