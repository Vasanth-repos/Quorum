# System Architecture — Quorum (Final Release Architecture)

**Version:** `1.0.0-rc1`  
**Product:** Quorum — Autonomous Support Resolution Platform  
**Status:** Staging-Ready / Pilot-Candidate Pre-Production (Not Production-Ready until external vendor sandboxes, managed cloud Postgres/Redis integration, and external OIDC sign-off complete)

---

## 1. Core Architectural Blueprint

Quorum strictly separates **probabilistic reasoning** (Gemini Pro planner + Gemini Flash communicator via LiteLLM) from **deterministic authorization, isolated tool execution, and source-system read-back verification**.

```mermaid
flowchart TD
    Cust["Customer Portal & Omnichannel Intake"] --> Web["apps/web (React + Vite + TypeScript + Tailwind + shadcn/ui + React Flow)"]
    Sup["Supervisor / Finance / Tenant Admin"] --> Web
    Web -->|HTTPS / WSS + OIDC JWT + CSRF| API["apps/api (FastAPI, Uvicorn, Correlation/Backpressure Middleware)"]

    API --> Sec["Security & Privacy (OIDC/JWKS, RBAC, Tenant Isolation, OTP, Presidio PII + Malware Quarantine)"]
    API --> Intake["Phase 04 Omnichannel Intake, Classifier & Cross-Channel Duplicate Detector"]
    API --> Orch["Phase 08 LangGraph StateGraph (7 Specialist Agents + Durable Checkpointer)"]
    API --> Worker["apps/worker (Celery Async Jobs, Retries, Telemetry Purge)"]
    API --> S3["S3-Compatible Object Storage (Attachments & Archives)"]

    Orch --> LLM["LiteLLM Gateway (Gemini Pro / Flash + Budgets + Degraded Fallback)"]
    Orch --> KB["Hybrid Knowledge Engine (pgvector + BM25 + Tenant/Access Pre-Filtering)"]
    Orch --> Pol["Deterministic YAML PolicyEngine (T0 / T1 / T2 + Single/Dual Approval Token Binding)"]
    Orch --> MCP["MCP Tool Gateway (Allow-lists, Pydantic Schemas, Idempotency, PII Redaction)"]
    Orch --> Ver["Independent Verifier + ResolutionProofReceipt + SHA-256 Audit Chain"]

    MCP --> Adapters["integrations/ (Sandbox Adapters OR Capability-Declared Zendesk/Shopify/HubSpot/EasyPost/Resend/Stripe Connectors)"]
    API --> DB["PostgreSQL 16 + pgvector (Prod/Staging) / SQLite WAL (Local Dev)"]
    API --> Redis["Redis 7 (Celery Broker, Rate Limits & Locks)"]
    API --> Obs["Prometheus (/metrics) + Grafana Dashboards + Privacy-Redacted Langfuse Tracing"]
```

---

## 2. Monorepo Module Boundaries

| Module | Location | Responsibility | Strictly Enforced Invariant |
| :--- | :--- | :--- | :--- |
| **Web Portal & Command Centre** | `apps/web/src/` | Customer Portal & Role-Aware Supervisor Command Centre (`@quorum/contracts`) | Never computes policy eligibility, never exposes internal prompts or approval tokens |
| **Core API & Workflows** | `apps/api/quorum_api/` | FastAPI routers (`/api/v1/*`, `/health/*`, `/metrics`), Intake, KB, Policy, MCP, LangGraph, Verifier, Resilience, Observability, Release | Every tenant query is strictly tenant-scoped; no direct database writes from agents |
| **Background Worker** | `apps/worker/quorum_worker/` | Celery task execution, `correlation_id` signal propagation, graceful shutdown | Shares typed contracts & DB without bypassing gateway rules |
| **Shared Contracts** | `packages/contracts/` | Canonical Python Pydantic v2 + TypeScript types | Single source of truth across API, workers, and UI |
| **Enterprise Integrations** | `integrations/quorum_integrations/` | `EnterpriseAdapter` protocol & real vendor connectors (`zendesk`, `shopify`, `hubspot`, `easypost`, `resend`, `stripe`) | Missing provider idempotency/reversal forces automated actions to escalate cleanly; live refund disbursement is absent |
| **Policy Packs** | `policies/` | Version-controlled YAML rule packs & pure AST evaluator | Never imports LLM clients or `eval()` |
| **Infrastructure & K8s** | `infrastructure/` | Multi-stage non-root Dockerfiles, Compose profiles, K8s manifests + TLS/NetworkPolicy, Prometheus/Grafana alerts | Chaos fault injection permanently blocked when `QUORUM_ENV=production` |
