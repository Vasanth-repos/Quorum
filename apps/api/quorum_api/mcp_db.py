from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from quorum_api.db import Base, utcnow


class MCPOperationRecord(Base):
    __tablename__ = "mcp_operations"

    operation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    case_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    workflow_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    agent_id: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(80), nullable=False)
    risk_tier: Mapped[str] = mapped_column(String(4), nullable=False)
    policy_decision_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approval_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    request_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    redacted_input_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    redacted_output_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    verification_strategy: Mapped[str] = mapped_column(String(64), nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "tool_name", "idempotency_key", name="uq_mcp_op_tenant_tool_idem"),
        CheckConstraint("risk_tier in ('T0', 'T1', 'T2')", name="ck_mcp_op_tier"),
        CheckConstraint(
            "status in ('SUCCEEDED', 'DENIED', 'FAILED', 'OUTCOME_UNCERTAIN', 'RECONCILED')",
            name="ck_mcp_op_status",
        ),
        Index("ix_mcp_op_tenant_case_wf", "tenant_id", "case_id", "workflow_id"),
    )
