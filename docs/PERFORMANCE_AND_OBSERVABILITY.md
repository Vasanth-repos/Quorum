# Quorum Performance & Observability Engineering — Phase 16 Report

**Status:** Implemented & Measured (`test_double` + Local SQLite WAL; PostgreSQL Multi-Container Load Pending Live Docker/PG Environment)  
**Test Suite:** [test_phase16_load_benchmark.py](../tests/performance/test_phase16_load_benchmark.py)  
**Machine-Readable Report:** [phase16_load_report.json](../reports/phase16_load_report.json)

---

## 1. Telemetry, Correlation & Privacy Architecture

1. **End-to-End Correlation Propagation (`X-Correlation-ID`)**:
   - HTTP requests bind `X-Correlation-ID` & `X-Request-ID` in [middleware.py](../apps/api/quorum_api/middleware.py) (`correlation_id_var`), Celery jobs propagate via `headers["correlation_id"]` and Celery `task_prerun`/`task_postrun` signals ([celery_app.py](../apps/worker/quorum_worker/celery_app.py)), MCP tool gateway logs and security audit events stamp `correlation_id`, Langfuse spans carry `correlation_id`, and external connectors use `outbound_correlation_headers(...)` ([base.py](../integrations/quorum_integrations/connectors/base.py)).
2. **Privacy-Aware Langfuse Tracing ([langfuse_client.py](../apps/api/quorum_api/observability/langfuse_client.py))**:
   - Deterministic `correlation_id` sampling (`quorum_langfuse_sample_rate`), HTTP batch export to `/api/public/ingestion`, persistent summary audit table (`telemetry_traces`), and configurable retention purge (`POST /api/v1/observability/retention/purge` or `quorum_telemetry_retention_days=30`).
   - **PII & Secret Protection**: `redact_pii_text` / `redact_pii_dict` ([pii.py](../apps/api/quorum_api/security/pii.py)) — upgraded in Phase 16 with `QUORUM_OTP_CODE` Presidio pattern detection — scrubs emails, phones, cards, PANs, JWT/API tokens, and inline OTPs BEFORE trace storage or external export.
3. **Prometheus Metrics & Grafana Alerts ([metrics.py](../apps/api/quorum_api/observability/metrics.py), [infrastructure/observability/](../infrastructure/observability/))**:
   - `GET /metrics` exposes `quorum_http_requests_total`, `quorum_http_request_duration_seconds`, `quorum_active_in_flight_requests`, `quorum_backpressure_rejections_total`, `quorum_mcp_tool_calls_total`, `quorum_mcp_tool_duration_seconds`, `quorum_model_requests_total`, `quorum_model_latency_seconds`, `quorum_model_tokens_total`, `quorum_model_cost_usd_total`, `quorum_case_cost_usd`, `quorum_workflow_completions_total`, `quorum_verified_resolution_rate`, `quorum_escalation_rate`, `quorum_approval_rate`, `quorum_circuit_breaker_state`, `quorum_db_pool_size`, `quorum_db_pool_checked_out`, `quorum_worker_queue_depth`, `quorum_worker_oldest_job_age_seconds`, `quorum_worker_health_up`, `quorum_sla_violations_total`, and `quorum_verification_failures_total`.
   - **Strict Low-Cardinality Enforcement**: `assert_low_cardinality_labels()` rejects forbidden labels (`customer_id`, `user_id`, `email`, `phone`, `otp`, `case_id`, `ticket_id`, `workflow_id`, `token`, `secret`, `correlation_id`, `request_id`, `trace_id`). HTTP routes normalize resource IDs to `{id}`.
4. **Per-Tenant Model Budgets ([budgets.py](../apps/api/quorum_api/observability/budgets.py))**:
   - Tracks daily tokens & estimated USD cost in `tenant_model_usage` (`tenant_model_budgets` per-tenant overrides via `GET`/`PUT /api/v1/observability/budgets/current`). Exceeding threshold (`85%` warning, `100%` critical) emits persistent `OperationalAlertRecord` and degrades live LLM calls cleanly without ever bypassing `PolicyEngine` or human approval gates.

---

## 2. Optimizations, Safe Caching & Backpressure

