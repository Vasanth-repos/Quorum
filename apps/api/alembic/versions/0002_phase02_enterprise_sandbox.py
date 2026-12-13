"""Phase 02 stateful enterprise sandbox schema.

Revision ID: 0002_phase02_enterprise_sandbox
Revises: 0001_phase01_foundation
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_phase02_enterprise_sandbox"
down_revision = "0001_phase01_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sandbox_idempotency_records",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("method", sa.String(length=16), nullable=False),
        sa.Column("path", sa.String(length=256), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("response_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "tenant_id", "idempotency_key", "method", "path", name="uq_sandbox_idem_tenant_key_op"
        ),
    )
    op.create_index("ix_sandbox_idem_lookup", "sandbox_idempotency_records", ["tenant_id", "idempotency_key"])

    op.create_table(
        "sandbox_crm_customers",
        sa.Column("customer_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("full_name", sa.String(length=140), nullable=False),
        sa.Column("email", sa.String(length=160), nullable=False),
        sa.Column("phone", sa.String(length=40), nullable=False),
        sa.Column("account_status", sa.String(length=24), nullable=False),
        sa.Column("tier", sa.String(length=32), nullable=False),
        sa.Column("verified_contacts", sa.JSON(), nullable=False),
        sa.Column("identity_refs", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "email", name="uq_sandbox_crm_tenant_email"),
        sa.CheckConstraint(
            "account_status in ('ACTIVE', 'SUSPENDED', 'LOCKED', 'CLOSED')",
            name="ck_sandbox_crm_account_status",
        ),
        sa.CheckConstraint("version >= 1", name="ck_sandbox_crm_version"),
    )
    op.create_index("ix_sandbox_crm_customers_tenant_id", "sandbox_crm_customers", ["tenant_id"])
    op.create_index("ix_sandbox_crm_tenant_phone", "sandbox_crm_customers", ["tenant_id", "phone"])

    op.create_table(
        "sandbox_oms_inventory",
        sa.Column("sku", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("product_name", sa.String(length=200), nullable=False),
        sa.Column("stock_on_hand", sa.Integer(), nullable=False),
        sa.Column("reserved_qty", sa.Integer(), nullable=False),
        sa.Column("unit_price_minor", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("stock_on_hand >= 0", name="ck_sandbox_inv_stock_nonneg"),
        sa.CheckConstraint("reserved_qty >= 0", name="ck_sandbox_inv_reserved_nonneg"),
        sa.CheckConstraint("unit_price_minor >= 0", name="ck_sandbox_inv_price_nonneg"),
        sa.CheckConstraint("length(currency) = 3", name="ck_sandbox_inv_currency_len"),
    )
    op.create_index("ix_sandbox_oms_inventory_tenant_id", "sandbox_oms_inventory", ["tenant_id"])

    op.create_table(
        "sandbox_oms_orders",
        sa.Column("order_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column(
            "customer_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_crm_customers.customer_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("order_status", sa.String(length=32), nullable=False),
        sa.Column("shipping_address", sa.Text(), nullable=False),
        sa.Column("total_minor", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("total_minor >= 0", name="ck_sandbox_order_total_nonneg"),
        sa.CheckConstraint("length(currency) = 3", name="ck_sandbox_order_currency_len"),
        sa.CheckConstraint(
            "order_status in ('PLACED', 'PACKED', 'DISPATCHED', 'DELIVERED', 'PARTIALLY_DELIVERED', 'RETURNED', 'CANCELLED')",
            name="ck_sandbox_order_status",
        ),
    )
    op.create_index("ix_sandbox_oms_orders_tenant_id", "sandbox_oms_orders", ["tenant_id"])
    op.create_index("ix_sandbox_oms_orders_tenant_cust", "sandbox_oms_orders", ["tenant_id", "customer_id"])

    op.create_table(
        "sandbox_oms_order_items",
        sa.Column("item_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column(
            "order_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_oms_orders.order_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "sku",
            sa.String(length=64),
            sa.ForeignKey("sandbox_oms_inventory.sku", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("product_name", sa.String(length=200), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price_minor", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_sandbox_order_item_qty_pos"),
        sa.CheckConstraint("unit_price_minor >= 0", name="ck_sandbox_order_item_price_nonneg"),
    )
    op.create_index("ix_sandbox_oms_order_items_tenant_id", "sandbox_oms_order_items", ["tenant_id"])
    op.create_index("ix_sandbox_order_items_order", "sandbox_oms_order_items", ["tenant_id", "order_id"])

    op.create_table(
        "sandbox_oms_replacements",
        sa.Column("replacement_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column(
            "order_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_oms_orders.order_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("ticket_id", sa.String(length=64), nullable=False),
        sa.Column(
            "customer_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_crm_customers.customer_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "sku",
            sa.String(length=64),
            sa.ForeignKey("sandbox_oms_inventory.sku", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("tracking_id", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "order_id", "sku", name="uq_sandbox_oms_replacement_order_sku"),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_sandbox_oms_replacement_idem"),
        sa.CheckConstraint("quantity > 0", name="ck_sandbox_replacement_qty_pos"),
        sa.CheckConstraint(
            "status in ('CREATED', 'DISPATCHED', 'DELIVERED', 'CANCELLED')",
            name="ck_sandbox_replacement_status",
        ),
    )
    op.create_index("ix_sandbox_oms_replacements_tenant_id", "sandbox_oms_replacements", ["tenant_id"])

    op.create_table(
        "sandbox_billing_invoices",
        sa.Column("invoice_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column(
            "order_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_oms_orders.order_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "customer_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_crm_customers.customer_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("amount_minor", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("payment_status", sa.String(length=32), nullable=False),
        sa.Column("transaction_ref", sa.String(length=128), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "order_id", name="uq_sandbox_billing_tenant_order"),
        sa.CheckConstraint("amount_minor >= 0", name="ck_sandbox_billing_amount_nonneg"),
        sa.CheckConstraint("length(currency) = 3", name="ck_sandbox_billing_currency_len"),
        sa.CheckConstraint(
            "payment_status in ('PENDING', 'PAID', 'PARTIALLY_REFUNDED', 'REFUNDED', 'VOID')",
            name="ck_sandbox_billing_status",
        ),
    )
    op.create_index("ix_sandbox_billing_invoices_tenant_id", "sandbox_billing_invoices", ["tenant_id"])

    op.create_table(
        "sandbox_carrier_shipments",
        sa.Column("tracking_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column(
            "order_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_oms_orders.order_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("carrier_name", sa.String(length=80), nullable=False),
        sa.Column("shipment_status", sa.String(length=32), nullable=False),
        sa.Column("last_scan_location", sa.String(length=200), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("estimated_delivery", sa.DateTime(timezone=True), nullable=True),
        sa.Column("exception_code", sa.String(length=64), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "order_id", name="uq_sandbox_carrier_tenant_order"),
        sa.CheckConstraint(
            "shipment_status in ('LABEL_CREATED', 'IN_TRANSIT', 'OUT_FOR_DELIVERY', 'DELIVERED', 'LOST_SUSPECTED', 'EXCEPTION', 'RETURNED_TO_SENDER')",
            name="ck_sandbox_carrier_status",
        ),
    )
    op.create_index("ix_sandbox_carrier_shipments_tenant_id", "sandbox_carrier_shipments", ["tenant_id"])

    op.create_table(
        "sandbox_carrier_events",
        sa.Column("event_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column(
            "tracking_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_carrier_shipments.tracking_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("location", sa.String(length=200), nullable=False),
        sa.Column("description", sa.String(length=400), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sandbox_carrier_events_tenant_id", "sandbox_carrier_events", ["tenant_id"])
    op.create_index(
        "ix_sandbox_carrier_events_tracking", "sandbox_carrier_events", ["tenant_id", "tracking_id"]
    )

    op.create_table(
        "sandbox_tickets",
        sa.Column("ticket_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column(
            "customer_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_crm_customers.customer_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "order_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_oms_orders.order_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "master_ticket_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_tickets.ticket_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("channel", sa.String(length=24), nullable=False),
        sa.Column("subject", sa.String(length=256), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("priority", sa.String(length=8), nullable=False),
        sa.Column("assigned_team", sa.String(length=64), nullable=False),
        sa.Column("assigned_agent", sa.String(length=64), nullable=True),
        sa.Column("sla_deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column("scenario_label", sa.String(length=64), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "channel in ('email', 'chat', 'web_form', 'ticket_api')",
            name="ck_sandbox_tkt_channel",
        ),
        sa.CheckConstraint(
            "status in ('RECEIVED', 'INVESTIGATING', 'AWAITING_CUSTOMER', 'AWAITING_APPROVAL', 'PENDING_SYSTEM_RECOVERY', 'RESOLVED', 'ESCALATED', 'CLOSED')",
            name="ck_sandbox_tkt_status",
        ),
        sa.CheckConstraint("priority in ('P1', 'P2', 'P3', 'P4')", name="ck_sandbox_tkt_priority"),
    )
    op.create_index("ix_sandbox_tickets_tenant_id", "sandbox_tickets", ["tenant_id"])
    op.create_index("ix_sandbox_tkt_tenant_status", "sandbox_tickets", ["tenant_id", "status"])
    op.create_index("ix_sandbox_tkt_tenant_scenario", "sandbox_tickets", ["tenant_id", "scenario_label"])

    op.create_table(
        "sandbox_ticket_messages",
        sa.Column("message_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column(
            "ticket_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_tickets.ticket_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("sender_type", sa.String(length=24), nullable=False),
        sa.Column("channel", sa.String(length=24), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sandbox_ticket_messages_tenant_id", "sandbox_ticket_messages", ["tenant_id"])
    op.create_index("ix_sandbox_tkt_msg_ticket", "sandbox_ticket_messages", ["tenant_id", "ticket_id"])

    op.create_table(
        "sandbox_ticket_status_history",
        sa.Column("history_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column(
            "ticket_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_tickets.ticket_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("from_status", sa.String(length=32), nullable=True),
        sa.Column("to_status", sa.String(length=32), nullable=False),
        sa.Column("actor", sa.String(length=120), nullable=False),
        sa.Column("reason", sa.String(length=400), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_sandbox_ticket_status_history_tenant_id", "sandbox_ticket_status_history", ["tenant_id"]
    )
    op.create_index("ix_sandbox_tkt_hist_ticket", "sandbox_ticket_status_history", ["tenant_id", "ticket_id"])

    op.create_table(
        "sandbox_payment_refund_drafts",
        sa.Column("refund_id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column(
            "invoice_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_billing_invoices.invoice_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "order_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_oms_orders.order_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "ticket_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_tickets.ticket_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "customer_id",
            sa.String(length=64),
            sa.ForeignKey("sandbox_crm_customers.customer_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("amount_minor", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("eligibility_ref", sa.String(length=128), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("requires_second_approver", sa.Boolean(), nullable=False),
        sa.Column("approver_1", sa.String(length=120), nullable=True),
        sa.Column("approver_2", sa.String(length=120), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "order_id", name="uq_sandbox_payment_refund_order"),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_sandbox_payment_refund_idem"),
        sa.CheckConstraint("amount_minor > 0", name="ck_sandbox_refund_amount_pos"),
        sa.CheckConstraint("length(currency) = 3", name="ck_sandbox_refund_currency_len"),
        sa.CheckConstraint(
            "status in ('DRAFT', 'APPROVED_FOR_EXTERNAL_RELEASE', 'CANCELLED', 'EXTERNALLY_SETTLED')",
            name="ck_sandbox_refund_status",
        ),
    )
    op.create_index(
        "ix_sandbox_payment_refund_drafts_tenant_id", "sandbox_payment_refund_drafts", ["tenant_id"]
    )


def downgrade() -> None:
    op.drop_table("sandbox_payment_refund_drafts")
    op.drop_table("sandbox_ticket_status_history")
    op.drop_table("sandbox_ticket_messages")
    op.drop_table("sandbox_tickets")
    op.drop_table("sandbox_carrier_events")
    op.drop_table("sandbox_carrier_shipments")
    op.drop_table("sandbox_billing_invoices")
    op.drop_table("sandbox_oms_replacements")
    op.drop_table("sandbox_oms_order_items")
    op.drop_table("sandbox_oms_orders")
    op.drop_table("sandbox_oms_inventory")
    op.drop_table("sandbox_crm_customers")
    op.drop_table("sandbox_idempotency_records")
