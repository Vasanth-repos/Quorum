# Implementation Roadmap — Quorum

**Current Position:** End of **Phase 00 (Inspection, Governance & Architecture Documentation)**  
**Next Step:** **Phase 01 (Core Platform Hardening, Persistence & Auth)**

---

## Phase Overview

```mermaid
flowchart LR
    P0["Phase 00: Baseline & Docs (Done)"] --> P1["Phase 01: Auth, Multi-Tenancy & Alembic/Postgres"]
    P1 --> P2["Phase 02: LiteLLM, Presidio, S3 & Langfuse"]
    P2 --> P3["Phase 03: Celery Workers, Live Connectors & External Payments"]
    P3 --> P4["Phase 04: Tailwind + shadcn/ui Console & ARM64 Packaging"]
    P4 --> P5["Phase 05: Load, Security & Production Release Gates"]
```

---

## Phase 01 — Persistence, Auth Hardening & Multi-Tenancy
- **Scope**:
  - Introduce **Alembic** migrations (`alembic/`), replacing `Base.metadata.create_all()` in runtime startup.
  - Enforce `PostgresSaver` + PostgreSQL + Redis in non-local environments; remove ephemeral `/tmp` fallback outside explicit dev mode.
  - Add `tenant_id` isolation across all models, queries, WebSocket channels (authenticated WS with Redis Pub/Sub), and API routes.
  - Harden auth (`QUORUM_AUTH_REQUIRED=true` in staging/prod, startup check rejecting default JWT secret or `"*"` CORS, disable Chaos Switchboard in `production` env, CSPRNG OTP generation).
  - Consolidate duplicate `kb/` and `policy_pack/` directories cleanly.
- **Exit Criteria**: Postgres + Redis integration tests pass in CI; Alembic `upgrade/downgrade` verified; tenant isolation & RBAC tests pass with `QUORUM_AUTH_REQUIRED=true`.

## Phase 02 — Enterprise AI Pipeline, Presidio, S3 & Langfuse
- **Scope**:
  - Integrate **LiteLLM** (`backend/app/services/llm.py`) with configurable Gemini Pro (planner) and Gemini Flash (worker) + fallback model routing, structured JSON schema enforcement, and offline deterministic test mode.
  - Integrate **Microsoft Presidio** (`AnalyzerEngine` + `AnonymizerEngine`) in `backend/app/guardrails/pii.py` with Windows & Linux ARM64 dependency verification.
  - Implement **S3-compatible** attachment upload/download (`case_attachments`, pre-signed URLs, SHA-256 checksums, malware scan status gate).
  - Instrument **Langfuse** traces/spans across orchestrator and agent nodes with PII-scrubbed attributes.
- **Exit Criteria**: Presidio, S3 (MinIO/LocalStack in CI), LiteLLM mocked/live contract tests, and Langfuse span hooks verified.

## Phase 03 — Async Execution (Celery), Live Enterprise Connectors & External Payments
- **Scope**:
  - Introduce **Celery** workers + Redis broker/backend for async ticket processing, `PendingWriteJob` recovery retries, and background evaluation runs.
  - Implement concrete `EnterpriseConnector` adapters for target CRM, OMS, Billing, Carrier, and Ticketing systems (preserving `SimulatedEnterpriseServices` strictly for local dev/tests).
  - Move refund disbursement out of Quorum: keep `RefundDraft` staging in Quorum, and add signed webhook reconciliation (`POST /api/webhooks/payments/refund-settled`) from the external human-controlled payment system.
  - Remove plaintext `approval_token` persistence from `pending_write_jobs`.
- **Exit Criteria**: Celery worker recovery E2E tests pass; external payment webhook signature + replay protection tests pass; zero simulated connectors active in staging profile.

## Phase 04 — Frontend Modernization (Tailwind + shadcn/ui) & Multi-Arch ARM64 Packaging
- **Scope**:
  - Migrate `frontend/` from custom CSS to **Tailwind CSS** + **shadcn/ui** component primitives while preserving React Flow and all 3 workspaces (`Support Portal`, `Approvals`, `Operations & Audit`).
  - Add **Vitest** component tests and **Playwright** E2E suite.
  - Update `.github/workflows/docker-ghcr.yml` for multi-architecture builds (`linux/amd64`, `linux/arm64`) and verify Windows + ARM64 developer/runtime parity.
- **Exit Criteria**: `tsc`, `vite build`, Vitest, Playwright, and multi-arch Docker Compose checks green.

## Phase 05 — Security Hardening, Load Testing & Production Release Readiness
- **Scope**:
  - Full-graph 200-ticket `pass^3` + expanded red-team evaluation against PostgreSQL + Redis + Celery.
  - Concurrency/load tests on `CaseLockManager`, duplicate linking, and audit chain append throughput; S3 WORM / external anchoring for `audit_chain`.
  - Independent security & penetration testing review of auth, RBAC, MCP gateway, Presidio PII boundaries, and webhook signing.
- **Exit Criteria**: All release gates in `docs/PRODUCT_REQUIREMENTS.md` Section 7 signed off.
