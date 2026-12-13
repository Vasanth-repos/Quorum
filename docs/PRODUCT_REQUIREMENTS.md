# Product Requirements Document — Quorum

**Product Name:** Quorum — Autonomous Support Resolution Agent  
**Document Status:** Phase 00 Baseline Specification (Pre-Production)  
**Source Basis:** Repository code inspection and explicit product/engineering directives. *(Note: No Quorum solution PDF was present in the workspace during Phase 00 inspection; any gaps not directly verified in code or prompt are recorded below as Assumptions or Unresolved Decisions.)*

---

## 1. Product Mission

Investigate customer support issues across enterprise systems, determine policy-compliant resolutions, execute authorized business actions through a governed tool gateway, independently verify outcomes via source-system read-back, and communicate evidence-backed resolutions to customers and operators.

---

## 2. Target Personas

| Persona | Primary Workspace | Core Responsibilities |
| :--- | :--- | :--- |
| **Customer** | Support Portal | Submit issues across channels, supply missing details (e.g., order ID), complete identity/OTP challenges, track verified status |
| **Support Supervisor / Finance Operator** | Approvals Dashboard | Review `T2` approval cards with `before -> after` previews and policy citations, sign single or dual approvals, manage specialist hand-offs, trigger external refund release |
| **Operations / Security Admin** | Operations & Audit Console | Monitor workflow graph & MCP tool telemetry, run resilience/chaos simulations, verify audit hash chains & proof receipts, execute evaluation suites |

---

## 3. Initial Five Business Use Cases

| ID | Use Case | Trigger Intents | Expected Workflow & Governance |
| :--- | :--- | :--- | :--- |
| **UC-1** | **Damaged Product Replacement** | `damaged_or_wrong_item` | Verify identity, delivery window, and order status; auto-create replacement (`T1`) within configured value limit when primary OMS facts are healthy; escalate high-value or degraded-fact cases to human `T2` approval; verify replacement record via read-back. |
| **UC-2** | **Order Tracking & Missing Deliveries** | `order_tracking` | Retrieve OMS + Carrier tracking (`T0`); if carrier reports suspected loss (`lost_suspected`), open a `Logistics Ops` hand-off (`T1`) with evidence pack and SLA; verify hand-off creation. |
| **UC-3** | **Refund Requests** | `refund_request` | Evaluate eligibility; **always** require `T2` human approval; require dual distinct approvers above configured threshold; stage `RefundDraft` (`DRAFT`) only—never release funds inside Quorum. |
| **UC-4** | **Account Access & Authorized Account Updates** | `profile_or_address_update`, `account_access` | Pre-dispatch (`placed`/`packed`) shipping address update (`T1`); ownership/primary-contact transfers always require `T2` human review; identity mismatch masks PII (`T0`) and issues OTP challenge before proceeding. |
| **UC-5** | **Knowledge-Based Troubleshooting** | `technical_troubleshooting` | Perform hybrid KB retrieval returning citable clause IDs (`T0`); if hardware fault is detected, open `Tier-2 Engineering` hand-off (`T1`) with evidence pack. |

---

## 4. Non-Negotiable Product Requirements

### Confirmed Functional Requirements (Observed in Code & Spec)
1. **Multi-Channel Intake & Deduplication**: Accept `email`, `chat`, `web_form`, and `ticket_api`; merge duplicates within the configured time window and similarity threshold into a single master ticket without merging across different customers.
2. **Central Orchestrator + 7 Specialist Agents**: LangGraph state machine supervising `Intake`, `Classifier`, `Retrieval`, `Policy Verifier`, `Executor`, `Verifier`, and `Communicator`, supporting durable `interrupt()`/`resume` for `AWAITING_CUSTOMER` and `AWAITING_APPROVAL`.
3. **Deterministic Policy-as-Code Gate**: Versioned YAML rules (`quorum_demo.yaml`) evaluated safely without arbitrary code execution; LLM cannot override policy decisions or permission tiers.
4. **Governed MCP Tool Gateway**: Single choke point enforcing per-agent allow-lists, Pydantic schemas, write idempotency keys, and single-use `T2` approval tokens bound to `(case_id, action, amount)`.
5. **Independent Outcome Verification & Proof Receipts**: Read back post-write state from source systems, compare against expected post-conditions, record `before -> after` diff, and generate a `ResolutionProofReceipt` anchored in a SHA-256 hash-chained `audit_chain`.
6. **Degraded-Mode Resilience**: Circuit breaker on primary OMS failure (`OMS 503`) reconstructing facts from Billing + Carrier tagged `facts_degraded=true`, forcing `T2` human escalation for consequential mutations.
7. **Untrusted Input & PII Protection**: Prompt-injection and legal/safety escalation firewall; PII masking when identity is unverified; PII redaction before outbound LLM calls.

