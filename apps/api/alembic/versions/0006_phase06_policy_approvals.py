"""Phase 06 deterministic policy decisions, persistent approvals, and cryptographic credentials.

Revision ID: 0006_phase06_policy_approvals
Revises: 0005_phase05_knowledge_retrieval
Create Date: 2026-12-14
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_phase06_policy_approvals"
down_revision = "0005_phase05_knowledge_retrieval"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "policy_decisions",
        sa.Column("decision_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("ticket_id", sa.String(length=64), nullable=True),
        sa.Column("intent_category", sa.String(length=64), nullable=False),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("policy_pack", sa.String(length=80), nullable=False),
        sa.Column("policy_version", sa.String(length=64), nullable=False),
        sa.Column("rule_id", sa.String(length=80), nullable=False),
        sa.Column("clause_ids_json", sa.JSON(), nullable=False),
        sa.Column("evaluated_conditions_json", sa.JSON(), nullable=False),
        sa.Column("evidence_refs_json", sa.JSON(), nullable=False),
        sa.Column("risk_tier", sa.String(length=4), nullable=False),
        sa.Column("proposed_action", sa.String(length=80), nullable=False),
        sa.Column("parameters_json", sa.JSON(), nullable=False),
        sa.Column("parameters_hash", sa.String(length=128), nullable=False),
        sa.Column("source_state_snapshot_json", sa.JSON(), nullable=False),
        sa.Column("source_state_hash", sa.String(length=128), nullable=False),
        sa.Column("required_roles_json", sa.JSON(), nullable=False),
        sa.Column("requires_dual_approval", sa.Boolean(), nullable=False),
        sa.Column("is_synthetic_policy", sa.Boolean(), nullable=False),
        sa.Column("untrusted_llm_proposal_ignored", sa.Boolean(), nullable=False),
        sa.Column("reasons_json", sa.JSON(), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "decision in ('ALLOW', 'DENY', 'CLARIFICATION_REQUIRED', 'APPROVAL_REQUIRED')",
            name="ck_pol_dec_outcome",
        ),
        sa.CheckConstraint("risk_tier in ('T0', 'T1', 'T2')", name="ck_pol_dec_tier"),
    )
    op.create_index("ix_policy_decisions_tenant_id", "policy_decisions", ["tenant_id"])
    op.create_index("ix_policy_decisions_case_id", "policy_decisions", ["case_id"])
    op.create_index("ix_pol_dec_tenant_case", "policy_decisions", ["tenant_id", "case_id"])

    op.create_table(
        "approval_requests",
        sa.Column("approval_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("ticket_id", sa.String(length=64), nullable=True),
        sa.Column(
            "decision_id",
            sa.String(length=64),
            sa.ForeignKey("policy_decisions.decision_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("order_id", sa.String(length=64), nullable=True),
        sa.Column("proposed_action", sa.String(length=80), nullable=False),
        sa.Column("parameters_json", sa.JSON(), nullable=False),
        sa.Column("parameters_hash", sa.String(length=128), nullable=False),
        sa.Column("amount_minor", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("evidence_refs_json", sa.JSON(), nullable=False),
        sa.Column("policy_version", sa.String(length=64), nullable=False),
        sa.Column("clause_ids_json", sa.JSON(), nullable=False),
        sa.Column("before_preview_json", sa.JSON(), nullable=False),
        sa.Column("after_preview_json", sa.JSON(), nullable=False),
        sa.Column("source_state_hash", sa.String(length=128), nullable=False),
        sa.Column("required_roles_json", sa.JSON(), nullable=False),
        sa.Column("requires_dual_approval", sa.Boolean(), nullable=False),
        sa.Column("requested_by_user_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("approver_1_user_id", sa.String(length=64), nullable=True),
        sa.Column("approver_1_role", sa.String(length=32), nullable=True),
        sa.Column("approved_1_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approver_2_user_id", sa.String(length=64), nullable=True),
        sa.Column("approver_2_role", sa.String(length=32), nullable=True),
        sa.Column("approved_2_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("info_request_prompt", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount_minor >= 0", name="ck_app_req_amount_nonneg"),
        sa.CheckConstraint("length(currency) = 3", name="ck_app_req_currency_len"),
        sa.CheckConstraint(
            "status in ('PENDING', 'PARTIALLY_APPROVED', 'APPROVED', 'REJECTED', 'INFO_REQUESTED', 'EXPIRED', 'INVALIDATED', 'EXECUTED')",
            name="ck_app_req_status",
        ),
    )
    op.create_index("ix_approval_requests_tenant_id", "approval_requests", ["tenant_id"])
    op.create_index("ix_approval_requests_case_id", "approval_requests", ["case_id"])
    op.create_index("ix_app_req_tenant_status", "approval_requests", ["tenant_id", "status"])

    op.create_table(
        "approval_credentials",
        sa.Column("credential_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column(
            "approval_id",
            sa.String(length=64),
            sa.ForeignKey("approval_requests.approval_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("proposed_action", sa.String(length=80), nullable=False),
        sa.Column("parameters_hash", sa.String(length=128), nullable=False),
        sa.Column("amount_minor", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("policy_version", sa.String(length=64), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("binding_hmac", sa.String(length=128), nullable=False),
        sa.Column("used", sa.Boolean(), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked", sa.Boolean(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("token_hash", name="uq_app_cred_token_hash"),
    )
    op.create_index("ix_approval_credentials_tenant_id", "approval_credentials", ["tenant_id"])
    op.create_index("ix_app_cred_tenant_approval", "approval_credentials", ["tenant_id", "approval_id"])


def downgrade() -> None:
    op.drop_index("ix_app_cred_tenant_approval", table_name="approval_credentials")
    op.drop_index("ix_approval_credentials_tenant_id", table_name="approval_credentials")
    op.drop_table("approval_credentials")

    op.drop_index("ix_app_req_tenant_status", table_name="approval_requests")
    op.drop_index("ix_approval_requests_case_id", table_name="approval_requests")
    op.drop_index("ix_approval_requests_tenant_id", table_name="approval_requests")
    op.drop_table("approval_requests")

    op.drop_index("ix_pol_dec_tenant_case", table_name="policy_decisions")
    op.drop_index("ix_policy_decisions_case_id", table_name="policy_decisions")
    op.drop_index("ix_policy_decisions_tenant_id", table_name="policy_decisions")
    op.drop_table("policy_decisions")