| Optimization | Module / Migration | Design Guardrail |
| :--- | :--- | :--- |
| **Composite DB Indexes** | [0015_phase16_observability_indexes.py](../apps/api/alembic/versions/0015_phase16_observability_indexes.py) | Indexes hot filter/sort paths on `intake_tickets`, `workflow_runs`, `approval_requests`, `mcp_operations`, `worker_jobs`, `telemetry_traces`, `tenant_model_usage`. |
| **Bounded Connection Pools & WAL** | [db.py](../apps/api/quorum_api/db.py) | PostgreSQL enforces bounded `QueuePool(pool_size=20, max_overflow=40, pool_timeout=30, pool_recycle=1800, pool_pre_ping=True)`; file SQLite uses `NullPool` + one-time `PRAGMA journal_mode=WAL` + `busy_timeout=60000`. |
| **Safe Read-Only Cache** | [cache.py](../apps/api/quorum_api/observability/cache.py), [search.py](../apps/api/quorum_api/knowledge/search.py) | Bounded LRU+TTL (`quorum_kb_cache_ttl_seconds=60`) caches **only** tenant+access-level+doc-count-keyed KB searches; explicitly raises `RuntimeError` if called on `policy_decision`, `approval`, `mcp_write`, `auth`, or `rbac`. Invalidated immediately on KB ingest/reindex/delete. |
| **HTTP Backpressure & Graceful Drain** | [middleware.py](../apps/api/quorum_api/middleware.py), [main.py](../apps/api/quorum_api/main.py) | Rejects requests beyond `quorum_max_concurrent_requests=200` with `503 Retry-After: 2`; `lifespan` sets `shutting_down=True`, drains in-flight requests up to `quorum_shutdown_drain_seconds`, calls `reset_checkpointer()`, and disposes SQLAlchemy engine cleanly. |

---

## 3. Measured Concurrency Benchmark (Observed After Final Tuning)

Workload mix per tier (25% full LangGraph `POST /api/v1/portal/cases`, 25% `POST /api/v1/knowledge/search`, 25% `POST /api/v1/mcp/tools/invoke` OMS read, 25% `GET /api/v1/ops/overview` DB aggregation) under `QUORUM_LLM_MODE=test_double` and single-node SQLite WAL:

| Concurrent Requests | Requests | Errors | Wall Time (s) | Throughput (req/s) | p50 Latency (ms) | p95 Latency (ms) | Peak Traced Mem (MiB) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **10** | 10 | 0 (0.0%) | 7.213 | 1.39 | 2,742.13 | 7,198.83 | 6.78 |
| **50** | 50 | 0 (0.0%) | 22.958 | 2.18 | 3,857.71 | 22,274.87 | 4.52 |
| **100** | 100 | 0 (0.0%) | 45.990 | 2.17 | 9,216.77 | 45,434.80 | 9.09 |

- **Optimization Impact Observed**: Prior to tuning, concurrency 100 surfaced `79/100` `QueuePool(5, 10)` connection exhaustion failures, then `4/100` adapter concurrency limit (`8/8` on `oms`) rejections, then `6/100` SQLite WAL connect-hook lock errors. Tuning pool isolation (`NullPool` for SQLite / bounded `20+40` for Postgres), `quorum_adapter_concurrency_limit=32`, and one-time WAL setup reduced errors at `concurrency=100` from **79 to 0**.
- **Cache Hit Observation**: Read-only KB cache recorded **54 hits / 30 misses** (`64.3%` hit ratio) across the benchmark run.

---

## 4. Known Capacity Limits & Recommended Sizing

1. **Quorum Does NOT Claim Unlimited Scalability**:
   - On single-process **SQLite WAL** (`test_double`), write throughput plateaus cleanly around **2.17 mixed req/s** (`p95 = 45.4s` at `100` concurrent burst) due to SQLite's global single-writer lock across LangGraph `SqliteSaver` + workflow DB transactions.
   - Real remote Gemini Pro (`gemini/gemini-2.5-pro`) & Flash (`gemini/gemini-2.5-flash`) network inference will add `~1.5s–8.0s` per agent turn on top of DB execution latency.
2. **Recommended Staging / Pilot Sizing (PostgreSQL + Redis + Celery)**:
   - **API**: `2+` pods/containers (`2 vCPU, 2 GiB RAM` each), `quorum_db_pool_size=20`, `quorum_db_max_overflow=40`, `quorum_max_concurrent_requests=200`.
   - **Worker**: `2+` Celery workers (`2 vCPU, 2 GiB RAM` each) for async webhooks, KB re-indexing, recovery reconciliation, and telemetry purge.
   - **PostgreSQL 16 + pgvector**: Managed primary + read replica (`4 vCPU, 8 GiB RAM`, `max_connections >= 200`).
   - **Redis 7**: Dedicated cluster/instance (`1 vCPU, 1 GiB RAM`) for Celery broker & distributed locks.
