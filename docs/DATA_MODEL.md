# Data Model — Quorum

**Status:** Phase 00 Baseline Schema + Phase 01 Target Extensions  
**Persistence Engine:** PostgreSQL 16 + `pgvector` (Production Target); SQLite (Local / Serverless Dev Only)

---

## 1. Entity-Relationship Diagram (Current Core + Target Extensions)

```mermaid
erDiagram
    CUSTOMERS ||--o{ ORDERS : places
    CUSTOMERS ||--o{ TICKETS : submits
    ORDERS ||--o{ BILLING_INVOICES : billed_by
    ORDERS ||--o{ CARRIER_SHIPMENTS : shipped_via
    TICKETS ||--o| CASE_STATES : tracks
    TICKETS ||--o{ REPLACEMENT_REQUESTS : creates
    TICKETS ||--o{ REFUND_DRAFTS : stages
    TICKETS ||--o{ DEPARTMENT_HANDOFFS : escalates_to
    CASE_STATES ||--o{ APPROVAL_REQUESTS : requires
    APPROVAL_REQUESTS ||--o{ APPROVAL_TOKENS : mints
    CASE_STATES ||--o{ AUDIT_CHAIN : logs
    CASE_STATES ||--o| RESOLUTION_PROOF_RECEIPTS : proves
    CASE_STATES ||--o{ PENDING_WRITE_JOBS : queues

    CUSTOMERS {
        string customer_id PK
        string name
        string email UK
        string phone
        string tier
        text address
        string payment_last4
    }
    ORDERS {
        string order_id PK
        string customer_id FK
        string sku
        float item_value
        string status
        text shipping_address
        datetime delivered_at
    }
    TICKETS {
        string ticket_id PK
        string master_ticket_id
        string customer_id
        string order_id
        string channel
        string intent_category
        string priority
        string status
        json linked_channels
        json messages
    }
    CASE_STATES {
        string case_id PK
        string thread_id
        string status
        string active_node
        bool identity_verified
        bool fraud_flagged
        string otp_code_hash
        int otp_attempts
        json plan
        json state_snapshot
    }
    APPROVAL_REQUESTS {
        string approval_id PK
        string case_id
        string action
        string tier
        float amount
        string clause_id
        string policy_version
        bool requires_second_approver
        string approver_1
        string approver_2
        string status
    }
    APPROVAL_TOKENS {
        string token_id PK
        string token_hash UK
        string approval_id
        string case_id
        string action
        float amount
        bool used
        datetime expires_at
    }
    AUDIT_CHAIN {
        int seq_id PK
        string case_id
        string entry_type
        json payload
        string prev_hash
        string entry_hash UK
    }
    RESOLUTION_PROOF_RECEIPTS {
        string receipt_id PK
        string case_id UK
        string ticket_id
        string audit_entry_hash
        json verified_facts
        json policy_decision
        json state_diff
        json tool_calls
    }
```

---

## 2. Current SQLAlchemy Tables (`backend/app/db/models.py`)

### Enterprise System Domain Tables (Simulated Backend Boundary)
- `customers`: `customer_id`, `name`, `email` (unique), `phone`, `tier`, `address`, `payment_last4`, `created_at`.
- `orders`: `order_id`, `customer_id` (FK), `sku`, `product_name`, `item_value`, `currency`, `status`, `shipping_address`, `order_date`, `delivered_at`.
- `billing_invoices`: `invoice_id`, `order_id`, `customer_id`, `sku`, `product_name`, `amount`, `currency`, `payment_method_last4`, `payment_status`, `issued_at`.
- `carrier_shipments`: `tracking_id`, `order_id`, `carrier_name`, `status`, `last_scan_location`, `delivered_at`, `estimated_delivery`, `scan_history` (`JSON`).