### Target Enterprise Stack Requirements (Confirmed Directive; Partial/Gap in Current Code)
8. **Frontend Stack**: React, Vite, TypeScript, **Tailwind CSS**, and **shadcn/ui** + React Flow *(currently custom CSS; Tailwind & shadcn/ui not yet adopted)*.
9. **Backend & Async Execution**: FastAPI, Python, LangGraph, **LiteLLM** with configurable Gemini Pro/Flash model IDs, MCP, SQLAlchemy, **Alembic** migrations, **Celery** background workers, Pydantic, YAML policies, **Presidio** PII engine, **S3-compatible** attachment storage.
10. **Data & Observability**: PostgreSQL + `pgvector`, Redis, **Langfuse** LLM/trace observability, Prometheus, Grafana, Docker Compose, GitHub Actions, supporting **Windows** development and **Linux ARM64** deployment.

---

## 5. Non-Functional Requirements

- **Security & Tenant Isolation**: Strict authentication, RBAC (`customer`, `supervisor`, `admin`), and multi-tenant isolation across all endpoints and WebSocket streams.
- **Reliability**: Crash-recoverable workflow checkpoints (`PostgresSaver`), bounded tool retries (`max 3`), bounded orchestrator re-planning (`max 2`), idempotent writes across retries/replays.
- **Auditability**: Append-only tamper-evident audit chain verifiable via API; immutable receipt payload per closed case.
- **Zero Fabrication**: Output validation ensuring replies only cite verified ticket/order/replacement/refund/tracking IDs and policy clauses present in `QuorumState`.

---

## 6. Assumptions vs Unresolved Decisions

### Recorded Assumptions
- **A-1 (Currency & Thresholds)**: Current policy pack uses INR (`₹2,000` auto-replacement cap, `₹10,000` dual-approver threshold, `7`-day damage window). Assumed configurable per tenant/currency in production.
- **A-2 (External Payment Release)**: Actual refund disbursement will occur in an external payment system (e.g., Stripe/Razorpay/ERP) triggered outside agent scope and reconciled back into Quorum via authenticated webhook/API.
- **A-3 (Attachments)**: Inbound `attachments` currently arrive as filename strings (`list[str]`); assumed future S3 pre-signed upload + virus/malware scanning + OCR/vision inspection pipeline.

### Unresolved Product & Technical Decisions
- **UD-1**: Target identity provider (OIDC/SAML enterprise SSO vs managed auth such as Auth0/Clerk/Keycloak) and multi-tenant isolation model (shared DB with `tenant_id` row-level security vs schema-per-tenant).
- **UD-2**: Specific external enterprise systems to integrate first (CRM, OMS, Billing, Carrier, Ticketing, Payment Gateway).
- **UD-3**: Exact production SLO targets for ticket turnaround latency, Celery queue SLAs, and concurrent ticket throughput.
- **UD-4**: Policy promotion workflow (GitOps PR-only YAML changes vs signed admin policy bundle upload).
- **UD-5**: Data retention and GDPR/DPDP PII erasure policy vs immutable audit hash chain compatibility (e.g., crypto-shredding or tokenized PII references inside `audit_chain`).

---

## 7. Production Acceptance Criteria & Release Gates

Quorum may only be declared production-ready when ALL gates below pass:
1. Real enterprise connectors implemented and verified in staging (no simulated-only production path).
2. `QUORUM_AUTH_REQUIRED` enforced unconditionally with OIDC/JWT + RBAC + tenant-scoped queries and authenticated WebSockets.
3. PostgreSQL + `pgvector` + Alembic migrations + `PostgresSaver` + Redis + Celery workers + S3 attachment storage + Presidio + LiteLLM + Langfuse operational in staging on Linux ARM64.
4. Zero `unauthorised_consequential_actions` across automated, chaos, and red-team suites; `pass^3` reliability and verification read-back gates passing against real persistence.
5. External penetration/security review of MCP gateway, webhook signatures, and prompt-injection/data-exfiltration boundaries completed.
