# Independent Outcome Verification & Resolution Proof Ledger — Quorum (Phase 10)

Implemented in `apps/api/quorum_api/verification/` (`engine.py`, `receipts.py`, `ledger.py`), `ledger_db.py`, Alembic migration `0010_phase10_verification_proof_ledger`, and `routes_proofs.py`.

---

## 1. Independent Verification Architecture

Quorum strictly enforces that **HTTP 200 responses from an API adapter or executor text never authorize ticket closure**:

1. **Pre-Write Snapshot & Postcondition Definition**: Before mutating enterprise state, `executor_node` records a redacted minimal `before_snapshot` and calls `build_expected_postconditions(...)`.
2. **Authoritative Source Read-Back & Bounded Polling**: `run_independent_verification(...)` polls the authoritative read tool (`oms_get_order`, `payments_get_refund_status`, `carrier_get_tracking`, `crm_get_customer`, `ticketing_get_history`) up to `quorum_verification_poll_max_attempts` (`3` by default) to tolerate bounded eventual consistency lag.
3. **Six Verification Outcomes** (`VerificationOutcomeStatus`):
   - `VERIFIED_SUCCESS`: Expected source postconditions verified; ticket closes `RESOLVED` only after receipt issuance and zero `unresolved_dependencies`.
   - `PARTIAL_COMPLETION`: Verified outcome alongside open secondary sub-issues or external settlement/carrier handoffs (`VERIFIED_PARTIAL_COMPLETION` / `PENDING_EXTERNAL_ACTION`; ticket kept open).
   - `VERIFICATION_PENDING`: Bounded polling expired without observing source propagation. **Consequential writes are strictly never retried on verification timeout.**
   - `STATE_MISMATCH`: Source record contradicts expected postconditions. Triggers safe compensation where reversible (`oms_cancel_replacement_request` on non-dispatched `CREATED` replacements when `adapter_supports_reversal=True`), otherwise escalates with evidence (`NOT_SAFE_ESCALATED`).
   - `UNKNOWN_EXTERNAL_OUTCOME`: Remote adapter returned `OUTCOME_UNCERTAIN` / timeout; suppresses blind retries and escalates.
   - `VERIFICATION_FAILURE`: Missing expected record (e.g., executor HTTP 200 without source DB record) or authoritative lookup error; prevents ticket closure.

---

## 2. Resolution Proof Receipts & Customer-Safe Views

Every completed, pending, partial, or verification-terminated run emits a `ResolutionProofReceiptRecord` (`resolution_proof_receipts` table):
- Captures `receipt_id`, `case_id`, `workflow_id`, `action_id` (`OP-...` / `POL-...`), `tenant_id`, `policy_version`, `clause_ids`, `approval_references`, `source_identifiers`, redacted `before`/`after` states, `expected_postconditions`, `state_diff`, `compensation`, `unresolved_dependencies`, `poll_attempts`, `audit_seq_id`, and `audit_entry_hash`.
- **Customer-Safe View (`CustomerProofReceiptOut`)**: Exposed via `GET /api/v1/proofs/receipts/{receipt_id}` (for `customer` role) and `/customer-view`. Strictly strips internal approver user IDs, secrets, and raw addresses/PII while enforcing cross-customer (`403`) and cross-tenant (`404`) access controls.

---

## 3. Hash-Chained Audit Ledger & Trust / Tamper-Detection Limitations

### Structure & Verification
- `audit_chain_entries` stores append-only, Presidio-scrubbed, canonically serialized JSON entries chained per tenant via `SHA-256(prev_hash | tenant_id | entry_id | case_id | event_type | ts_iso | canonical_payload_sha256)`.
- `audit_chain_checkpoints` periodically (every `quorum_audit_checkpoint_interval` entries, plus on-demand via `POST /api/v1/audit-ledger/checkpoints`) captures `through_seq_id`, `head_entry_id`, `head_hash`, and `checkpoint_hmac` signed with a separate secret (`QUORUM_AUDIT_ANCHOR_HMAC_SECRET`), optionally mirrored to `QUORUM_AUDIT_ANCHOR_PATH` (external anchor log).
- `GET /api/v1/audit-ledger/verify` validates both in-DB hash continuity and alignment with every signed checkpoint. `GET /api/v1/audit-ledger/export` exports canonicalized entries, checkpoints, and verification status.

### Explicit Security & Trust Limitations
> **A database hash chain is tamper-evident, NOT inherently immutable.**
> - A privileged DBA or compromised host holding write access to the SQL tables AND the runtime HMAC signing key could rewrite historical entries and recompute checkpoints locally.
> - Real-world cryptographic tamper detection relies on shipping/anchoring `audit_chain_checkpoints` (`checkpoint_hmac` + `head_hash`) out-of-band to an append-only external WORM bucket (S3 Object Lock), separate security account, or independent KMS hardware signing key that the application runtime database role cannot overwrite or sign retroactively.
