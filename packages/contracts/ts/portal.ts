import type { IntakeChannel } from './intake';
import type { CustomerProofReceiptOut } from './proof';
import type { WorkflowOutcomeType, WorkflowStatus } from './workflow';

export type PortalApprovalState =
  | 'NOT_REQUIRED'
  | 'AWAITING_APPROVAL'
  | 'PARTIALLY_APPROVED'
  | 'APPROVED'
  | 'REJECTED'
  | 'EXPIRED';

export type PortalCaseCategory =
  | 'damaged_item'
  | 'order_tracking'
  | 'refund'
  | 'account_access'
  | 'troubleshooting';

export interface PortalAccountOut {
  user_id: string;
  customer_id: string;
  tenant_id: string;
  full_name: string;
  email_masked: string;
  phone_masked: string;
  email_verified: boolean;
  phone_verified: boolean;
  account_status: string;
  tier: string;
  otp_verified: boolean;
  otp_verified_at?: string | null;
}

export interface PortalOrderLineItem {
  sku: string;
  product_name: string;
  quantity: number;
  unit_price_minor: number;
  currency: string;
}

export interface PortalTrackingEventSummary {
  status: string;
  location: string;
  description: string;
  occurred_at: string;
}

export interface PortalShipmentSummary {
  tracking_id: string;
  carrier_name: string;
  shipment_status: string;
  last_scan_location: string;
  delivered_at?: string | null;
  exception_code?: string | null;
  recent_events: PortalTrackingEventSummary[];
}

export interface PortalReplacementSummary {
  replacement_id: string;
  order_id: string;
  sku: string;
  quantity: number;
  reason: string;
  status: string;
  tracking_id?: string | null;
  created_at: string;
}

export interface PortalRefundDraftSummary {
  refund_id: string;
  order_id: string;
  amount_minor: number;
  currency: string;
  status: string;
  funds_released: boolean;
  note: string;
}

export interface PortalOrderOut {
  order_id: string;
  order_status: string;
  total_minor: number;
  currency: string;
  shipping_city_region: string;
  delivered_at?: string | null;
  items: PortalOrderLineItem[];
  shipment?: PortalShipmentSummary | null;
  replacements: PortalReplacementSummary[];
  refund_drafts: PortalRefundDraftSummary[];
}

export interface PortalConversationMessage {
  message_id: string;
  sender_type: 'customer' | 'support' | 'system';
  channel: IntakeChannel;
  text: string;
  timestamp: string;
}

export interface PortalTimelineStep {
  step_id: string;
  timestamp: string;
  stage: string;
  status: string;
  title: string;
  detail: string;
}

export interface PortalAttachmentOut {
  attachment_id: string;
  filename: string;
  content_type: string;
  byte_size: number;
  scan_status: 'PENDING' | 'CLEAN' | 'QUARANTINED';
  created_at: string;
}

export interface PortalApprovalSummary {
  status: PortalApprovalState;
  requires_dual_approval: boolean;
  approvals_completed: number;
  approvals_required: number;
  summary: string;
}

export interface PortalVerifiedActionSummary {
  action_type: string;
  status: string;
  outcome_label: string;
  reference_id?: string | null;
  verified_at: string;
  state_diff: Record<string, unknown>;
  pending_external_note?: string | null;
}

export interface PortalEscalationSummary {
  escalated: boolean;
  reason: string;
  guidance: string;
  escalated_at?: string | null;
}

export interface PortalCaseFeedbackOut {
  feedback_id: string;
  rating: number;
  resolved_confirmed: boolean;
  comment: string;
  submitted_at: string;
}

export interface PortalCaseSummary {
  workflow_id: string;
  case_id: string;
  ticket_id?: string | null;
  status: WorkflowStatus;
  outcome_type?: WorkflowOutcomeType | null;
  intent?: string | null;
  subject: string;
  order_id?: string | null;
  clarification_needed: boolean;
  clarification_question?: string | null;
  approval_pending: boolean;
  has_proof_receipt: boolean;
  escalated: boolean;
  reopened_count: number;
  updated_at: string;
  created_at: string;
}

export interface PortalCaseDetail extends PortalCaseSummary {
  messages: PortalConversationMessage[];
  timeline: PortalTimelineStep[];
  attachments: PortalAttachmentOut[];
  approval_summary: PortalApprovalSummary;
  verified_actions: PortalVerifiedActionSummary[];
  proof_receipt?: CustomerProofReceiptOut | null;
  escalation_summary?: PortalEscalationSummary | null;
  feedback?: PortalCaseFeedbackOut | null;
  can_submit_clarification: boolean;
  can_reopen: boolean;
  customer_reply?: string | null;
  order?: PortalOrderOut | null;
}

export interface PortalCaseCreateRequest {
  order_id?: string | null;
  category: PortalCaseCategory;
  subject: string;
  message: string;
  channel: 'web_form' | 'chat';
  require_damage_evidence?: boolean;
}

export interface PortalClarificationRequest {
  message: string;
  order_id?: string | null;
  otp_challenge_id?: string | null;
  otp_code?: string | null;
  damage_evidence_provided?: boolean | null;
  troubleshooting_resolved?: boolean | null;
  hardware_fault_confirmed?: boolean | null;
}

export interface PortalFeedbackRequest {
  rating: number;
  resolved_confirmed: boolean;
  comment: string;
}

export interface PortalReopenRequest {
  reason: string;
}

export interface PortalWebSocketEvent {
  type: 'connected' | 'pong' | 'case_updated' | 'error';
  tenant_id?: string | null;
  customer_id?: string | null;
  workflow_id?: string | null;
  case_id?: string | null;
  ticket_id?: string | null;
  status?: string | null;
  outcome_type?: string | null;
  detail?: string | null;
  timestamp: string;
}
