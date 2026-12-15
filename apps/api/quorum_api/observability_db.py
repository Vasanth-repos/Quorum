from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from quorum_api.db import Base, utcnow


class TenantModelBudgetRecord(Base):
    """Per-tenant configurable model token and USD cost budgets."""

    __tablename__ = "tenant_model_budgets"

    tenant_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    daily_token_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=500000)
    daily_cost_limit_usd: Mapped[float] = mapped_column(Float, nullable=False, default=25.0)
    updated_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class TenantModelUsageRecord(Base):
    """Per-tenant daily aggregated LLM token and estimated cost ledger."""

    __tablename__ = "tenant_model_usage"
    __table_args__ = (
        UniqueConstraint("tenant_id", "window_date", name="uq_tenant_model_usage_day"),
        Index("ix_tenant_model_usage_tenant_day", "tenant_id", "window_date"),
    )

    usage_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    window_date: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    tokens_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    request_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    alert_emitted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class TelemetryTraceRecord(Base):
    """Redacted, retention-managed agent & LLM telemetry span record (Langfuse backup/audit)."""

    __tablename__ = "telemetry_traces"
    __table_args__ = (
        Index("ix_telemetry_traces_tenant_created", "tenant_id", "created_at"),
        Index("ix_telemetry_traces_corr", "correlation_id"),
    )

    trace_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    case_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    workflow_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    agent_name: Mapped[str] = mapped_column(String(64), nullable=False)
    model_id: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    tokens_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    sampled_for_export: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    exported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    redacted_input_preview: Mapped[str] = mapped_column(Text, nullable=False, default="")
    redacted_output_preview: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
