from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from quorum_api.db import Base, utcnow


class ConnectorConfigRecord(Base):
    __tablename__ = "connector_configs"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "domain",
            "provider",
            "environment_mode",
            name="uq_connector_tenant_domain_prov_env",
        ),
    )

    connector_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    domain: Mapped[str] = mapped_column(String(32), index=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    environment_mode: Mapped[str] = mapped_column(String(16), default="sandbox")
    api_version: Mapped[str] = mapped_column(String(32))
    base_url: Mapped[str] = mapped_column(String(512))
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active_for_domain: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    granted_scopes_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    encrypted_credentials: Mapped[str | None] = mapped_column(Text, nullable=True)
    credential_hints_json: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    capability_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    health_status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    last_health_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_health_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_sync_cursor: Mapped[str | None] = mapped_column(String(256), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ConnectorWebhookEventRecord(Base):
    __tablename__ = "connector_webhook_events"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "provider",
            "external_event_id",
            name="uq_webhook_tenant_provider_event",
        ),
    )

    webhook_event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    connector_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    domain: Mapped[str] = mapped_column(String(32))
    external_event_id: Mapped[str] = mapped_column(String(160), index=True)
    event_type: Mapped[str] = mapped_column(String(96))
    signature_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    replay_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payload_hash: Mapped[str] = mapped_column(String(64))
    redacted_summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    processing_status: Mapped[str] = mapped_column(String(24), default="RECEIVED", index=True)
    linked_ticket_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    linked_workflow_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ConnectorSyncRunRecord(Base):
    __tablename__ = "connector_sync_runs"

    sync_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    connector_id: Mapped[str] = mapped_column(String(64), index=True)
    domain: Mapped[str] = mapped_column(String(32))
    provider: Mapped[str] = mapped_column(String(32))
    sync_type: Mapped[str] = mapped_column(String(32), default="INCREMENTAL_PULL")
    status: Mapped[str] = mapped_column(String(24), default="RUNNING")
    cursor_before: Mapped[str | None] = mapped_column(String(256), nullable=True)
    cursor_after: Mapped[str | None] = mapped_column(String(256), nullable=True)
    records_fetched: Mapped[int] = mapped_column(Integer, default=0)
    cases_created: Mapped[int] = mapped_column(Integer, default=0)
    cases_updated: Mapped[int] = mapped_column(Integer, default=0)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
