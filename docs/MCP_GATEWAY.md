# MCP Tool Gateway Architecture — Quorum

**Status:** Phase 07 Implemented in `apps/api` (`Pre-Production`)  
**SDK & Protocol:** Official `mcp` Python SDK (`v2.3.0`, aligned with `2026-07-28` MCP specification) (`apps/api/quorum_api/mcp/registry.py`, `gateway.py`, `guard.py`)

---

## 1. Seven-Step Gateway Pipeline & Anti-Bypass Enforcement

```mermaid
flowchart TD
    Caller["Caller + Agent Identity (retrieval / executor / verifier / etc.)"] --> Step1["1. Authenticate Caller & Tenant Membership"]
    Step1 --> Step2["2. Forbidden Tool Check & Per-Agent Allow-List"]
    Step2 --> Step3["3. Strict Pydantic Schema Validation (extra='forbid')"]
    Step3 --> Step4["4. Customer Ownership & Minimal Field Scoping"]
    Step4 --> Step5["5. Deterministic Policy Authorization Check"]
    Step5 -->|Tier T2| Step6["6. Bound Single-Use HMAC Approval Credential Check"]
    Step5 -->|Tier T0/T1| Step7["7. DB Idempotency, Concurrency & Uncertain Remote Reconcile"]
    Step6 --> Step7
    Step7 --> Audit["Persist MCPOperationRecord (case_id, workflow_id, redacted I/O)"]
```

- **Direct Write API Bypass Prevention (`enforce_enterprise_write_guard`)**: All enterprise write routes (`/api/v1/sandbox/{crm,oms,billing,carrier,ticketing,payments}/*`) reject direct agent callers (`X-Quorum-Agent-ID`, `agent:` subject, or `QUORUM_REQUIRE_MCP_GATEWAY_FOR_WRITES=true`) with HTTP `403` (`DIRECT_AGENT_BYPASS_DENIED`) unless carrying a valid HMAC `X-MCP-Gateway-Proof`.
- **Uncertain Remote Outcomes**: When an external/remote mutation outcome is uncertain (`OUTCOME_UNCERTAIN`), the gateway NEVER blindly repeats non-idempotent writes; subsequent calls reconcile via source-system read-back (`RECONCILED`) or require a fresh operation key after manual verification.

---

## 2. Registered Typed Tool Catalog (12 Tools)

| Tool Name | Permitted Agents | Risk Tier | Write / Idempotent | Verification Strategy |
| :--- | :--- | :--- | :--- | :--- |
| `crm_get_customer` | `intake`, `retrieval`, `verifier`, `communicator` | `T0` | Read | `read_only_crm_scope` (`MinimalCustomerView` unless `crm:read_full`) |
| `oms_get_order` | `intake`, `retrieval`, `verifier`, `policy_verifier` | `T0` | Read | `read_only_oms_order` |
| `billing_get_invoice` | `retrieval`, `verifier`, `policy_verifier` | `T0` | Read | `read_only_billing_invoice` |
| `carrier_get_tracking` | `retrieval`, `verifier`, `communicator` | `T0` | Read | `read_only_carrier_tracking` |
| `kb_hybrid_search` | `retrieval`, `policy_verifier`, `communicator` | `T0` | Read | `read_only_kb_citations` (tenant/access/expiry pre-filtered) |
| `ticketing_get_history` | `intake`, `retrieval`, `verifier`, `communicator` | `T0` | Read | `read_only_ticket_history` |
| `payments_get_refund_status` | `retrieval`, `verifier`, `communicator` | `T0` | Read | `read_only_refund_draft_status` |
| `ticketing_update_ticket` | `executor` | `T1` | Yes (`expected_version`) | `read_back_ticket_status_version` |
| `oms_create_replacement_request` | `executor` | `T1` / `T2` | Yes (DB UNIQUE + idem) | `read_back_replacement_by_order_sku` |
| `oms_cancel_replacement_request` | `executor` | `T1` | Yes (compensating) | `read_back_replacement_cancelled` |
| `oms_update_shipping_address` | `executor` | `T1` | Yes (`expected_version`) | `read_back_oms_shipping_address` |
| `payments_stage_refund_draft` | `executor` | `T2` | Yes (Draft only + T2 cred) | `read_back_refund_draft_status` |

### Permanently Excluded Operations
`release_refund`, `payments_release_refund`, `disburse_funds`, `execute_sql`, `run_sql`, `run_shell`, `shell_exec`, `exec_command`, `http_request`, and `unrestricted_http` do not exist in `TOOL_CATALOG` or `quorum_mcp_server` and are blocked (`403` + `MCP_FORBIDDEN_TOOL_BLOCKED`).
