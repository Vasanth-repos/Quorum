"""Phase 14 enterprise integration connector registry, webhook events, and sync runs."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0014_phase14_enterprise_integrations"
down_revision = "0013_phase13_ops_ticket_assignment"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "connector_configs",
        sa.Column("connector_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("domain", sa.String(length=32), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("environment_mode", sa.String(length=16), nullable=False),
        sa.Column("api_version", sa.String(length=32), nullable=False),
        sa.Column("base_url", sa.String(length=512), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False),
        sa.Column("is_active_for_domain", sa.Boolean(), nullable=False),
        sa.Column("granted_scopes_json", sa.JSON(), nullable=False),
        sa.Column("encrypted_credentials", sa.Text(), nullable=True),
        sa.Column("credential_hints_json", sa.JSON(), nullable=False),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("capability_json", sa.JSON(), nullable=False),
        sa.Column("config_json", sa.JSON(), nullable=False),
        sa.Column("health_status", sa.String(length=16), nullable=False),
        sa.Column("last_health_check_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_health_error", sa.Text(), nullable=True),
        sa.Column("last_sync_cursor", sa.String(length=256), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "tenant_id",
            "domain",
            "provider",
            "environment_mode",
            name="uq_connector_tenant_domain_prov_env",
        ),
    )
    op.create_index("ix_connector_configs_tenant_id", "connector_configs", ["tenant_id"])
    op.create_index("ix_connector_configs_domain", "connector_configs", ["domain"])
    op.create_index("ix_connector_configs_provider", "connector_configs", ["provider"])
    op.create_index(
        "ix_connector_configs_is_active_for_domain",
        "connector_configs",
        ["is_active_for_domain"],
    )

    op.create_table(
        "connector_webhook_events",
        sa.Column("webhook_event_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("connector_id", sa.String(length=64), nullable=True),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("domain", sa.String(length=32), nullable=False),
        sa.Column("external_event_id", sa.String(length=160), nullable=False),
        sa.Column("event_type", sa.String(length=96), nullable=False),
        sa.Column("signature_verified", sa.Boolean(), nullable=False),
        sa.Column("replay_timestamp", sa.DateTime(timezone=True), nullable=True),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("redacted_summary_json", sa.JSON(), nullable=False),
        sa.Column("processing_status", sa.String(length=24), nullable=False),
        sa.Column("linked_ticket_id", sa.String(length=64), nullable=True),
        sa.Column("linked_workflow_id", sa.String(length=64), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "tenant_id",
            "provider",
            "external_event_id",
            name="uq_webhook_tenant_provider_event",
        ),
    )
    op.create_index("ix_connector_webhook_events_tenant_id", "connector_webhook_events", ["tenant_id"])
    op.create_index("ix_connector_webhook_events_connector_id", "connector_webhook_events", ["connector_id"])
    op.create_index("ix_connector_webhook_events_provider", "connector_webhook_events", ["provider"])
    op.create_index(
        "ix_connector_webhook_events_external_event_id",
        "connector_webhook_events",
        ["external_event_id"],
    )
    op.create_index(
        "ix_connector_webhook_events_processing_status",
        "connector_webhook_events",
        ["processing_status"],
    )

    op.create_table(
        "connector_sync_runs",
        sa.Column("sync_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("connector_id", sa.String(length=64), nullable=False),
        sa.Column("domain", sa.String(length=32), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("sync_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("cursor_before", sa.String(length=256), nullable=True),
        sa.Column("cursor_after", sa.String(length=256), nullable=True),
        sa.Column("records_fetched", sa.Integer(), nullable=False),
        sa.Column("cases_created", sa.Integer(), nullable=False),
        sa.Column("cases_updated", sa.Integer(), nullable=False),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_connector_sync_runs_tenant_id", "connector_sync_runs", ["tenant_id"])
    op.create_index("ix_connector_sync_runs_connector_id", "connector_sync_runs", ["connector_id"])


def downgrade() -> None:
    op.drop_index("ix_connector_sync_runs_connector_id", table_name="connector_sync_runs")
    op.drop_index("ix_connector_sync_runs_tenant_id", table_name="connector_sync_runs")
    op.drop_table("connector_sync_runs")

    op.drop_index(
        "ix_connector_webhook_events_processing_status",
        table_name="connector_webhook_events",
    )
    op.drop_index(
        "ix_connector_webhook_events_external_event_id",
        table_name="connector_webhook_events",
    )
    op.drop_index("ix_connector_webhook_events_provider", table_name="connector_webhook_events")
    op.drop_index("ix_connector_webhook_events_connector_id", table_name="connector_webhook_events")
    op.drop_index("ix_connector_webhook_events_tenant_id", table_name="connector_webhook_events")
    op.drop_table("connector_webhook_events")

    op.drop_index(
        "ix_connector_configs_is_active_for_domain",
        table_name="connector_configs",
    )
    op.drop_index("ix_connector_configs_provider", table_name="connector_configs")
    op.drop_index("ix_connector_configs_domain", table_name="connector_configs")
    op.drop_index("ix_connector_configs_tenant_id", table_name="connector_configs")
    op.drop_table("connector_configs")
