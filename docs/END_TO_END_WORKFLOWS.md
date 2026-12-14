# Quorum Phase 09 — End-to-End Autonomous Business Resolution Workflows

All five customer support resolution workflows execute end-to-end across the 7-agent LangGraph orchestrator (`apps/api/quorum_api/orchestrator/graph.py`), deterministic YAML `PolicyEngine` (`policies/loader.py`, `apps/api/quorum_api/policy/`), and authenticated `MCPToolGateway` (`apps/api/quorum_api/mcp/`) against persistent SQL enterprise sandbox state.

---

## 1. Explicit Workflow Outcome Types

Every workflow distinguishes exact execution and ticket state (`WorkflowRunOut.outcome_type`, `WorkflowRunOut.status`) without closing tickets prematurely on intermediate success:

| Outcome Type (`WorkflowOutcomeType`) | Run Status (`WorkflowStatus`) | Ticket Lifecycle (`IntakeTicketRecord`) | Semantics |
| :--- | :--- | :--- | :--- |
| `VERIFIED_RESOLUTION` | `COMPLETED` | `RESOLVED` | Source-system read-back confirmed expected post-condition across all intents. |
| `VERIFIED_PARTIAL_COMPLETION` | `VERIFIED_PARTIAL_COMPLETION` | `INVESTIGATING` | Primary intent verified, while secondary sub-issues (`sub_issues`) remain unresolved/human-queued. Never closed `RESOLVED`. |
| `AWAITING_CUSTOMER` | `AWAITING_CUSTOMER` | `AWAITING_CUSTOMER` / `IDENTITY_REQUIRED` | Missing order ID, OTP identity verification, damage evidence, or troubleshooting diagnostic confirmation (`interrupt()`). |
| `AWAITING_APPROVAL` | `AWAITING_APPROVAL` | `AWAITING_APPROVAL` | Consequential `T2` action queued for single or dual human approval (`interrupt()`). |
| `PENDING_EXTERNAL_ACTION` | `PENDING_EXTERNAL_ACTION` | `INVESTIGATING` | Refund draft staged in `DRAFT` (`funds_released: false`) awaiting external finance release, or Logistics Ops carrier investigation open awaiting carrier SLA. |
| `ESCALATED` | `ESCALATED` | `ESCALATED` | Out-of-stock inventory, expired policy/window, material conflict, rejected approval, hardware defect, RBAC denial, or budget/replan limit. |
| `CANCELLED` | `CANCELLED` | Preserved | Cancelled explicitly by caller via `POST /api/v1/workflows/{workflow_id}/cancel`. |
| `DEGRADED_MODEL_UNAVAILABLE` | `DEGRADED_MODEL_UNAVAILABLE` | Preserved | Live model credentials missing or unverified model ID (`MODEL_CREDENTIALS_MISSING` / `MODEL_DEGRADED`); zero fabricated AI output. |

---

## 2. Five End-to-End Business Workflows

### Workflow A — Damaged Product (`damaged_item`, Clause `§4.2`)
1. Verify customer identity & extract `order_id`.
2. Validate damage evidence (physical damage keywords, uploaded `attachment_refs`, or follow-up `damage_evidence_provided`); pause at `AWAITING_CUSTOMER` if missing.
3. Retrieve OMS order, line items, delivery age, and `SandboxOMSInventory` stock on hand; halt & escalate (`INVENTORY_UNAVAILABLE`) if stock is `0`.
4. Deterministically evaluate `§4.2`: `T1` (`<= INR 2,000`, reversible, within 7 days) auto-executes; `T2` (`> INR 2,000` or non-reversible) pauses at `AWAITING_APPROVAL`; past-window fails closed (`DENY` -> `ESCALATED`).
5. Execute `oms_create_replacement_request` through `MCPToolGateway`, verify replacement record via `oms_get_order` + `SandboxOMSReplacement` read-back, and reply with exact verified status.

