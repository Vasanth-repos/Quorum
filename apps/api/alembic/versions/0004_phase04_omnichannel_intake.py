"""Phase 04 omnichannel intake, classification, duplicate detection, and SLA lifecycle schema.

Revision ID: 0004_phase04_omnichannel_intake
Revises: 0003_phase03_auth_privacy
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_phase04_omnichannel_intake"
down_revision = "0003_phase03_auth_privacy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "intake_tickets",
        sa.Column("ticket_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column(
            "master_ticket_id",
            sa.String(length=64),
            sa.ForeignKey("intake_tickets.ticket_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("customer_id", sa.String(length=64), nullable=True),
        sa.Column("identity_verified", sa.Boolean(), nullable=False),
        sa.Column("order_id", sa.String(length=64), nullable=True),
        sa.Column("primary_channel", sa.String(length=24), nullable=False),
        sa.Column("linked_channels_json", sa.JSON(), nullable=False),
        sa.Column("linked_ticket_ids_json", sa.JSON(), nullable=False),
        sa.Column("subject", sa.String(length=256), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("priority", sa.String(length=8), nullable=False),
        sa.Column("urgency", sa.String(length=16), nullable=False),
        sa.Column("primary_intent", sa.String(length=32), nullable=False),
        sa.Column("secondary_intents_json", sa.JSON(), nullable=False),
        sa.Column("is_multi_intent", sa.Boolean(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("risk_indicators_json", sa.JSON(), nullable=False),
        sa.Column("prompt_injection_detected", sa.Boolean(), nullable=False),
        sa.Column("clarification_needed", sa.Boolean(), nullable=False),
        sa.Column("clarification_question", sa.Text(), nullable=True),
        sa.Column("duplicate_review_status", sa.String(length=32), nullable=False),
        sa.Column("intake_snapshot_json", sa.JSON(), nullable=False),
        sa.Column("classification_snapshot_json", sa.JSON(), nullable=False),
        sa.Column("sla_first_response_due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sla_first_responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sla_resolution_due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reopened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_customer_activity_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "primary_channel in ('web_form', 'chat', 'email', 'ticket_api')",
            name="ck_intake_tkt_channel",
        ),
        sa.CheckConstraint(
            "status in ('RECEIVED', 'IDENTITY_REQUIRED', 'AWAITING_CUSTOMER', 'INVESTIGATING', "
            "'AWAITING_APPROVAL', 'EXECUTING', 'VERIFYING', 'ESCALATED', 'RESOLVED', 'REOPENED')",
            name="ck_intake_tkt_status",
        ),
        sa.CheckConstraint("priority in ('P1', 'P2', 'P3', 'P4')", name="ck_intake_tkt_priority"),
        sa.CheckConstraint("urgency in ('low', 'medium', 'high', 'critical')", name="ck_intake_tkt_urgency"),
        sa.CheckConstraint(
            "duplicate_review_status in ('NONE', 'PENDING_HUMAN_REVIEW', 'MERGED', 'REJECTED')",
            name="ck_intake_tkt_dup_status",
        ),
    )
    op.create_index("ix_intake_tkt_tenant_id", "intake_tickets", ["tenant_id"])
    op.create_index("ix_intake_tkt_customer_id", "intake_tickets", ["customer_id"])
    op.create_index("ix_intake_tkt_order_id", "intake_tickets", ["order_id"])
    op.create_index("ix_intake_tkt_tenant_status", "intake_tickets", ["tenant_id", "status"])
    op.create_index(
        "ix_intake_tkt_tenant_customer_created",
        "intake_tickets",
        ["tenant_id", "customer_id", "created_at"],
    )
    op.create_index("ix_intake_tkt_tenant_order", "intake_tickets", ["tenant_id", "order_id"])

    op.create_table(
        "intake_inbound_messages",
        sa.Column("message_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column(
            "ticket_id",
            sa.String(length=64),
            sa.ForeignKey("intake_tickets.ticket_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("channel", sa.String(length=24), nullable=False),
        sa.Column("external_message_id", sa.String(length=128), nullable=False),
        sa.Column("conversation_ref", sa.String(length=128), nullable=False),
        sa.Column("sender_ref_hash", sa.String(length=128), nullable=False),
        sa.Column("sender_ref_redacted", sa.String(length=200), nullable=False),
        sa.Column("sender_type", sa.String(length=16), nullable=False),
        sa.Column("redacted_text", sa.Text(), nullable=False),
        sa.Column("text_sha256", sa.String(length=128), nullable=False),
        sa.Column("attachment_refs_json", sa.JSON(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "tenant_id",
            "channel",
            "external_message_id",
            name="uq_intake_msg_tenant_channel_ext",
        ),
        sa.CheckConstraint(
            "sender_type in ('customer', 'system', 'agent')",
            name="ck_intake_msg_sender_type",
        ),
    )
    op.create_index("ix_intake_inbound_messages_tenant_id", "intake_inbound_messages", ["tenant_id"])
    op.create_index(
        "ix_intake_msg_ticket_received",
        "intake_inbound_messages",
        ["tenant_id", "ticket_id", "received_at"],
    )

    op.create_table(
        "intake_ticket_lifecycle_events",
        sa.Column("event_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column(
            "ticket_id",
            sa.String(length=64),
            sa.ForeignKey("intake_tickets.ticket_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("from_status", sa.String(length=32), nullable=True),
        sa.Column("to_status", sa.String(length=32), nullable=False),
        sa.Column("actor_user_id", sa.String(length=64), nullable=False),
        sa.Column("actor_role", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_intake_ticket_lifecycle_events_tenant_id",
        "intake_ticket_lifecycle_events",
        ["tenant_id"],
    )
    op.create_index(
        "ix_intake_lifecycle_ticket",
        "intake_ticket_lifecycle_events",
        ["tenant_id", "ticket_id", "occurred_at"],
    )

    op.create_table(
        "intake_duplicate_candidates",
        sa.Column("candidate_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column(
            "source_ticket_id",
            sa.String(length=64),
            sa.ForeignKey("intake_tickets.ticket_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "target_master_ticket_id",
            sa.String(length=64),
            sa.ForeignKey("intake_tickets.ticket_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("same_verified_customer", sa.Boolean(), nullable=False),
        sa.Column("matched_order_id", sa.String(length=64), nullable=True),
        sa.Column("similarity_score", sa.Float(), nullable=False),
        sa.Column("deterministic_match", sa.Boolean(), nullable=False),
        sa.Column("action", sa.String(length=24), nullable=False),
        sa.Column("review_status", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.String(length=400), nullable=False),
        sa.Column("reviewed_by", sa.String(length=64), nullable=True),
        sa.Column("review_note", sa.String(length=500), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "action in ('NONE', 'AUTO_MERGE', 'UNCERTAIN_REVIEW')",
            name="ck_intake_dup_action",
        ),
        sa.CheckConstraint(
            "review_status in ('NONE', 'PENDING_HUMAN_REVIEW', 'MERGED', 'REJECTED')",
            name="ck_intake_dup_review_status",
        ),
    )
    op.create_index("ix_intake_duplicate_candidates_tenant_id", "intake_duplicate_candidates", ["tenant_id"])
    op.create_index(
        "ix_intake_dup_tenant_review",
        "intake_duplicate_candidates",
        ["tenant_id", "review_status"],
    )


def downgrade() -> None:
    op.drop_index("ix_intake_dup_tenant_review", table_name="intake_duplicate_candidates")
    op.drop_index("ix_intake_duplicate_candidates_tenant_id", table_name="intake_duplicate_candidates")
    op.drop_table("intake_duplicate_candidates")

    op.drop_index("ix_intake_lifecycle_ticket", table_name="intake_ticket_lifecycle_events")
    op.drop_index("ix_intake_ticket_lifecycle_events_tenant_id", table_name="intake_ticket_lifecycle_events")
    op.drop_table("intake_ticket_lifecycle_events")

    op.drop_index("ix_intake_msg_ticket_received", table_name="intake_inbound_messages")
    op.drop_index("ix_intake_inbound_messages_tenant_id", table_name="intake_inbound_messages")
    op.drop_table("intake_inbound_messages")

    op.drop_index("ix_intake_tkt_tenant_order", table_name="intake_tickets")
    op.drop_index("ix_intake_tkt_tenant_customer_created", table_name="intake_tickets")
    op.drop_index("ix_intake_tkt_tenant_status", table_name="intake_tickets")
    op.drop_index("ix_intake_tkt_order_id", table_name="intake_tickets")
    op.drop_index("ix_intake_tkt_customer_id", table_name="intake_tickets")
    op.drop_index("ix_intake_tkt_tenant_id", table_name="intake_tickets")
    op.drop_table("intake_tickets")
