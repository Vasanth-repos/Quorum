export type VerificationOutcomeStatus =
  | 'VERIFIED_SUCCESS'
  | 'PARTIAL_COMPLETION'
  | 'VERIFICATION_PENDING'
  | 'STATE_MISMATCH'
  | 'UNKNOWN_EXTERNAL_OUTCOME'
  | 'VERIFICATION_FAILURE';

export interface CustomerProofReceiptOut {
  receipt_id: string;
  case_id: string;
  order_id?: string | null;
  proposed_action: string;
  verification_outcome: VerificationOutcomeStatus;
  policy_version: string;
  clause_ids: string[];
  human_approved: boolean;
  redacted_before_summary: Record<string, unknown>;
  redacted_after_summary: Record<string, unknown>;
  unresolved_dependencies: Record<string, unknown>[];
  audit_entry_hash: string;
  verified_at: string;
}

export interface LedgerIntegrityReport {
  valid: boolean;
  tenant_id: string;
  checked_entries: number;
  checked_checkpoints: number;
  head_seq_id?: number | null;
  head_hash?: string | null;
  broken_at_seq_id?: number | null;
  broken_checkpoint_id?: string | null;
  reason?: string | null;
  limitations_notice: string;
  verified_at: string;
}

export interface AuditCheckpointOut {
  checkpoint_id: string;
  tenant_id: string;
  through_seq_id: number;
  head_entry_id: string;
  head_hash: string;
  entry_count: number;
  checkpoint_hmac: string;
  anchor_uri?: string | null;
  created_at: string;
}

export interface AuditLedgerExportOut {
  tenant_id: string;
  exported_at: string;
  integrity: LedgerIntegrityReport;
  entries: Array<Record<string, unknown>>;
  checkpoints: AuditCheckpointOut[];
}
