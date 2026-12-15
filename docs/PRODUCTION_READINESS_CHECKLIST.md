# Production Readiness Checklist — Quorum `1.0.0-rc1`

**Honest Classification:** **STAGING-READY / PILOT-CANDIDATE PRE-PRODUCTION** *(NOT Production-Ready)*

| Category | Control / Evidence | Local / CI Verified | Production Prerequisite Status |
| :--- | :--- | :---: | :--- |
| **Security & Auth** | OIDC fail-closed config, 6-role RBAC, tenant isolation, OTP rate/lockout, SAST (`0` AST `eval()`), secret scan (`0` leaks), staging DAST (`401` lockdown) | **YES** | **OPEN:** Configure corporate IdP JWKS + KMS/ExternalSecret store |
| **Privacy & Data Retention** | Presidio PII + `QUORUM_OTP_CODE` redaction on logs/LLM/Langfuse traces, retention purge (`/api/v1/observability/retention/purge`), customer data scrub (`/api/v1/release/retention/delete-customer-data`), off-host checkpoint caveats documented | **YES** | **OPEN:** Configure off-host WORM S3/SIEM audit checkpoint sink |
| **Policy & Financial Safety** | Deterministic YAML rules, T2 single-use HMAC approvals, dual-approver refunds (`> INR 10,000`), zero auto-disbursement, fail-closed `unknown` | **YES** | **OPEN:** Replace synthetic policy pack with legal/finance-signed tenant YAML |
| **Resilience & Fault Safety** | Bounded retries (`<=3`), replans (`<=2`), circuit breakers, DLQ reconciliation, `100%` safe fault handling in 220×3 benchmark, prod chaos lockout | **YES** | **YES** |
| **Evaluation Benchmarks** | Held-out 110×3: `100%` routine resolution, `95.45%` pass^3, `100%` duplicate F1, `95.45%` policy accuracy, `100%` escalation recall, `0` unauthorized T2 writes | **YES** (`test_double`) | **OPEN:** Re-run evaluation in staging with live Gemini Pro/Flash credentials |
| **Observability & Load** | Low-cardinality Prometheus `/metrics`, Grafana dashboard/alerts, correlation IDs, Langfuse redacted ingestion, `10/50/100` concurrent load (`0%` error rate locally) | **YES** (`SQLite WAL`) | **OPEN:** Run 100+ concurrency benchmark against live PostgreSQL + Redis + Celery |
| **Support & Operational Procedures** | [ADMIN_GUIDE.md](./ADMIN_GUIDE.md), [CUSTOMER_GUIDE.md](./CUSTOMER_GUIDE.md), [OPERATIONAL_RUNBOOKS.md](./OPERATIONAL_RUNBOOKS.md) (OMS outage, payment uncertainty, crash recovery, rollback, DR, incident triage), guided `shadow`-mode onboarding | **YES** | **OPEN:** Complete on-call rotation handover & staging game-day drill |
| **Backup, DR & Release Gates** | Automated `backup_restore.py` SHA-256 + integrity verification, `release_gate.py`, non-root multi-stage Docker & K8s TLS/NetworkPolicies | **YES** (`SQLite`) | **OPEN:** Verify `pg_dump` / `pg_restore` against managed PostgreSQL in staging |
| **External Integrations** | MockTransport contracts + webhook signatures verified across Zendesk, Shopify, HubSpot, EasyPost, Resend, Stripe | **Mocked** | **OPEN:** Supply sandbox keys & verify live partner webhooks before shadow pilot |