### Quorum Operational & Governance Tables
- `tickets`: Multi-channel ticket records; `master_ticket_id` links duplicate child tickets to master ticket; `linked_channels`, `related_ticket_ids`, `messages` (`JSON`).
- `case_states`: `case_id` (`PK`), `thread_id` (LangGraph checkpoint thread), `status`, `workflow_stage`, `active_node`, `identity_verified`, `fraud_flagged`, `otp_code_hash`, `otp_attempts`, `otp_target_masked`, `pending_question`, `plan`, `state_snapshot`.
- `replacement_requests`: `replacement_id`, `ticket_id`, `order_id`, `customer_id`, `sku`, `reason`, `status`, `tracking_id`, `idempotency_key` (unique).
- `refund_drafts`: `refund_id`, `ticket_id`, `order_id`, `customer_id`, `amount`, `currency`, `reason`, `status` (`DRAFT` | `RELEASED`), `requires_second_approver`, `approver_1`, `approver_2`, `idempotency_key` (unique), `released_at`.
- `department_handoffs`: `handoff_id`, `ticket_id`, `department`, `sla_hours`, `status`, `summary`, `evidence_pack` (`JSON`), `idempotency_key` (unique).
- `approval_requests`: `approval_id`, `case_id`, `ticket_id`, `action`, `tier`, `amount`, `clause_id`, `policy_version`, `risk_flags`, `before_state`, `expected_after_state`, `proposed_payload`, `requires_second_approver`, `approver_1`, `approver_2`, `status`, `decision_note`, `resolved_at`.
- `approval_tokens`: `token_id`, `token_hash` (SHA-256 unique), `approval_id`, `case_id`, `action`, `amount`, `approver`, `used`, `used_at`, `expires_at`.
- `audit_chain`: `seq_id` (autoincrement), `case_id`, `entry_type`, `payload`, `prev_hash`, `entry_hash` (unique SHA-256).
- `resolution_proof_receipts`: `receipt_id`, `case_id` (unique), `ticket_id`, `audit_entry_hash`, `request_summary`, `verified_facts`, `policy_decision`, `agent_handoffs`, `approval`, `tool_calls`, `state_diff`, `verified_at`.
- `idempotency_records`: `idempotency_key` (`PK`), `tool_name`, `case_id`, `response_json`, `created_at`.
- `pending_write_jobs`: `job_id`, `case_id`, `tool_name`, `arguments_json`, `idempotency_key`, `approval_token`, `status`, `attempts`. *(Note: Phase 01/03 must avoid storing raw `approval_token` in `pending_write_jobs` or encrypt at rest / re-mint on recovery.)*

