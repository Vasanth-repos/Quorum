export type IntakeChannel = 'web_form' | 'chat' | 'email' | 'ticket_api';

export type TicketLifecycleStatus =
  | 'RECEIVED'
  | 'IDENTITY_REQUIRED'
  | 'AWAITING_CUSTOMER'
  | 'INVESTIGATING'
  | 'AWAITING_APPROVAL'
  | 'EXECUTING'
  | 'VERIFYING'
  | 'ESCALATED'
  | 'RESOLVED'
  | 'REOPENED';

export type IntentCategory =
  | 'damaged_item'
  | 'order_tracking'
  | 'refund'
  | 'account_access'
  | 'troubleshooting'
  | 'unknown';

export type UrgencyLevel = 'low' | 'medium' | 'high' | 'critical';
export type PriorityLevel = 'P1' | 'P2' | 'P3' | 'P4';
export type DuplicateAction = 'NONE' | 'AUTO_MERGE' | 'UNCERTAIN_REVIEW';
export type DuplicateReviewStatus = 'NONE' | 'PENDING_HUMAN_REVIEW' | 'MERGED' | 'REJECTED';

export interface AttachmentReference {
  attachment_id?: string | null;
  filename: string;
  content_type?: string | null;
  byte_size?: number | null;
  checksum_sha256?: string | null;
}

export interface CanonicalInboundMessage {
  tenant_id: string;
  channel: IntakeChannel;
  external_message_id: string;
  sender_ref: string;
  timestamp: string;
  conversation_ref: string;
  subject: string;
  text: string;
  attachment_refs: AttachmentReference[];
  raw_metadata: Record<string, unknown>;
}

export interface EvidenceReference {
  signal_type: string;
  rule_or_term: string;
  excerpt: string;
}

export interface ClassifierAgentOutput {
  primary_intent: IntentCategory;
  secondary_intents: IntentCategory[];
  is_multi_intent: boolean;
  urgency: UrgencyLevel;
  priority: PriorityLevel;
  risk_indicators: string[];
  prompt_injection_detected: boolean;
  confidence: number;
  evidence_refs: EvidenceReference[];
}
