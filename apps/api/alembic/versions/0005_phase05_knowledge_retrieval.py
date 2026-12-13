"""Phase 05 tenant-isolated knowledge platform and retrieval schema.

Revision ID: 0005_phase05_knowledge_retrieval
Revises: 0004_phase04_omnichannel_intake
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_phase05_knowledge_retrieval"
down_revision = "0004_phase04_omnichannel_intake"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "kb_documents",
        sa.Column("document_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("doc_key", sa.String(length=128), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("source_format", sa.String(length=16), nullable=False),
        sa.Column("access_level", sa.String(length=24), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("policy_version", sa.String(length=64), nullable=False),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("raw_normalized_text", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("is_synthetic_policy", sa.Boolean(), nullable=False),
        sa.Column("clause_ids_json", sa.JSON(), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("embedding_provider", sa.String(length=64), nullable=False),
        sa.Column("injection_flagged", sa.Boolean(), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "doc_key", "version_number", name="uq_kb_doc_tenant_key_ver"),
        sa.CheckConstraint("source_format in ('pdf', 'markdown', 'text', 'html')", name="ck_kb_doc_format"),
        sa.CheckConstraint(
            "category in ('support_policy', 'product_manual', 'troubleshooting_guide', 'faq', 'operational_procedure')",
            name="ck_kb_doc_category",
        ),
        sa.CheckConstraint(
            "access_level in ('public', 'customer', 'internal', 'restricted')",
            name="ck_kb_doc_access",
        ),
        sa.CheckConstraint(
            "status in ('ACTIVE', 'SUPERSEDED', 'EXPIRED', 'DELETED')",
            name="ck_kb_doc_status",
        ),
    )
    op.create_index("ix_kb_documents_tenant_id", "kb_documents", ["tenant_id"])
    op.create_index("ix_kb_doc_tenant_status", "kb_documents", ["tenant_id", "status", "access_level"])
    op.create_index("ix_kb_doc_tenant_key_hash", "kb_documents", ["tenant_id", "doc_key", "content_hash"])

    op.create_table(
        "kb_chunks",
        sa.Column("chunk_id", sa.String(length=64), primary_key=True),
        sa.Column(
            "document_id",
            sa.String(length=64),
            sa.ForeignKey("kb_documents.document_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("access_level", sa.String(length=24), nullable=False),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("clause_id", sa.String(length=64), nullable=True),
        sa.Column("section_title", sa.String(length=256), nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("content_text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("tokens_json", sa.JSON(), nullable=False),
        sa.Column("embedding_json", sa.JSON(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "access_level in ('public', 'customer', 'internal', 'restricted')",
            name="ck_kb_chk_access",
        ),
        sa.CheckConstraint(
            "status in ('ACTIVE', 'SUPERSEDED', 'EXPIRED', 'DELETED')",
            name="ck_kb_chk_status",
        ),
    )
    op.create_index("ix_kb_chunks_tenant_id", "kb_chunks", ["tenant_id"])
    op.create_index("ix_kb_chk_prefilter", "kb_chunks", ["tenant_id", "status", "access_level"])
    op.create_index("ix_kb_chk_clause", "kb_chunks", ["tenant_id", "clause_id"])
    op.create_index("ix_kb_chk_doc", "kb_chunks", ["document_id", "chunk_index"])


def downgrade() -> None:
    op.drop_index("ix_kb_chk_doc", table_name="kb_chunks")
    op.drop_index("ix_kb_chk_clause", table_name="kb_chunks")
    op.drop_index("ix_kb_chk_prefilter", table_name="kb_chunks")
    op.drop_index("ix_kb_chunks_tenant_id", table_name="kb_chunks")
    op.drop_table("kb_chunks")

    op.drop_index("ix_kb_doc_tenant_key_hash", table_name="kb_documents")
    op.drop_index("ix_kb_doc_tenant_status", table_name="kb_documents")
    op.drop_index("ix_kb_documents_tenant_id", table_name="kb_documents")
    op.drop_table("kb_documents")