### Dynamic / Runtime Tables
- **LangGraph Checkpoints**: Managed by `PostgresSaver.setup()` (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`) when Postgres is active, or SQLite checkpoint tables locally.
- **KB Passage Vectors (`kb_passage_vectors`)**: Created in Postgres by `HybridKBRetriever._sync_pgvector_index()` (`passage_id`, `clause_id`, `embedding VECTOR(64)`).

---

## 3. Planned Target Entities (Phase 01–03)

1. `tenants` & `users`: Organization boundaries (`tenant_id` added to all operational tables), OIDC/hashed credentials, role assignments, active sessions.
2. `case_attachments`: `attachment_id`, `tenant_id`, `case_id`, `s3_key`, `content_type`, `byte_size`, `sha256`, `scan_status` (`PENDING` | `CLEAN` | `QUARANTINED`).
3. `external_payment_settlements`: Tracks external payment system refund reference IDs, webhook verification status, and reconciliation timestamps (replacing direct `RefundDraft` release).
4. **Alembic Migrations**:
   - `0001_phase01_foundation`: `worker_jobs`, `system_events`
   - `0002_phase02_enterprise_sandbox`: `sandbox_idempotency_records`, `sandbox_crm_customers`, `sandbox_oms_inventory`, `sandbox_oms_orders`, `sandbox_oms_order_items`, `sandbox_oms_replacements`, `sandbox_billing_invoices`, `sandbox_carrier_shipments`, `sandbox_carrier_events`, `sandbox_tickets`, `sandbox_ticket_messages`, `sandbox_ticket_status_history`, `sandbox_payment_refund_drafts` (with `tenant_id`, foreign keys, composite indexes, integer minor-unit money, optimistic `version`, and uniqueness constraints preventing duplicate active replacements and refund drafts).
   - `0003_phase03_auth_privacy`: `tenants`, `user_accounts`, `tenant_memberships`, `user_sessions`, `otp_challenges`, `case_attachments`, `security_audit_events`.
   - `0004_phase04_omnichannel_intake`:
     - `intake_tickets`: Persistent omnichannel tickets (`ticket_id`, `tenant_id`, `master_ticket_id`, `customer_id`, `identity_verified`, `order_id`, `primary_channel`, `linked_channels_json`, `linked_ticket_ids_json`, 10-state `status`, `priority` `P1`–`P4`, `primary_intent`, `secondary_intents_json`, `confidence`, `risk_indicators_json`, `prompt_injection_detected`, `clarification_needed`, `duplicate_review_status`, SLA deadlines `sla_first_response_due_at`, `sla_resolution_due_at`, `resolved_at`, `escalated_at`, `reopened_at`, optimistic `version`).
     - `intake_inbound_messages`: Presidio-redacted channel messages with `UniqueConstraint("tenant_id", "channel", "external_message_id")`, `conversation_ref`, `sender_ref_hash`, `sender_ref_redacted`, and preserved attachment references.
     - `intake_ticket_lifecycle_events`: Append-only lifecycle transition trail (`from_status`, `to_status`, actor, reason, `occurred_at`).
     - `intake_duplicate_candidates`: Human review queue (`PENDING_HUMAN_REVIEW`, `MERGED`, `REJECTED`), `same_verified_customer`, `matched_order_id`, `similarity_score`.
   - `0005_phase05_knowledge_retrieval`:
     - `kb_documents`: Versioned tenant KB documents (`document_id`, `tenant_id`, `doc_key`, `version_number`, `policy_version`, `content_hash`, `source_format`, `access_level`, `status`, `is_synthetic_policy`, `clause_ids_json`, `effective_from`, `expires_at`, `embedding_provider`, `injection_flagged`).
     - `kb_chunks`: Pre-filterable document chunks (`chunk_id`, `document_id`, `tenant_id`, `access_level`, `status`, `effective_from`, `expires_at`, `clause_id`, `section_title`, `page_number`, `tokens_json`, `embedding_json`) + PostgreSQL `kb_chunk_pgvectors` (`VECTOR(dim)`) when Postgres dialect is active.
   - `0006_phase06_policy_approvals`:
     - `policy_decisions`: Audited deterministic evaluations (`decision_id`, `tenant_id`, `case_id`, `decision`, `risk_tier`, `policy_version`, `clause_ids_json`, `evaluated_conditions_json`, `evidence_refs_json`, `parameters_hash`, `source_state_hash`, `requires_dual_approval`, `expires_at`).
     - `approval_requests`: Persistent T2 approvals (`approval_id`, `tenant_id`, `case_id`, `decision_id`, `proposed_action`, `parameters_hash`, `amount_minor`, `currency`, `before_preview_json`, `after_preview_json`, `source_state_hash`, `status`, `approver_1_user_id`, `approver_2_user_id`, `expires_at`, `version`).
     - `approval_credentials`: Cryptographically HMAC-bound single-use expiring tokens (`credential_id`, `approval_id`, `token_hash`, `binding_hmac`, `amount_minor`, `parameters_hash`, `used`, `revoked`, `expires_at`).
   - `0007_phase07_mcp_gateway`:
     - `mcp_operations`: Audited tool call ledger (`operation_id`, `tenant_id`, `case_id`, `workflow_id`, `agent_id`, `actor_user_id`, `tool_name`, `risk_tier`, `policy_decision_id`, `approval_id`, `idempotency_key`, `request_hash`, Presidio-scrubbed `redacted_input_json`/`redacted_output_json`, `status`, `verification_strategy`, `latency_ms`) with `UniqueConstraint("tenant_id", "tool_name", "idempotency_key")`.
     - `workflow_runs` (`0008` + `0009_phase09_end_to_end_workflows`): Durable LangGraph orchestration run registry (`workflow_id`, `case_id`, `tenant_id`, `thread_id`, `status`, `outcome_type`, `active_agent`, `intent`, `priority`, `order_id`, `model_status`, `planner_model`, `worker_model`, `replan_count`, `retry_count`, `tokens_used`, `token_budget`, `tool_calls_used`, `tool_call_budget`, `deadline_at`, `cancelled`, `customer_reply`, `state_snapshot_json` incl. `secondary_intents`/`sub_issues`/`verification_outcome`/`receipt_id`, `operational_events_json`, `version`).
   - `0010_phase10_verification_proof_ledger`:
     - `audit_chain_entries`: Append-only canonically serialized SHA-256 chained audit entries (`seq_id`, `entry_id`, `tenant_id`, `case_id`, `workflow_id`, `event_type`, `payload_redacted_json`, `canonical_payload_sha256`, `prev_hash`, `entry_hash`).
     - `audit_chain_checkpoints`: Separately HMAC-signed periodic/on-demand checkpoints (`checkpoint_id`, `tenant_id`, `through_seq_id`, `head_entry_id`, `head_hash`, `entry_count`, `checkpoint_hmac`, `anchor_uri`).
     - `resolution_proof_receipts`: Tamper-evident Resolution Proof Receipts (`receipt_id`, `case_id`, `workflow_id`, `action_id`, `proposed_action`, `verification_outcome`, `policy_version`, `clause_ids_json`, `approval_refs_json`, `source_identifiers_json`, `before_state_redacted_json`, `after_state_redacted_json`, `expected_postconditions_json`, `state_diff_json`, `compensation_json`, `unresolved_dependencies_json`, `audit_seq_id`, `audit_entry_hash`).
    - `0011_phase11_resilience_recovery_chaos`:
      - `recovery_jobs`: Persistent bounded reconciliation/recovery queue (`job_id`, `tenant_id`, `case_id`, `workflow_id`, `operation_id`, `job_type`, `status` in `QUEUED|RUNNING|RECONCILED|RETRY_SCHEDULED|DEAD_LETTERED`, `attempts`, `max_attempts`, `next_attempt_at`, `payload_json`, `last_error`).
      - `dead_letter_jobs`: Exhausted recovery jobs requiring manual operator triage (`dlq_id`, `job_id`, `tenant_id`, `case_id`, `job_type`, `attempts`, `error_summary`, `payload_json`).
      - `incident_records`: Escalation & failure evidence packs with Presidio-redacted snapshots (`incident_id`, `tenant_id`, `case_id`, `workflow_id`, `incident_type`, `severity`, `status`, `summary`, `evidence_pack_json`).
      - `operational_alerts`: Persistent circuit-breaker, DLQ, uncertain-outcome, and degraded-adapter alerts (`alert_id`, `tenant_id`, `severity`, `component`, `alert_type`, `message`, `metadata_json`, `acknowledged`).
    - `0012_phase12_customer_portal_feedback`:
      - `case_feedback`: Persisted customer satisfaction ratings (`1–5`), resolution confirmation flags, and Presidio-redacted comments linked to `workflow_id`, `case_id`, `ticket_id`, and `customer_id`.
    - `0013_phase13_ops_ticket_assignment`:
      - `intake_tickets` extended with `assigned_to_user_id` (indexed) and `assigned_at` for escalation operator assignment and SLA queue tracking.
    - `0014_phase14_enterprise_integrations`:
      - `connector_configs`: Per-tenant connector configs (`connector_id`, `tenant_id`, `domain`, `provider`, `environment_mode`, `api_version`, `base_url`, `is_enabled`, `is_active_for_domain`, `granted_scopes_json`, `encrypted_credentials` Fernet ciphertext, masked `credential_hints_json`, `token_expires_at`, `capability_json`, `config_json`, `health_status`, `last_sync_cursor`, `last_synced_at`, optimistic `version`).
      - `connector_webhook_events`: Cryptographically verified, deduplicated inbound provider events (`webhook_event_id`, `tenant_id`, `connector_id`, `provider`, `domain`, `external_event_id` with `uq_webhook_tenant_provider_event`, `event_type`, `signature_verified`, `replay_timestamp`, `payload_hash`, Presidio-scrubbed `redacted_summary_json`, `processing_status`, `linked_ticket_id`, `linked_workflow_id`).
      - `connector_sync_runs`: Paginated pull synchronization and cursor checkpoint history (`sync_id`, `tenant_id`, `connector_id`, `domain`, `provider`, `sync_type`, `status`, `cursor_before`, `cursor_after`, `records_fetched`, `cases_created`, `cases_updated`).
