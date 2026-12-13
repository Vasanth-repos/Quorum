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


class SandboxIdempotencyRecord(Base):
    __tablename__ = "sandbox_idempotency_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    path: Mapped[str] = mapped_column(String(256), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "idempotency_key", "method", "path", name="uq_sandbox_idem_tenant_key_op"
        ),
        Index("ix_sandbox_idem_lookup", "tenant_id", "idempotency_key"),
    )


class SandboxCRMCustomer(Base):
    __tablename__ = "sandbox_crm_customers"

    customer_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(140), nullable=False)
    email: Mapped[str] = mapped_column(String(160), nullable=False)
    phone: Mapped[str] = mapped_column(String(40), nullable=False)
    account_status: Mapped[str] = mapped_column(String(24), default="ACTIVE", nullable=False)
    tier: Mapped[str] = mapped_column(String(32), default="standard", nullable=False)
    verified_contacts: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    identity_refs: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "email", name="uq_sandbox_crm_tenant_email"),
        CheckConstraint(
            "account_status in ('ACTIVE', 'SUSPENDED', 'LOCKED', 'CLOSED')",
            name="ck_sandbox_crm_account_status",
        ),
        CheckConstraint("version >= 1", name="ck_sandbox_crm_version"),
        Index("ix_sandbox_crm_tenant_phone", "tenant_id", "phone"),
    )


class SandboxOMSInventory(Base):
    __tablename__ = "sandbox_oms_inventory"

    sku: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    product_name: Mapped[str] = mapped_column(String(200), nullable=False)
    stock_on_hand: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reserved_qty: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unit_price_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint("stock_on_hand >= 0", name="ck_sandbox_inv_stock_nonneg"),
        CheckConstraint("reserved_qty >= 0", name="ck_sandbox_inv_reserved_nonneg"),
        CheckConstraint("unit_price_minor >= 0", name="ck_sandbox_inv_price_nonneg"),
        CheckConstraint("length(currency) = 3", name="ck_sandbox_inv_currency_len"),
    )


class SandboxOMSOrder(Base):
    __tablename__ = "sandbox_oms_orders"

    order_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("sandbox_crm_customers.customer_id", ondelete="RESTRICT"), nullable=False
    )
    order_status: Mapped[str] = mapped_column(String(32), default="PLACED", nullable=False)
    shipping_address: Mapped[str] = mapped_column(Text, nullable=False)
    total_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint("total_minor >= 0", name="ck_sandbox_order_total_nonneg"),
        CheckConstraint("length(currency) = 3", name="ck_sandbox_order_currency_len"),
        CheckConstraint(
            "order_status in ('PLACED', 'PACKED', 'DISPATCHED', 'DELIVERED', 'PARTIALLY_DELIVERED', 'RETURNED', 'CANCELLED')",
            name="ck_sandbox_order_status",
        ),
        Index("ix_sandbox_oms_orders_tenant_cust", "tenant_id", "customer_id"),
    )


class SandboxOMSOrderItem(Base):
    __tablename__ = "sandbox_oms_order_items"

    item_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    order_id: Mapped[str] = mapped_column(
        ForeignKey("sandbox_oms_orders.order_id", ondelete="CASCADE"), nullable=False
    )
    sku: Mapped[str] = mapped_column(
        ForeignKey("sandbox_oms_inventory.sku", ondelete="RESTRICT"), nullable=False
    )
    product_name: Mapped[str] = mapped_column(String(200), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    unit_price_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)

    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_sandbox_order_item_qty_pos"),
        CheckConstraint("unit_price_minor >= 0", name="ck_sandbox_order_item_price_nonneg"),
        Index("ix_sandbox_order_items_order", "tenant_id", "order_id"),
    )


class SandboxOMSReplacement(Base):
    __tablename__ = "sandbox_oms_replacements"

    replacement_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    order_id: Mapped[str] = mapped_column(
        ForeignKey("sandbox_oms_orders.order_id", ondelete="RESTRICT"), nullable=False
    )
    ticket_id: Mapped[str] = mapped_column(String(64), nullable=False)
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("sandbox_crm_customers.customer_id", ondelete="RESTRICT"), nullable=False
    )
    sku: Mapped[str] = mapped_column(
        ForeignKey("sandbox_oms_inventory.sku", ondelete="RESTRICT"), nullable=False
    )
    quantity: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="CREATED", nullable=False)
    tracking_id: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "order_id", "sku", name="uq_sandbox_oms_replacement_order_sku"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_sandbox_oms_replacement_idem"),
        CheckConstraint("quantity > 0", name="ck_sandbox_replacement_qty_pos"),
        CheckConstraint(
            "status in ('CREATED', 'DISPATCHED', 'DELIVERED', 'CANCELLED')",
            name="ck_sandbox_replacement_status",
        ),
    )


class SandboxBillingInvoice(Base):
    __tablename__ = "sandbox_billing_invoices"

    invoice_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    order_id: Mapped[str] = mapped_column(
        ForeignKey("sandbox_oms_orders.order_id", ondelete="RESTRICT"), nullable=False
    )
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("sandbox_crm_customers.customer_id", ondelete="RESTRICT"), nullable=False
    )
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    payment_status: Mapped[str] = mapped_column(String(32), default="PAID", nullable=False)
    transaction_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "order_id", name="uq_sandbox_billing_tenant_order"),
        CheckConstraint("amount_minor >= 0", name="ck_sandbox_billing_amount_nonneg"),
        CheckConstraint("length(currency) = 3", name="ck_sandbox_billing_currency_len"),
        CheckConstraint(
            "payment_status in ('PENDING', 'PAID', 'PARTIALLY_REFUNDED', 'REFUNDED', 'VOID')",
            name="ck_sandbox_billing_status",
        ),
    )


