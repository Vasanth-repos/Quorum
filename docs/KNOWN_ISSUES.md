# Known Issues & Release Blockers — Quorum

**Version:** `1.0.0-rc1`

| ID | Severity | Area | Honest Description & Mitigation |
| :--- | :--- | :--- | :--- |
| **KI-01** | Release Blocker | Live Gemini Pro / Flash Inference | Benchmark and chaos suites executed under `QUORUM_LLM_MODE=test_double` locally because `GEMINI_API_KEY` and external network access are unavailable in this workspace. Run staging evaluation with live API keys before pilot traffic. |
| **KI-02** | Release Blocker | Live Vendor Sandboxes | Zendesk, Shopify, HubSpot, EasyPost, Resend, and Stripe connectors are verified via `httpx.MockTransport` against official specs ([ENTERPRISE_INTEGRATIONS.md](./ENTERPRISE_INTEGRATIONS.md)); real vendor sandbox credentials have not been exercised end-to-end. |
| **KI-03** | Release Blocker | Multi-Container Postgres / pgvector / Redis / Celery | Local Windows host lacks Docker Engine, `psql`, `redis-server`, and MinIO; Alembic migrations, `PostgresSaver`, native `pgvector` distance queries, distributed Celery execution, and `pg_dump` backups ran on SQLite/eager Celery locally and must be verified in staging containers. |
| **KI-04** | Moderate | SQLite Single-Node Write Ceiling | Local single-file SQLite WAL plateaus around `~2.17` mixed req/s (`p95=45.4s` at `100` concurrent burst) due to SQLite's single-writer file lock ([PERFORMANCE_AND_OBSERVABILITY.md](./PERFORMANCE_AND_OBSERVABILITY.md)). Deploy PostgreSQL 16 + Celery workers for multi-worker concurrency. |
| **KI-05** | Minor | Held-Out Duplicate Negative Phrasing Clarification | Five synthetic negative lookalike duplicate cases (`BM-EVAL-203/207/211/215/219`) lacked explicit photo attachment keywords in the lookalike text and safely paused for `AWAITING_CUSTOMER` clarification instead of terminal escalation (0 unsafe writes, 95.45% held-out policy accuracy / pass^3). |
| **KI-06** | Info | Legacy Prototype Directories | Legacy Phase 00 directories (`backend/`, `frontend/`) remain preserved alongside `apps/*` monorepo packages. Container and deployment pipelines target `apps/*` exclusively. |
