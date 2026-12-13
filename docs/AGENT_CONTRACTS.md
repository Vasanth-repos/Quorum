# Agent Contracts — Quorum

**Orchestrator:** Central LangGraph `StateGraph` (`backend/app/agents/orchestrator.py`)  
**Shared State:** `QuorumState` (`backend/app/agents/state.py`)  
**Checkpointer:** `PostgresSaver` (PostgreSQL URLs) / `SqliteSaver` (local dev)

---

## 1. Central Orchestrator Responsibilities

The central LangGraph orchestrator:
1. Acquires per-case distributed lock (`CaseLockManager` via Redis or in-process fallback).
2. Evaluates cross-channel duplicate linking prior to starting a redundant workflow (`48h` window, exact `order_id` or `>= 0.85` RapidFuzz similarity for same customer).
3. Executes nodes sequentially/conditionally, persisting checkpoints at every transition.
4. Handles human/customer pauses via LangGraph `interrupt()` and resumes via `Command(resume=...)`.
5. Bounds recovery loops (`max_replans = 2`) and escalates cleanly if post-write verification fails repeatedly.

### LangGraph Topology

```mermaid
flowchart TD
    Intake["1. Intake Node"] --> Classifier["2. Classifier Node"]
    Classifier -->|Missing fields| AskInfo["interrupt: AWAITING_CUSTOMER"]
    AskInfo --> Retrieval["3. Retrieval Node"]
    Classifier -->|Normal| Retrieval
    Classifier -->|Safety/Injection escalation| Policy["4. Policy Verifier Node"]

    Retrieval -->|Identity mismatch| OTP["interrupt: OTP Challenge"]
    OTP -->|Verified| Retrieval
    OTP -->|Max attempts| Fraud["Fraud Escalate"]
    Fraud --> Comm["7. Communicator Node"]
    Retrieval -->|Verified| Policy

    Policy -->|Tier T2| Approval["interrupt: T2 Human Approval"]
    Approval -->|Approved + Token| Exec["5. Executor Node"]
    Approval -->|Rejected| Comm
    Policy -->|Tier T0 / T1| Exec

    Exec -->|PENDING_SYSTEM_RECOVERY| Comm
    Exec -->|Executed| Verifier["6. Verifier Node"]

    Verifier -->|Passed| Comm
    Verifier -->|Mismatch & replan < 2| Replan["Replan (max 2)"]
    Replan --> Exec
    Verifier -->|Replan exhausted| ReplanEsc["Escalate"]
    ReplanEsc --> Comm
```

---

## 2. Specialist Agent Contracts (1–7)

| # | Agent | Module | Inputs (`QuorumState` keys) | Outputs (`QuorumState` updates) | MCP Tool Allow-List | Failure / Bound Behavior |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | **Intake Agent** | `intake.py` | `channel`, `sender_email`, `sender_phone`, `subject`, `raw_message`, `order_id`, `attachments` | `normalized`, `is_duplicate_merged`, `missing_fields` | None (pure normalization + DB duplicate lookup) | Never merges across different customers; missing `order_id` triggers `ask_missing_info` |
| **2** | **Classifier Agent** | `classifier.py` | `subject`, `raw_message`, `attachments` | `classification` (`ClassificationOutput`), `prompt_injection_detected`, `plan` | None (uses `scan_untrusted_input` + `LLMGateway`) | Firewall match forces `P1`, `safety_or_legal_flag=True` / `prompt_injection_detected=True`; LLM outage falls back to deterministic rules |
| **3** | **Retrieval Agent** | `retrieval.py` | `case_id`, `order_id`, `sender_email`, `sender_phone`, `intent_category`, `raw_message`, `already_verified` | `verified_facts`, `identity_verified`, `otp_required`, `otp_challenge_sent`, `fraud_flagged` | `crm_get_customer`, `oms_get_order`, `billing_get_invoice`, `carrier_get_tracking`, `ticketing_get_history`, `kb_hybrid_search` | `OMS 503` trips circuit breaker -> Billing+Carrier fallback (`facts_degraded=True`); material conflict flags human escalation; unverified identity masks PII & restricts to `T0` |
| **4** | **Policy Verifier Agent** | `policy_verifier.py` | `intent_category`, `verified_facts` | `policy_decision` (`PolicyEvaluationResult`) | None (deterministic `PolicyEngine` only) | Unmapped intent, conflict, injection, or safety flag deterministically returns `needs_human` (`T2`) |
| **5** | **Executor Agent** | `executor.py` | `case_id`, `ticket_id`, `verified_facts`, `policy_decision`, `new_shipping_address`, `replan_count`, `approval_token`, `approver_1`, `approver_2` | `before_snapshot`, `expected_post_condition`, `action_result`, `status` | `ticketing_update_ticket`, `oms_update_shipping_address`, `oms_create_replacement_request`, `payments_stage_refund_draft`, `ticketing_open_department_handoff` | `max_retries=3` on timeout; persistent 503/timeout queues `PendingWriteJob` (`PENDING_SYSTEM_RECOVERY`); `T2` blocked in tool layer without valid token |
| **6** | **Verifier Agent** | `verifier.py` | `before_snapshot`, `expected_post_condition`, `action_result`, `policy_decision`, `verified_facts`, `tool_calls`, `agent_handoffs` | `after_snapshot`, `state_diff`, `verification_passed`, `receipt_id`, `audit_head_hash` | `oms_get_order`, `oms_get_replacement_by_ticket`, `payments_get_refund_by_ticket`, `ticketing_get_handoff_by_ticket`, `ticketing_get_history` | Never trusts HTTP 200; checks read-back match; failure triggers `replan` (up to `2`) or escalates |
| **7** | **Communicator Agent** | `communicator.py` | `channel`, `customer_name`, `ticket_id`, `status`, `verified_facts`, `policy_decision`, `action_result`, `state_diff`, `pending_question`, `otp_challenge_sent`, `identity_verified` | `customer_reply`, appended ticket message | None (uses `LLMGateway.draft_customer_reply` + output verification) | Never fabricates IDs or unverified facts; masks/omits PII if `identity_verified=False` |

