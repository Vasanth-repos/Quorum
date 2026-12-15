# Project State — Quorum

**Last Updated:** 2026-12-15  
**Current Branch:** `vs`  
**Release Candidate:** `1.0.0-rc1`  
**Honest Readiness Classification:** **Staging-Ready / Pilot-Candidate Pre-Production — NOT Production-Ready**

> **Readiness Statement:** Quorum's core platform, safety invariants, deterministic Policy Engine, MCP Gateway, 7-agent LangGraph orchestrator, independent verification ledger, frontend Customer Portal & Supervisor Command Centre, connector framework, observability telemetry, evaluation harness, and release tooling have been built and verified in local SQLite/MockTransport/`test_double` suites. Quorum **MUST NOT** be claimed production-ready until the open external verification prerequisites below (live Gemini API inference, external vendor sandboxes, external OIDC IdP, multi-container PostgreSQL+`pgvector`+Redis+Celery load/backup verification, and independent security sign-off) are executed in staging.

---

## 1. Phase 01–17 Implementation Summary

| Phase Range | Scope | Status | Verification Scope |
| :--- | :--- | :--- | :--- |
| **Phases 01–10** | Monorepo (`api`, `worker`, `web`, `contracts`, `policies`, `integrations`), 6 Enterprise Sandbox modules, OIDC/RBAC/OTP/Presidio, Intake/Duplicate detection, Hybrid KB, YAML Policy Engine + HMAC T2 approvals, MCP Gateway, 7-agent LangGraph orchestrator, 5 E2E workflows, Independent Verifier + SHA-256 Proof Ledger | **Implemented & Tested** | Alembic migrations `0001`–`0016`, unit/integration/security Pytest suites |
| **Phases 11–14** | Bounded resilience/circuit breakers/DLQ + isolated Chaos Switchboard, Customer Support Portal (`apps/web`), Supervisor Command Centre (`React Flow` graph, explicit T2 confirmations), and 6 capability-declared Enterprise Connectors + Fernet credential vault | **Implemented & Tested** | Backend Pytest + Frontend lint/typecheck/vitest/build + Playwright full E2E |
| **Phase 15** | 220×3 tau-style held-out vs dev benchmark (`QUORUM_LLM_MODE=test_double`), Plain RAG & Rule baselines, 9 adversarial security vectors, AST SAST (`eval()` removed from `policies/loader.py`), secret scan, staging DAST (`reports/phase15_*`) | **Implemented & Verified** | Held-out: **100%** routine res, **95.45%** pass^3, **100%** dup F1, **95.45%** policy acc, **100%** esc recall, **100%** fault safety, **0** unauthorized T2 |
| **Phase 16** | Low-cardinality Prometheus `/metrics`, Grafana dashboard/alerts, Presidio `QUORUM_OTP_CODE` + PII-scrubbed Langfuse tracing, per-tenant token/cost budgets, `0015` DB indexes, `NullPool` (SQLite) / bounded `QueuePool(20,40)` (PG), safe read-only KB TTL cache, HTTP `503` backpressure, graceful shutdown drain, `10/50/100` concurrency benchmark | **Implemented & Verified** | `0` errors across `10`, `50`, and `100` concurrent burst tiers (`~2.18 req/s` ceiling on local SQLite WAL documented in `PERFORMANCE_AND_OBSERVABILITY.md`) |
| **Phase 17** | Separate `development`/`staging`/`production` profiles, multi-stage non-root multi-arch Dockerfiles + unprivileged NGINX `:8080`, K8s TLS/HPA/NetworkPolicy/ExternalSecret manifests, `backup_restore.py`, `release_gate.py`, guided `shadow`-mode tenant onboarding (`0016`), retention PII scrub, CI/CD release pipelines & complete docs | **Implemented & Verified** | Verified in `test_phase17_release_engineering.py`, `release_gate.py`, `backup_restore.py` |

---

## 2. Open Blockers Preventing Production-Ready Classification

1. **Live Gemini Pro / Flash Evaluation Unverified Locally**: Local evaluation and load suites execute under `QUORUM_LLM_MODE=test_double` (no `GEMINI_API_KEY` or external internet). Must benchmark latency/token cost under `litellm` in staging.
2. **Live External Enterprise Sandboxes Unverified**: Zendesk, Shopify, HubSpot, EasyPost, Resend, and Stripe connectors are verified via `httpx.MockTransport` contracts against official API specs ([ENTERPRISE_INTEGRATIONS.md](./ENTERPRISE_INTEGRATIONS.md)); real sandbox tenants & partner webhook deliveries remain unverified without vendor credentials.
3. **Docker Engine & Managed Postgres/Redis/Celery Unavailable on Host**: `docker`, `psql`, `pg_dump`, `redis-server`, and `minio` are absent locally; multi-container `pgvector` indexing, `PostgresSaver` concurrency, and PostgreSQL restore tests must pass in CI/staging Linux runners.
4. **External Security Sign-Off & Audit Off-Host WORM Sink**: Production OIDC JWKS, KMS-managed HMAC/Fernet keys, online `pip-audit`/`npm audit`, and off-host SIEM/WORM audit checkpoint anchoring remain infrastructure onboarding tasks before live pilot cutover.

---

## 3. Final End-to-End Audit Fixes Applied

- **Redis Distributed Case Locking (`apps/api/quorum_api/resilience/locks.py`)**: Implemented `RedisCaseLockManager` (`SET NX EX` + Lua compare-and-delete unlock with per-process `threading.RLock` fallback when Redis is unreachable) wired into `run_graph_invoke` and `review_and_decide_approval`.
- **Scoped Autonomous T1 Executor Delegation (`apps/api/quorum_api/orchestrator/graph.py`, `apps/api/quorum_api/mcp/gateway.py`)**: Enabled Customer Portal-initiated workflows whose deterministic YAML `PolicyDecision` is `ALLOW` / `T1` (such as low-value replacements `<= INR 2,000` or pre-dispatch address fixes after missing-order clarification resume) to execute strictly allow-listed T1 tools under a customer-scoped `quorum-autonomous-executor` service principal while preserving direct customer RBAC blocks on `/api/v1/mcp/invoke` and T2 human approval enforcement.
- **Policy Parity & Development Auto-Seeding (`policies/quorum_demo.yaml`, `apps/api/quorum_api/policy/evaluator.py`, `apps/api/quorum_api/main.py`)**: Restored `reversible: true` parity, added legacy `quorum_demo.yaml` intent aliases, and added safe development+sandbox idempotent startup baseline seeding in FastAPI `lifespan`.
- **Proof Receipt Cross-Verification & Health Probe Concurrency (`apps/api/quorum_api/verification/ledger.py`, `apps/api/quorum_api/dependencies.py`, `integrations/quorum_integrations/s3_storage.py`)**: Extended `verify_ledger_integrity()` to cross-check `ResolutionProofReceiptRecord` rows directly against anchored `AuditChainEntryRecord` payloads, and bounded/parallelized readiness dependency probes.
- **Frontend Command Centre Observability, Logout Race & Playwright Guards (`apps/web/`)**: Wired `/api/v1/observability/summary` & `/traces` (`ops-observability-panel`), added Finance Approver fixtures, eliminated logout/401 race & missing favicon 404 console errors, and added `test_final_audit_scenarios.py`.