class SandboxCarrierShipment(Base):
    __tablename__ = "sandbox_carrier_shipments"

    tracking_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    order_id: Mapped[str] = mapped_column(
        ForeignKey("sandbox_oms_orders.order_id", ondelete="RESTRICT"), nullable=False
    )
    carrier_name: Mapped[str] = mapped_column(String(80), nullable=False)
    shipment_status: Mapped[str] = mapped_column(String(32), nullable=False)
    last_scan_location: Mapped[str] = mapped_column(String(200), nullable=False)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    estimated_delivery: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    exception_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "order_id", name="uq_sandbox_carrier_tenant_order"),
        CheckConstraint(
            "shipment_status in ('LABEL_CREATED', 'IN_TRANSIT', 'OUT_FOR_DELIVERY', 'DELIVERED', 'LOST_SUSPECTED', 'EXCEPTION', 'RETURNED_TO_SENDER')",
            name="ck_sandbox_carrier_status",
        ),
    )


class SandboxCarrierEvent(Base):
    __tablename__ = "sandbox_carrier_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    tracking_id: Mapped[str] = mapped_column(
        ForeignKey("sandbox_carrier_shipments.tracking_id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    location: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(String(400), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (Index("ix_sandbox_carrier_events_tracking", "tenant_id", "tracking_id"),)


class SandboxTicket(Base):
    __tablename__ = "sandbox_tickets"

    ticket_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    customer_id: Mapped[str | None] = mapped_column(
        ForeignKey("sandbox_crm_customers.customer_id", ondelete="SET NULL"), nullable=True
    )
    order_id: Mapped[str | None] = mapped_column(
        ForeignKey("sandbox_oms_orders.order_id", ondelete="SET NULL"), nullable=True
    )
    master_ticket_id: Mapped[str | None] = mapped_column(
        ForeignKey("sandbox_tickets.ticket_id", ondelete="SET NULL"), nullable=True
    )
    channel: Mapped[str] = mapped_column(String(24), nullable=False)
    subject: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="RECEIVED", nullable=False)
    priority: Mapped[str] = mapped_column(String(8), default="P3", nullable=False)
    assigned_team: Mapped[str] = mapped_column(String(64), default="triage-queue", nullable=False)
    assigned_agent: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sla_deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    scenario_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "channel in ('email', 'chat', 'web_form', 'ticket_api')", name="ck_sandbox_tkt_channel"
        ),
        CheckConstraint(
            "status in ('RECEIVED', 'INVESTIGATING', 'AWAITING_CUSTOMER', 'AWAITING_APPROVAL', 'PENDING_SYSTEM_RECOVERY', 'RESOLVED', 'ESCALATED', 'CLOSED')",
            name="ck_sandbox_tkt_status",
        ),
        CheckConstraint("priority in ('P1', 'P2', 'P3', 'P4')", name="ck_sandbox_tkt_priority"),
        Index("ix_sandbox_tkt_tenant_status", "tenant_id", "status"),
        Index("ix_sandbox_tkt_tenant_scenario", "tenant_id", "scenario_label"),
    )


class SandboxTicketMessage(Base):
    __tablename__ = "sandbox_ticket_messages"

    message_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    ticket_id: Mapped[str] = mapped_column(
        ForeignKey("sandbox_tickets.ticket_id", ondelete="CASCADE"), nullable=False
    )
    sender_type: Mapped[str] = mapped_column(String(24), nullable=False)
    channel: Mapped[str] = mapped_column(String(24), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (Index("ix_sandbox_tkt_msg_ticket", "tenant_id", "ticket_id"),)


class SandboxTicketStatusHistory(Base):
    __tablename__ = "sandbox_ticket_status_history"

    history_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    ticket_id: Mapped[str] = mapped_column(
        ForeignKey("sandbox_tickets.ticket_id", ondelete="CASCADE"), nullable=False
    )
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor: Mapped[str] = mapped_column(String(120), nullable=False)
    reason: Mapped[str] = mapped_column(String(400), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (Index("ix_sandbox_tkt_hist_ticket", "tenant_id", "ticket_id"),)


class SandboxPaymentRefundDraft(Base):
    __tablename__ = "sandbox_payment_refund_drafts"

    refund_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    invoice_id: Mapped[str] = mapped_column(
        ForeignKey("sandbox_billing_invoices.invoice_id", ondelete="RESTRICT"), nullable=False
    )
    order_id: Mapped[str] = mapped_column(
        ForeignKey("sandbox_oms_orders.order_id", ondelete="RESTRICT"), nullable=False
    )
    ticket_id: Mapped[str] = mapped_column(
        ForeignKey("sandbox_tickets.ticket_id", ondelete="RESTRICT"), nullable=False
    )
    customer_id: Mapped[str] = mapped_column(
        ForeignKey("sandbox_crm_customers.customer_id", ondelete="RESTRICT"), nullable=False
    )
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    eligibility_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="DRAFT", nullable=False)
    requires_second_approver: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    approver_1: Mapped[str | None] = mapped_column(String(120), nullable=True)
    approver_2: Mapped[str | None] = mapped_column(String(120), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        UniqueConstraint("tenant_id", "order_id", name="uq_sandbox_payment_refund_order"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_sandbox_payment_refund_idem"),
        CheckConstraint("amount_minor > 0", name="ck_sandbox_refund_amount_pos"),
        CheckConstraint("length(currency) = 3", name="ck_sandbox_refund_currency_len"),
        CheckConstraint(
            "status in ('DRAFT', 'APPROVED_FOR_EXTERNAL_RELEASE', 'CANCELLED', 'EXTERNALLY_SETTLED')",
            name="ck_sandbox_refund_status",
        ),
    )
