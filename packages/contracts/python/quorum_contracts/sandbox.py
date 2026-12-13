from __future__ import annotations

from datetime import datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")

CurrencyCode = Literal["INR", "USD", "EUR"]
CustomerAccountStatus = Literal["ACTIVE", "SUSPENDED", "LOCKED", "CLOSED"]
OrderStatus = Literal[
    "PLACED",
    "PACKED",
    "DISPATCHED",
    "DELIVERED",
    "PARTIALLY_DELIVERED",
    "RETURNED",
    "CANCELLED",
]
ReplacementStatus = Literal["CREATED", "DISPATCHED", "DELIVERED", "CANCELLED"]
InvoicePaymentStatus = Literal["PENDING", "PAID", "PARTIALLY_REFUNDED", "REFUNDED", "VOID"]
ShipmentStatus = Literal[
    "LABEL_CREATED",
    "IN_TRANSIT",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "LOST_SUSPECTED",
    "EXCEPTION",
    "RETURNED_TO_SENDER",
]
TicketChannel = Literal["email", "chat", "web_form", "ticket_api"]
TicketStatus = Literal[
    "RECEIVED",
    "INVESTIGATING",
    "AWAITING_CUSTOMER",
    "AWAITING_APPROVAL",
    "PENDING_SYSTEM_RECOVERY",
    "RESOLVED",
    "ESCALATED",
    "CLOSED",
]
TicketPriority = Literal["P1", "P2", "P3", "P4"]
RefundDraftStatus = Literal["DRAFT", "APPROVED_FOR_EXTERNAL_RELEASE", "CANCELLED", "EXTERNALLY_SETTLED"]


