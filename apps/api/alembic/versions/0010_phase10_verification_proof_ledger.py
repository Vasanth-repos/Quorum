"""Phase 10 independent verification proof receipts and hash-chained audit ledger."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_phase10_verification_proof_ledger"
down_revision = "0009_phase09_end_to_end_workflows"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audit_chain_entries",
        sa.Column("seq_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("entry_id", sa.String(length=64), nullable=False, unique=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("workflow_id", sa.String(length=64), nullable=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("actor_user_id", sa.String(length=64), nullable=True),
        sa.Column("actor_role", sa.String(length=32), nullable=True),
        sa.Column("payload_redacted_json", sa.JSON(), nullable=False),
        sa.Column("canonical_payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("prev_hash", sa.String(length=64), nullable=False),
        sa.Column("entry_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("created_at_iso", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_audit_chain_entries_tenant_id", "audit_chain_entries", ["tenant_id"])
    op.create_index("ix_audit_chain_entries_case_id", "audit_chain_entries", ["case_id"])
    op.create_index("ix_audit_chain_tenant_seq", "audit_chain_entries", ["tenant_id", "seq_id"])

    op.create_table(
        "audit_chain_checkpoints",
        sa.Column("checkpoint_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("through_seq_id", sa.Integer(), nullable=False),
        sa.Column("head_entry_id", sa.String(length=64), nullable=False),
        sa.Column("head_hash", sa.String(length=64), nullable=False),
        sa.Column("entry_count", sa.Integer(), nullable=False),
        sa.Column("checkpoint_hmac", sa.String(length=64), nullable=False),
        sa.Column("anchor_uri", sa.String(length=256), nullable=True),
        sa.Column("created_at_iso", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "through_seq_id", name="uq_audit_chk_tenant_seq"),
    )
    op.create_index("ix_audit_chain_checkpoints_tenant_id", "audit_chain_checkpoints", ["tenant_id"])

    op.create_table(
        "resolution_proof_receipts",
        sa.Column("receipt_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("workflow_id", sa.String(length=64), nullable=False, unique=True),
        sa.Column("action_id", sa.String(length=64), nullable=False),
        sa.Column("ticket_id", sa.String(length=64), nullable=True),
        sa.Column("proposed_action", sa.String(length=80), nullable=False),
        sa.Column("verification_outcome", sa.String(length=40), nullable=False),
        sa.Column("policy_pack", sa.String(length=80), nullable=False),
        sa.Column("policy_version", sa.String(length=64), nullable=False),
        sa.Column("clause_ids_json", sa.JSON(), nullable=False),
        sa.Column("approval_refs_json", sa.JSON(), nullable=False),
        sa.Column("source_identifiers_json", sa.JSON(), nullable=False),
        sa.Column("before_state_redacted_json", sa.JSON(), nullable=False),
        sa.Column("after_state_redacted_json", sa.JSON(), nullable=False),
        sa.Column("expected_postconditions_json", sa.JSON(), nullable=False),
        sa.Column("state_diff_json", sa.JSON(), nullable=False),
        sa.Column("compensation_json", sa.JSON(), nullable=False),
        sa.Column("unresolved_dependencies_json", sa.JSON(), nullable=False),
        sa.Column("poll_attempts", sa.Integer(), nullable=False),
        sa.Column("audit_seq_id", sa.Integer(), nullable=False),
        sa.Column("audit_entry_hash", sa.String(length=64), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "verification_outcome in ('VERIFIED_SUCCESS', 'PARTIAL_COMPLETION', "
            "'VERIFICATION_PENDING', 'STATE_MISMATCH', 'UNKNOWN_EXTERNAL_OUTCOME', 'VERIFICATION_FAILURE')",
            name="ck_proof_receipt_outcome",
        ),
    )
    op.create_index("ix_proof_receipt_tenant_case", "resolution_proof_receipts", ["tenant_id", "case_id"])
    op.create_index("ix_resolution_proof_receipts_tenant_id", "resolution_proof_receipts", ["tenant_id"])
    op.create_index("ix_resolution_proof_receipts_case_id", "resolution_proof_receipts", ["case_id"])


def downgrade() -> None:
    op.drop_table("resolution_proof_receipts")
    op.drop_table("audit_chain_checkpoints")
    op.drop_table("audit_chain_entries")
