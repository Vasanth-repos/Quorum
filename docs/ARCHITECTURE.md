# System Architecture — Quorum

**Product:** Quorum — Autonomous Support Resolution Agent  
**Status:** Phase 00 Baseline & Target Enterprise Blueprint (Pre-Production)

---

## 1. Architectural Overview

Quorum separates **probabilistic reasoning** (LLM classification, drafting, and KB synthesis) from **deterministic authorization and execution** (YAML Policy-as-Code, MCP Tool Gateway, human T2 approval tokens, and independent source-system read-back).

### High-Level System Context

```mermaid
flowchart TD
    User["Customer / Supervisor / Admin"] --> Web["React + Vite Console (Tailwind + shadcn/ui + React Flow)"]
    Web -->|REST / WebSocket| API["FastAPI Gateway & Auth/RBAC"]
    API --> Orch["LangGraph Central Orchestrator"]
    API --> Celery["Celery Async Workers (Target)"]
    API --> S3["S3-Compatible Storage (Target Attachments)"]

    Orch --> Guard["Guardrails (Firewall + PII / Presidio Target)"]
    Orch --> LLM["LiteLLM Gateway (Target: Gemini Pro / Flash / Fallbacks)"]
    Orch --> Policy["Deterministic YAML PolicyEngine"]
    Orch --> MCP["MCP Tool Gateway (Allow-lists + Idempotency + T2 Tokens)"]

    Orch --> Check["Durable Checkpoints (PostgresSaver / SqliteSaver)"]
    Orch --> PG["PostgreSQL + pgvector (Alembic Target)"]
    API --> Redis["Redis (Case Locks + Celery Broker Target)"]

    MCP --> Conn["EnterpriseConnector Interface"]
    Conn --> Sim["SimulatedEnterpriseServices (Dev/Demo)"]
    Conn --> Ext["Live CRM / OMS / Billing / Carrier / Ticketing"]
    ExtPay["External Human Payment System"] -.->|Signed Webhook Reconciliation| API

    API --> Obs["Langfuse (Target) + Prometheus + Grafana"]
```

---

## 2. Module Boundaries

| Layer / Module | Location | Responsibility | Forbidden Coupling |
| :--- | :--- | :--- | :--- |
| **Monorepo Presentation (`Phase 01+`)** | `apps/web/src/` | React + Vite + TypeScript frontend consuming `@quorum/contracts` | Must never enforce authorization or compute policy eligibility |
| **Monorepo API, Security, Intake, Knowledge, Policy & MCP (`Phase 01–07`)** | `apps/api/quorum_api/` | OIDC/RBAC/tenant auth (`security/`), Presidio PII scrubbing, omnichannel intake/classifier/duplicate intelligence (`intake/`), KB & Retrieval Agent (`knowledge/`, `retrieval/`, [RETRIEVAL_ARCHITECTURE.md](./RETRIEVAL_ARCHITECTURE.md)), YAML Policy-as-Code & HMAC Approval Credentials (`policy/`), 7-step MCP Tool Gateway & direct-write guard (`mcp/`, [MCP_GATEWAY.md](./MCP_GATEWAY.md)), 6 enterprise sandbox APIs (`sandbox/`), `/api/v1/*` | Inbound/retrieved text strictly untrusted; agents must call allow-listed MCP tools and never touch DBs or payout funds |
| **Channel, Embedding & Enterprise Adapters (`Phase 01–05`)** | `integrations/quorum_integrations/` | Channel adapters (`web_form`, `chat`, `email`, `ticket_api`), configurable `EmbeddingProvider`, OTP delivery, malware scanner, S3 storage, and `EnterpriseAdapter` clients | Must remain strictly behind typed protocol interfaces |
| **Legacy Prototype Reference** | `backend/app/`, `frontend/src/` | Baseline PS04 LangGraph orchestrator, YAML `PolicyEngine`, `MCPToolGateway`, `audit_chain`, and 3-role UI (pending Phase 05+ migration) | Must never touch enterprise DB tables directly; must use `MCPToolGateway` |

---

## 3. End-to-End Resolution & Verification Sequence