class PaginatedResponse(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


# --- 1. CRM ---
class CRMCustomerOut(BaseModel):
    customer_id: str
    tenant_id: str
    full_name: str
    email: str
    phone: str
    account_status: CustomerAccountStatus
    tier: str
    verified_contacts: dict[str, Any]
    identity_refs: dict[str, Any]
    version: int
    created_at: datetime
    updated_at: datetime


class CRMCustomerStatusUpdate(BaseModel):
    account_status: CustomerAccountStatus
    expected_version: int = Field(..., ge=1)
    reason: str = Field(..., min_length=3, max_length=300)


# --- 2. OMS ---
class OMSOrderItemOut(BaseModel):
    item_id: str
    sku: str
    product_name: str
    quantity: int
    unit_price_minor: int
    currency: str


class OMSOrderOut(BaseModel):
    order_id: str
    tenant_id: str
    customer_id: str
    order_status: OrderStatus
    shipping_address: str
    total_minor: int
    currency: str
    delivered_at: datetime | None = None
    items: list[OMSOrderItemOut] = Field(default_factory=list)
    version: int
    created_at: datetime
    updated_at: datetime


class OMSInventoryOut(BaseModel):
    sku: str
    tenant_id: str
    product_name: str
    stock_on_hand: int
    reserved_qty: int
    unit_price_minor: int
    currency: str
    version: int


class OMSAddressUpdateRequest(BaseModel):
    shipping_address: str = Field(..., min_length=5, max_length=400)
    expected_version: int = Field(..., ge=1)


class OMSReplacementCreateRequest(BaseModel):
    order_id: str
    ticket_id: str
    customer_id: str
    sku: str
    quantity: int = Field(default=1, ge=1, le=10)
    reason: str = Field(..., min_length=3, max_length=500)


class OMSReplacementOut(BaseModel):
    replacement_id: str
    tenant_id: str
    order_id: str
    ticket_id: str
    customer_id: str
    sku: str
    quantity: int
    reason: str
    status: ReplacementStatus
    tracking_id: str
    version: int
    created_at: datetime
    updated_at: datetime


# --- 3. Billing ---
class BillingInvoiceOut(BaseModel):
    invoice_id: str
    tenant_id: str
    order_id: str
    customer_id: str
    amount_minor: int
    currency: str
    payment_status: InvoicePaymentStatus
    transaction_ref: str
    issued_at: datetime
    version: int


class BillingStatusUpdateRequest(BaseModel):
    payment_status: InvoicePaymentStatus
    expected_version: int = Field(..., ge=1)


# --- 4. Carrier ---
class CarrierTrackingEventOut(BaseModel):
    event_id: str
    tracking_id: str
    status: ShipmentStatus
    location: str
    description: str
    occurred_at: datetime


class CarrierShipmentOut(BaseModel):
    tracking_id: str
    tenant_id: str
    order_id: str
    carrier_name: str
    shipment_status: ShipmentStatus
    last_scan_location: str
    delivered_at: datetime | None = None
    estimated_delivery: datetime | None = None
    exception_code: str | None = None
    events: list[CarrierTrackingEventOut] = Field(default_factory=list)
    version: int
    updated_at: datetime


class CarrierEventAppendRequest(BaseModel):
    status: ShipmentStatus
    location: str = Field(..., min_length=2, max_length=200)
    description: str = Field(..., min_length=2, max_length=400)
    exception_code: str | None = None
    expected_version: int = Field(..., ge=1)


# --- 5. Ticketing ---
class TicketMessageOut(BaseModel):
    message_id: str
    sender_type: str
    channel: TicketChannel
    body: str
    created_at: datetime


class TicketHistoryOut(BaseModel):
    history_id: str
    from_status: str | None = None
    to_status: str
    actor: str
    reason: str
    changed_at: datetime


class SandboxTicketOut(BaseModel):
    ticket_id: str
    tenant_id: str
    customer_id: str | None = None
    order_id: str | None = None
    master_ticket_id: str | None = None
    channel: TicketChannel
    subject: str
    status: TicketStatus
    priority: TicketPriority
    assigned_team: str
    assigned_agent: str | None = None
    sla_deadline: datetime
    scenario_label: str | None = None
    messages: list[TicketMessageOut] = Field(default_factory=list)
    status_history: list[TicketHistoryOut] = Field(default_factory=list)
    version: int
    created_at: datetime
    updated_at: datetime


class SandboxTicketCreateRequest(BaseModel):
    customer_id: str | None = None
    order_id: str | None = None
    master_ticket_id: str | None = None
    channel: TicketChannel = "web_form"
    subject: str = Field(..., min_length=2, max_length=256)
    message: str = Field(..., min_length=1, max_length=4000)
    priority: TicketPriority = "P3"
    assigned_team: str = "triage-queue"
    scenario_label: str | None = None


class SandboxTicketTransitionRequest(BaseModel):
    to_status: TicketStatus
    actor: str = Field(..., min_length=2, max_length=120)
    reason: str = Field(..., min_length=2, max_length=400)
    assigned_team: str | None = None
    assigned_agent: str | None = None
    expected_version: int = Field(..., ge=1)


# --- 6. Payments (Drafts Only — No Automatic Fund Release) ---
class RefundEligibilityOut(BaseModel):
    order_id: str
    invoice_id: str
    eligible: bool
    max_refundable_minor: int
    currency: str
    reason: str


class PaymentRefundDraftCreateRequest(BaseModel):
    order_id: str
    invoice_id: str
    ticket_id: str
    customer_id: str
    amount_minor: int = Field(..., gt=0)
    currency: CurrencyCode = "INR"
    reason: str = Field(..., min_length=3, max_length=500)
    requires_second_approver: bool = False


class PaymentRefundDraftOut(BaseModel):
    refund_id: str
    tenant_id: str
    invoice_id: str
    order_id: str
    ticket_id: str
    customer_id: str
    amount_minor: int
    currency: str
    eligibility_ref: str
    reason: str
    status: RefundDraftStatus
    requires_second_approver: bool
    approver_1: str | None = None
    approver_2: str | None = None
    version: int
    created_at: datetime
    updated_at: datetime


class PaymentRefundDraftTransitionRequest(BaseModel):
    status: Literal["APPROVED_FOR_EXTERNAL_RELEASE", "CANCELLED"]
    approver_id: str = Field(..., min_length=2, max_length=120)
    second_approver_id: str | None = None
    expected_version: int = Field(..., ge=1)
