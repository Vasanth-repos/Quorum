"""Phase 09 end-to-end business workflow outcome types and statuses."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009_phase09_end_to_end_workflows"
down_revision = "0008_phase08_workforce_orchestrator"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("workflow_runs") as batch_op:
        batch_op.add_column(sa.Column("outcome_type", sa.String(length=40), nullable=True))
        batch_op.drop_constraint("ck_wf_runs_status", type_="check")
        batch_op.create_check_constraint(
            "ck_wf_runs_status",
            "status in ('RUNNING', 'AWAITING_CUSTOMER', 'AWAITING_APPROVAL', "
            "'PENDING_EXTERNAL_ACTION', 'VERIFIED_PARTIAL_COMPLETION', 'COMPLETED', "
            "'ESCALATED', 'CANCELLED', 'FAILED', 'DEGRADED_MODEL_UNAVAILABLE')",
        )


def downgrade() -> None:
    with op.batch_alter_table("workflow_runs") as batch_op:
        batch_op.drop_constraint("ck_wf_runs_status", type_="check")
        batch_op.create_check_constraint(
            "ck_wf_runs_status",
            "status in ('RUNNING', 'AWAITING_CUSTOMER', 'AWAITING_APPROVAL', 'COMPLETED', "
            "'ESCALATED', 'CANCELLED', 'FAILED', 'DEGRADED_MODEL_UNAVAILABLE')",
        )
        batch_op.drop_column("outcome_type")
