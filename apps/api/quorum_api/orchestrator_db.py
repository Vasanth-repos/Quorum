from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from quorum_api.db import Base, utcnow


class WorkflowRunRecord(Base):
    __tablename__ = "workflow_runs"

    workflow_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    case_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    thread_id: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(36), default="RUNNING", nullable=False)
    outcome_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    active_agent: Mapped[str] = mapped_column(String(32), default="intake", nullable=False)
    intent: Mapped[str | None] = mapped_column(String(64), nullable=True)
    priority: Mapped[str | None] = mapped_column(String(8), nullable=True)
    order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model_status: Mapped[str] = mapped_column(String(36), nullable=False)
    planner_model: Mapped[str] = mapped_column(String(120), nullable=False)
    worker_model: Mapped[str] = mapped_column(String(120), nullable=False)
    replan_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    token_budget: Mapped[int] = mapped_column(Integer, nullable=False)
    tool_calls_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tool_call_budget: Mapped[int] = mapped_column(Integer, nullable=False)
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cancelled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    customer_reply: Mapped[str | None] = mapped_column(Text, nullable=True)
    state_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    operational_events_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "status in ('RUNNING', 'AWAITING_CUSTOMER', 'AWAITING_APPROVAL', "
            "'PENDING_EXTERNAL_ACTION', 'VERIFIED_PARTIAL_COMPLETION', 'COMPLETED', "
            "'ESCALATED', 'CANCELLED', 'FAILED', 'DEGRADED_MODEL_UNAVAILABLE')",
            name="ck_wf_runs_status",
        ),
        Index("ix_wf_runs_tenant_case", "tenant_id", "case_id"),
    )
