# Project State — Quorum

**Last Updated:** 2026-12-13  
**Current Branch:** `vs`  
**Phase Status:** **Phase 05 (Enterprise Knowledge & Retrieval Engine) Implemented — Pre-Production (NOT Production-Ready)**

---

## 1. Phase 01–05 Implementation Status

| Component | Location | Status | Notes |
| :--- | :--- | :--- | :--- |
| **Shared Contracts** | `packages/contracts/` | **Implemented** | Core foundation, Phase 02 sandbox (`sandbox.py`, `sandbox.ts`), Phase 03 security (`security.py`), Phase 04 omnichannel intake (`intake.py`, `intake.ts`), and Phase 05 KB/Retrieval contracts (`knowledge.py`, `knowledge.ts`) |
| **API Foundation** | `apps/api/quorum_api/` | **Implemented** | Typed `ApiSettings` + `validate_production_posture()`, SQLAlchemy 2.0, Presidio-scrubbed JSON logs, request size limit (`413`), unified `ErrorResponse`, `/health/live`, `/health/ready`, `/api/v1/*` |
| **Alembic Migrations** | `apps/api/alembic/` | **Implemented** | `0001` foundation + `0002` sandbox + `0003` auth/privacy + `0004` intake + `0005_phase05_knowledge_retrieval` (`kb_documents`, `kb_chunks`) |
| **Phase 05 Knowledge & Retrieval Engine** | `apps/api/quorum_api/knowledge/`, `retrieval/`, `routes_knowledge.py` | **Implemented** | PDF (`pypdf`)/Markdown/Text/Approved-HTML upload validation + malware scan, SHA-256 content hashing, document versioning & superseding, effective/expiration exclusion, metadata-aware chunking, configurable `EmbeddingProvider`, pgvector + BM25 + reranking hybrid search pre-filtered by tenant/access-level/expiry, citations (`untrusted_data=True`), reindex/delete, synthetic tenant policy pack (`policies/quorum_synthetic_v1.yaml` incl. Clause `§4.2`), and scoped 6-system Retrieval Agent with explicit `COMPLETE`/`INCOMPLETE`/`CONFLICTING` states & source-of-truth rules |
| **Phase 04 Omnichannel Intake & Intelligence** | `apps/api/quorum_api/intake/`, `routes_intake.py` | **Implemented** | Canonical ingestion across `web_form`, `chat`, `email`, `ticket_api`; structured Intake & Classifier agents; 48h duplicate detector (`AUTO_MERGE`, `UNCERTAIN_REVIEW`, strict cross-customer non-merge); 10-state lifecycle & SLA deadlines |
| **Phase 03 Auth, RBAC & Privacy** | `apps/api/quorum_api/security/`, `routes_security.py` | **Implemented** | RS256 local OIDC + `PyJWKClient` prod verification, 6 backend roles, `MinimalCustomerView`, tenant/ownership isolation, CSRF protection, CRM-verified OTP, Presidio PII redaction, malware quarantine, and audit trail |
| **Adapters & Connectors** | `integrations/quorum_integrations/` | **Implemented** | `ChannelAdapter`, `EmbeddingProvider`, `OTPDeliveryAdapter`, `MalwareScannerAdapter`, `S3StorageClient`, and enterprise adapters |
| **6 Enterprise Sandbox APIs** | `apps/api/quorum_api/sandbox/` | **Implemented** | CRM, OMS, Billing, Carrier, Ticketing, Payments (draft-only) under `/api/v1/sandbox/*` with mandatory RBAC, `principal.tenant_id` scoping, ownership checks, and `403` lock in `production` |
| **Deterministic Seeder** | `apps/api/quorum_api/sandbox_seed.py` | **Implemented** | Reproducible seeded generator (`20` `@example.invalid` customers, `8` SKUs, `50` orders incl. `#8841`, `210` labeled tickets) + `seed_security_directory()` + `seed_synthetic_kb_pack()` |
| **Background Worker** | `apps/worker/quorum_worker/` | **Implemented** | Celery app + Redis broker/backend + `quorum.worker.execute_test_job` task; worker endpoints protected by RBAC |
| **Frontend Foundation** | `apps/web/` | **Implemented (Scaffold)** | React + Vite + TypeScript + Tailwind CSS + ESLint + Vitest (Phase 03–05 UI workflows deferred to upcoming UI phase) |
| **Infrastructure** | `infrastructure/` | **Implemented** | Multi-arch (`linux/amd64`, `linux/arm64`) Dockerfiles + Compose (`pgvector`, `redis`, `minio`, `migrate`, `api`, `worker`, `web`) |
| **Test Suites** | `tests/` | **Implemented** | Unit (`5`), Integration (`22` incl. Phase 02 sandbox, Phase 03 security, Phase 04 intake, Phase 05 KB/Retrieval), Labeled Evaluation (`3`: classification + duplicate detection + retrieval quality), E2E (`1`) |
| **Legacy Prototype Reference** | `backend/`, `frontend/` | **Preserved** | Intact baseline PS04 implementation pending migration of Policy Verifier, Executor, Verifier & Communicator into `apps/api` |

---

## 2. Verified Commands & Results (Observed 2026-12-13)

| Check | Command | Observed Result |
| :--- | :--- | :--- |
| **Python Formatting** | `.\.venv\Scripts\python.exe -m ruff format --check packages integrations policies apps/api apps/worker tests` | **Passed** (`87 files already formatted`) |
| **Python Lint** | `.\.venv\Scripts\python.exe -m ruff check packages integrations policies apps/api apps/worker tests` | **Passed** (`All checks passed!`) |
| **Python Type Check** | `.\.venv\Scripts\python.exe -m mypy` | **Passed** (`Success: no issues found in 68 source files`) |
| **Phase 01–05 Pytest Suite** | `.\.venv\Scripts\python.exe -m pytest -v tests` | **Passed** (`31 passed` in `55.24s` — includes Phase 01–04 plus PDF/MD/TXT/HTML KB ingestion, hashing/versioning, reindex/delete, cross-tenant & access-level pre-filtering, expired policy exclusion, synthetic `§4.2` policy citations, Retrieval Agent provenance/freshness/conflict/incomplete states, and labeled retrieval Precision/MRR eval) |
| **Frontend Checks (`apps/web`)** | `cd apps\web; npm run lint; npm run typecheck; npm test; npm run build` | **Passed** (`eslint`, `tsc --noEmit`, `1` Vitest test, `vite build`) |

---

## 3. Known Blockers & Remaining Scope

1. **Docker Engine Unavailable on Local Host**: `docker`, `podman`, `psql`, `redis-server`, and `minio` are not installed on this Windows machine; live multi-container Postgres + `pgvector` execution remains unverified locally and must be run on a Docker-capable host or CI runner (note: `pgvector` SQL query path is implemented in `apps/api/quorum_api/knowledge/search.py`, while SQLite tests execute the normalized dense cosine path).
2. **PostgreSQL Row-Level Security (RLS) Pending Live Postgres**: Migrations (`0001`–`0005`) and tenant/access-level SQL pre-filtering ran cleanly against SQLite; PostgreSQL RLS policies await a live Postgres instance.
3. **Downstream LangGraph Agents (`Policy Verifier`, `Executor`, `Verifier`, `Communicator`) & `apps/web` Console Remaining**: Phase 05 completed Knowledge & Retrieval into `apps/api`; Policy Verifier, `MCPToolGateway` cryptographic `T2` execution, Verifier read-back receipts, Communicator, and `apps/web` console wiring remain for subsequent phases.
