"""Phase 03 enterprise auth, tenant isolation, OTP, attachments, and security audit schema.

Revision ID: 0003_phase03_auth_privacy
Revises: 0002_phase02_enterprise_sandbox
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_phase03_auth_privacy"
down_revision = "0002_phase02_enterprise_sandbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("tenant_id", sa.String(length=64), primary_key=True),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status in ('ACTIVE', 'SUSPENDED')", name="ck_tenants_status"),
    )

    op.create_table(
        "user_accounts",
        sa.Column("user_id", sa.String(length=64), primary_key=True),
        sa.Column("subject", sa.String(length=160), nullable=False),
        sa.Column("email", sa.String(length=160), nullable=False),
        sa.Column("full_name", sa.String(length=160), nullable=False),
        sa.Column("password_hash", sa.String(length=256), nullable=True),
        sa.Column("linked_customer_id", sa.String(length=64), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_user_accounts_subject", "user_accounts", ["subject"], unique=True)
    op.create_index("ix_user_accounts_email", "user_accounts", ["email"], unique=True)

    op.create_table(
        "tenant_memberships",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            sa.String(length=64),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.String(length=64),
            sa.ForeignKey("user_accounts.user_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "user_id", name="uq_tenant_memberships_tenant_user"),
        sa.CheckConstraint(
            "role in ('customer', 'support_agent', 'supervisor', 'finance_approver', 'tenant_admin', 'auditor')",
            name="ck_tenant_memberships_role",
        ),
    )
    op.create_index("ix_tenant_memberships_user", "tenant_memberships", ["user_id", "tenant_id"])

    op.create_table(
        "user_sessions",
        sa.Column("session_id", sa.String(length=64), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(length=64),
            sa.ForeignKey("user_accounts.user_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "tenant_id",
            sa.String(length=64),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("csrf_token_hash", sa.String(length=128), nullable=False),
        sa.Column("revoked", sa.Boolean(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_user_sessions_user_tenant", "user_sessions", ["user_id", "tenant_id"])

    op.create_table(
        "otp_challenges",
        sa.Column("challenge_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("customer_id", sa.String(length=64), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("destination_masked", sa.String(length=160), nullable=False),
        sa.Column("otp_hash", sa.String(length=128), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("consumed", sa.Boolean(), nullable=False),
        sa.Column("escalated", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("channel in ('email', 'sms')", name="ck_otp_challenges_channel"),
        sa.CheckConstraint("attempts >= 0", name="ck_otp_challenges_attempts_nonneg"),
    )
    op.create_index("ix_otp_challenges_tenant_id", "otp_challenges", ["tenant_id"])
    op.create_index("ix_otp_challenges_customer_id", "otp_challenges", ["customer_id"])
    op.create_index(
        "ix_otp_challenges_rate_limit", "otp_challenges", ["tenant_id", "customer_id", "created_at"]
    )

    op.create_table(
        "case_attachments",
        sa.Column("attachment_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("ticket_id", sa.String(length=64), nullable=False),
        sa.Column("uploaded_by_user_id", sa.String(length=64), nullable=False),
        sa.Column("filename", sa.String(length=256), nullable=False),
        sa.Column("content_type", sa.String(length=128), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("s3_key", sa.String(length=512), nullable=False),
        sa.Column("scan_status", sa.String(length=24), nullable=False),
        sa.Column("quarantine_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("size_bytes > 0", name="ck_case_attachments_size_pos"),
        sa.CheckConstraint(
            "scan_status in ('PENDING', 'CLEAN', 'QUARANTINED')",
            name="ck_case_attachments_scan_status",
        ),
    )
    op.create_index("ix_case_attachments_tenant_id", "case_attachments", ["tenant_id"])
    op.create_index("ix_case_attachments_ticket_id", "case_attachments", ["ticket_id"])

    op.create_table(
        "security_audit_events",
        sa.Column("event_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("actor_user_id", sa.String(length=64), nullable=True),
        sa.Column("actor_role", sa.String(length=32), nullable=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=True),
        sa.Column("outcome", sa.String(length=24), nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("outcome in ('ALLOWED', 'DENIED', 'ESCALATED')", name="ck_sec_audit_outcome"),
    )
    op.create_index("ix_security_audit_events_tenant_id", "security_audit_events", ["tenant_id"])
    op.create_index("ix_security_audit_events_event_type", "security_audit_events", ["event_type"])
    op.create_index("ix_sec_audit_tenant_created", "security_audit_events", ["tenant_id", "created_at"])


def downgrade() -> None:
    op.drop_table("security_audit_events")
    op.drop_table("case_attachments")
    op.drop_table("otp_challenges")
    op.drop_table("user_sessions")
    op.drop_table("tenant_memberships")
    op.drop_table("user_accounts")
    op.drop_table("tenants")