```mermaid
sequenceDiagram
    participant C as Customer
    participant API as FastAPI + Auth
    participant O as LangGraph Orchestrator
    participant I as Intake & Classifier
    participant R as Retrieval (MCP T0)
    participant P as Policy Verifier
    participant H as Supervisor (T2)
    participant E as Executor (MCP T1/T2)
    participant V as Verifier (MCP T0)
    participant A as Audit Chain & Receipt

    C->>API: Submit ticket (Email / Chat / Web Form / API)
    API->>O: Acquire case lock & start/resume thread
    O->>I: Normalize, link duplicates, scan firewall, classify
    I-->>O: NormalizedCase + Classification + Plan
    O->>R: Fetch CRM, OMS (circuit breaker -> Billing+Carrier), KB
    R-->>O: VerifiedFacts (facts_degraded flag + masked PII if unverified)
    O->>P: Evaluate deterministic YAML policy rules
    P-->>O: PolicyEvaluationResult (tier T0/T1/T2 + clause_id)

    alt T2 Consequential Action
        O->>API: interrupt() -> AWAITING_APPROVAL + create ApprovalRequest
        H->>API: Approve & mint single-use T2 token
        API->>O: Command(resume=approval_token)
    end

    O->>E: Execute allow-listed MCP write with idempotency key (+ T2 token)
    E-->>O: ActionResult (or PENDING_SYSTEM_RECOVERY)
    O->>V: Read back source-system after-state
    V->>V: Compare before -> after diff vs expected post-condition
    alt Verification Passed
        V->>A: Append audit entry & write ResolutionProofReceipt
        O->>C: Communicator sends verified reply with IDs & clause
    else Verification Mismatch (max 2 replans)
        O->>E: Bounded re-plan & retry
    end
```

---

## 4. Ticket & Case Lifecycle State Machine

```mermaid
stateDiagram-v2
    [*] --> RECEIVED: Inbound message accepted
    RECEIVED --> INVESTIGATING: Intake & Classifier run
    INVESTIGATING --> AWAITING_CUSTOMER: Missing order_id or OTP challenge
    AWAITING_CUSTOMER --> INVESTIGATING: Customer replies or OTP verified
    AWAITING_CUSTOMER --> ESCALATED: Max OTP attempts exceeded (fraud flag)

    INVESTIGATING --> AWAITING_APPROVAL: Policy returns T2 (high value / degraded / refund / ownership)
    AWAITING_APPROVAL --> INVESTIGATING: Human approves & mints single-use T2 token
    AWAITING_APPROVAL --> ESCALATED: Human rejects or T2 review required

    INVESTIGATING --> PENDING_SYSTEM_RECOVERY: Write target 503 or timeout queued
    PENDING_SYSTEM_RECOVERY --> INVESTIGATING: Recovery worker / retry succeeds

    INVESTIGATING --> ESCALATED: Prompt injection / legal / material conflict / replan limit
    INVESTIGATING --> RESOLVED: Verifier read-back passed & Proof Receipt written
    RESOLVED --> [*]
    ESCALATED --> [*]
```

---

## 5. Failure Handling & Resilience Architecture

- **Primary OMS Outage (`OMS 503`)**: `Retrieval` trips a circuit breaker and reconstructs order context from `Billing` + `Carrier`, tagging `facts_degraded=True`. `PolicyEngine` automatically forces `T2` human approval for mutations.
- **Transient Write Timeout**: `MCPToolGateway` retries up to `3` times with bounded backoff using the same `idempotency_key`. Persistent unavailability queues a `PendingWriteJob` and transitions the case to `PENDING_SYSTEM_RECOVERY`.
- **Verification Mismatch**: If `Verifier` read-back fails to confirm the expected post-condition, the orchestrator allows up to `max_replans = 2` bounded recovery loops before escalating (`ESCALATED`) with an evidence pack.
- **Process Crash / Restart**: LangGraph checkpoints state at every node boundary (`PostgresSaver` in production; `SqliteSaver` in local single-process dev).

---

## 6. Deployment Compatibility & Stack Gaps

- **Windows Development**: Compatible with PowerShell, Python `.venv`, local SQLite (`SqliteSaver` checkpoints), and Vite dev server (`start.ps1`).
- **Linux ARM64 Deployment**: Pure-Python and multi-arch wheels (`psycopg[binary]`, `uvicorn`, `langgraph`, `redis`) configured for multi-arch `docker buildx` (`linux/amd64,linux/arm64`).
- **Implemented vs Remaining Stack**: FastAPI + Alembic + Presidio + S3 client + LiteLLM Gemini Pro/Flash gateway + LangGraph `StateGraph` (`PostgresSaver`/`SqliteSaver`) are implemented in `apps/api`; Langfuse tracing callbacks, live Postgres RLS verification, and `apps/web` console wiring remain for subsequent phases.