### Workflow B — Order Tracking (`order_tracking`, Clause `§2.3`)
1. Retrieve OMS order & Carrier shipment/event telemetry (`carrier_get_tracking`) and check for cross-system contradictions (`OMS DELIVERED` vs `Carrier LOST_SUSPECTED`).
2. Material conflicts halt automatic actions and escalate (`ESCALATED`).
3. Healthy shipments (`LABEL_CREATED`, `IN_TRANSIT`, `DELIVERED`) return verified tracking ID & last scan location (`VERIFIED_RESOLUTION`).
4. Missing deliveries (`LOST_SUSPECTED` / `EXCEPTION`) invoke permitted `T1` tool `carrier_open_investigation` (`SandboxCarrierEvent` + `exception_code="INVESTIGATION_OPEN"`), verify via carrier read-back, and leave the case in **`PENDING_EXTERNAL_ACTION`** (never closed prematurely).

### Workflow C — Refund Request (`refund`, Clause `§5.1`)
1. Verify identity, retrieve Billing invoice & existing `SandboxPaymentRefundDraft` records.
2. Deny duplicate requests on already-`REFUNDED` invoices (`DENY` -> `ESCALATED`); reuse and report existing `DRAFT` IDs idempotently (`PENDING_EXTERNAL_ACTION`).
3. Stage refunds deterministically as `T2` (`APPROVAL_REQUIRED`; **dual distinct approvers** required strictly above INR 10,000), execute `payments_stage_refund_draft` (`status="DRAFT"`, `funds_released=False`), and verify via `payments_get_refund_status` read-back.
4. Explicitly state that a draft is NOT completed payment and retain **`PENDING_EXTERNAL_ACTION`** (keeping ticket open, accepting customer follow-ups cleanly on `POST /{workflow_id}/followup`).

### Workflow D — Account Access (`account_access`, Clause `§6.4`)
1. Enforce approved CRM / OTP identity verification before any account inspection or change (`AWAITING_CUSTOMER` / `IDENTITY_REQUIRED` if unverified).
2. Require `T2` human approval (`§6.4`) and backend permission `crm:write_status` (`supervisor` or `tenant_admin`—`support_agent` execution is denied `403` inside `MCPToolGateway`).
3. Execute `crm_update_account_access` (`unlock_account`, `verify_recovery_contact`, `stage_ownership_review`) with Pydantic secret-exclusion validation and verify via `crm_get_customer` read-back.
4. Provide secure self-service recovery guidance without ever exposing passwords, OTP values, or recovery secrets.

### Workflow E — Troubleshooting (`troubleshooting`, Clause `§7.2` & `§PM-101`)
1. Search tenant KB (`hybrid_kb_search`) for product manual & troubleshooting procedures and emit citations (`§PM-101`, `§7.2`).
2. Pause at `AWAITING_CUSTOMER` (`reason="troubleshooting_confirmation"`) with cited manual steps to gather customer confirmation or diagnostic evidence rather than closing prematurely.
3. On customer confirmation (`troubleshooting_resolved=True`): resolve cleanly (`VERIFIED_RESOLUTION`).
4. On unresolved / hardware defect confirmation (`hardware_fault_confirmed=True` or external-monitor fault note): evaluate `§7.2`, execute Tier-2 Engineering handoff (`ticketing_update_ticket` / `IntakeTicketRecord -> ESCALATED`), verify history, and report `ESCALATED`.

---

## 3. Multi-Intent Preservation, Expired Policies & Verification Matrix

- **Multi-Intent Preservation**: When `ClassifierAgentOutput.secondary_intents` is non-empty, each secondary intent is tracked in `WorkflowRunOut.sub_issues`. Even if the primary intent is verified, the run ends in `VERIFIED_PARTIAL_COMPLETION` (ticket kept open) so no secondary issue is silently lost.
- **Expired Policy Fail-Closed**: Both per-decision TTL (`PolicyDecisionRecord.expires_at` / `ApprovalRequestRecord.expires_at`) and YAML pack-level `PolicyPackSchema.expires_at` deterministically fail closed (`DENY`, `policy-pack-expired`).
- **Verification**: Covered across [test_phase09_policy_and_contracts_unit.py](file:///c:/Users/sudharshini/Desktop/QUORUM/tests/unit/test_phase09_policy_and_contracts_unit.py) and [test_end_to_end_workflows_phase09.py](file:///c:/Users/sudharshini/Desktop/QUORUM/tests/integration/test_end_to_end_workflows_phase09.py).
