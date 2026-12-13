export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface CRMCustomerOut {
  customer_id: string;
  tenant_id: string;
  full_name: string;
  email: string;
  phone: string;
  account_status: 'ACTIVE' | 'SUSPENDED' | 'LOCKED' | 'CLOSED';
  tier: string;
  verified_contacts: Record<string, unknown>;
  identity_refs: Record<string, unknown>;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface OMSOrderOut {
  order_id: string;
  tenant_id: string;
  customer_id: string;
  order_status:
    | 'PLACED'
    | 'PACKED'
    | 'DISPATCHED'
    | 'DELIVERED'
    | 'PARTIALLY_DELIVERED'
    | 'RETURNED'
    | 'CANCELLED';
  shipping_address: string;
  total_minor: number;
  currency: string;
  delivered_at?: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface BillingInvoiceOut {
  invoice_id: string;
  tenant_id: string;
  order_id: string;
  customer_id: string;
  amount_minor: number;
  currency: string;
  payment_status: 'PENDING' | 'PAID' | 'PARTIALLY_REFUNDED' | 'REFUNDED' | 'VOID';
  transaction_ref: string;
  issued_at: string;
  version: number;
}

export interface CarrierShipmentOut {
  tracking_id: string;
  tenant_id: string;
  order_id: string;
  carrier_name: string;
  shipment_status:
    | 'LABEL_CREATED'
    | 'IN_TRANSIT'
    | 'OUT_FOR_DELIVERY'
    | 'DELIVERED'
    | 'LOST_SUSPECTED'
    | 'EXCEPTION'
    | 'RETURNED_TO_SENDER';
  last_scan_location: string;
  delivered_at?: string | null;
  estimated_delivery?: string | null;
  exception_code?: string | null;
  version: number;
  updated_at: string;
}

export interface PaymentRefundDraftOut {
  refund_id: string;
  tenant_id: string;
  invoice_id: string;
  order_id: string;
  ticket_id: string;
  customer_id: string;
  amount_minor: number;
  currency: string;
  eligibility_ref: string;
  reason: string;
  status: 'DRAFT' | 'APPROVED_FOR_EXTERNAL_RELEASE' | 'CANCELLED' | 'EXTERNALLY_SETTLED';
  requires_second_approver: boolean;
  approver_1?: string | null;
  approver_2?: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}
