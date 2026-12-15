"""Phase 17 tenant deployment mode, onboarding, and data retention schema."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0016_phase17_tenant_deployment_modes"
down_revision = "0015_phase16_observability_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "tenants",
        sa.Column(
            "deployment_mode",
            sa.String(length=32),
            nullable=False,
            server_default="consequential_human",
        ),
    )
    op.add_column(
        "tenants",
        sa.Column(
            "onboarding_completed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
    )
    op.add_column(
        "tenants",
        sa.Column("data_retention_days", sa.Integer(), nullable=False, server_default="30"),
    )
    op.add_column(
        "tenants",
        sa.Column("pilot_reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("tenants", "pilot_reviewed_at")
    op.drop_column("tenants", "data_retention_days")
    op.drop_column("tenants", "onboarding_completed")
    op.drop_column("tenants", "deployment_mode")
