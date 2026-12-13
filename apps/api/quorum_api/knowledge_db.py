from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from quorum_api.db import Base, utcnow


class KBDocumentRecord(Base):
    __tablename__ = "kb_documents"

    document_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    doc_key: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    source_format: Mapped[str] = mapped_column(String(16), nullable=False)
    access_level: Mapped[str] = mapped_column(String(24), default="internal", nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    raw_normalized_text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="ACTIVE", nullable=False)
    is_synthetic_policy: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    clause_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    embedding_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    injection_flagged: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "doc_key", "version_number", name="uq_kb_doc_tenant_key_ver"),
        CheckConstraint(
            "source_format in ('pdf', 'markdown', 'text', 'html')",
            name="ck_kb_doc_format",
        ),
        CheckConstraint(
            "category in ('support_policy', 'product_manual', 'troubleshooting_guide', 'faq', 'operational_procedure')",
            name="ck_kb_doc_category",
        ),
        CheckConstraint(
            "access_level in ('public', 'customer', 'internal', 'restricted')",
            name="ck_kb_doc_access",
        ),
        CheckConstraint(
            "status in ('ACTIVE', 'SUPERSEDED', 'EXPIRED', 'DELETED')",
            name="ck_kb_doc_status",
        ),
        Index("ix_kb_doc_tenant_status", "tenant_id", "status", "access_level"),
        Index("ix_kb_doc_tenant_key_hash", "tenant_id", "doc_key", "content_hash"),
    )


class KBChunkRecord(Base):
    __tablename__ = "kb_chunks"

    chunk_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("kb_documents.document_id", ondelete="CASCADE"), nullable=False
    )
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    access_level: Mapped[str] = mapped_column(String(24), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    clause_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    section_title: Mapped[str | None] = mapped_column(String(256), nullable=True)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    tokens_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    embedding_json: Mapped[list[float]] = mapped_column(JSON, default=list, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "access_level in ('public', 'customer', 'internal', 'restricted')",
            name="ck_kb_chk_access",
        ),
        CheckConstraint(
            "status in ('ACTIVE', 'SUPERSEDED', 'EXPIRED', 'DELETED')",
            name="ck_kb_chk_status",
        ),
        Index("ix_kb_chk_prefilter", "tenant_id", "status", "access_level"),
        Index("ix_kb_chk_clause", "tenant_id", "clause_id"),
        Index("ix_kb_chk_doc", "document_id", "chunk_index"),
    )