---

## 3. Phase 04 Monorepo Intake & Classifier Engines (`apps/api/quorum_api/intake/`)

Implemented in Phase 04 using shared Pydantic/TS contracts (`packages/contracts`) and pluggable channel adapters (`integrations/quorum_integrations/channels.py`):

| Component | Module | Contract (`quorum_contracts`) | Guaranteed Invariants & Behavior |
| :--- | :--- | :--- | :--- |
| **Channel Adapters** | `integrations/quorum_integrations/channels.py` | `CanonicalInboundMessage` | Normalizes `web_form`, `chat`, `email`, and `ticket_api` payloads with `tenant_id`, `channel`, `external_message_id`, `sender_ref`, `timestamp`, `conversation_ref`, `text`, and `attachment_refs`. |
| **Intake Agent** | `apps/api/quorum_api/intake/intake_agent.py` | `IntakeAgentOutput` | NFKC normalization, `order_id`/`sku`/`tracking_id`/contact entity extraction, Microsoft Presidio PII redaction, CRM verification check (`IDENTITY_REQUIRED`), and single targeted clarification question when `order_id` or critical context is missing (`AWAITING_CUSTOMER`). |
| **Classifier Agent** | `apps/api/quorum_api/intake/classifier_agent.py` | `ClassifierAgentOutput` | Supports `damaged_item`, `order_tracking`, `refund`, `account_access`, `troubleshooting`, `unknown`, and multi-intent tickets (`primary_intent`, `secondary_intents`, `is_multi_intent`), `P1`–`P4` priority, urgency, calibrated confidence, inspectable `evidence_refs`, and untrusted-input firewall (`prompt_injection_detected=True` -> `P1` `ESCALATED`, zero tool/permission grants). |
| **Cross-Channel Duplicate Detector** | `apps/api/quorum_api/intake/duplicate_detector.py` | `DuplicateEvaluationResult` | Evaluates tenant tickets within `48h` (`quorum_duplicate_window_hours`): `AUTO_MERGE` for same verified customer + same `order_id` or semantic/fuzzy similarity >= `0.85`; `UNCERTAIN_REVIEW` (`PENDING_HUMAN_REVIEW`) for `[0.35, 0.85)` or unverified claim of open order; **strictly never merges different verified customers regardless of text similarity**. |
| **Lifecycle & SLA Engine** | `apps/api/quorum_api/intake/lifecycle.py`, `pipeline.py` | `OmnichannelTicketOut` | Persists 10 lifecycle states (`RECEIVED`, `IDENTITY_REQUIRED`, `AWAITING_CUSTOMER`, `INVESTIGATING`, `AWAITING_APPROVAL`, `EXECUTING`, `VERIFYING`, `ESCALATED`, `RESOLVED`, `REOPENED`), SLA first-response/resolution timestamps, optimistic concurrency (`version`), and external message idempotency. |

---

## 4. Target Agent Enhancements (Phase 05+)

- **LiteLLM Routing**: Route `Classifier` (worker model: configurable Gemini Flash) and `Orchestrator`/planning (planner model: configurable Gemini Pro) through LiteLLM with fallback models and Langfuse tracing.
- **Multimodal / Attachment Analysis**: Process S3-stored attachment artifacts (after virus scan) into structured `AttachmentAnalysis` facts treated as untrusted data.
- **Celery Execution**: Offload long-running retrieval/execution/recovery jobs from FastAPI HTTP workers while preserving identical `QuorumState` checkpoints.
