# API & Integration Contracts — Quorum (`/api/v1`)

**Version:** `1.0.0-rc1`  
**OpenAPI Spec:** `GET /api/v1/openapi.json` (`Swagger /docs`, `ReDoc /redoc`)

---

## 1. Cross-Cutting Protocol Contracts

- **Authentication**: `Authorization: Bearer <OIDC_JWT>` (or `HttpOnly` session cookie + `X-CSRF-Token`). Local development issues RS256/JWKS-signed tokens via `POST /api/v1/auth/token`. Production requires `QUORUM_OIDC_MODE=oidc` and `QUORUM_OIDC_JWKS_URL`.
- **Correlation**: `X-Correlation-ID` and `X-Request-ID` echoed on all responses, logs, Celery tasks, Langfuse traces, and external connector requests.
- **Error Envelope**: `{"error": {"code", "message", "details", "request_id", "correlation_id"}}`.
- **Backpressure**: Requests exceeding `QUORUM_MAX_CONCURRENT_REQUESTS` receive `503 Service Unavailable` with `Retry-After: 2`.

---

## 2. Core `/api/v1` Endpoints

### Infrastructure, Health & Observability
| Method | Path | Permission / Access | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/health/live`, `/health/ready`, `/health` | Public | Liveness & dependency-verified readiness (`DB`, `Redis`, `S3`, `Celery`) |
| `GET` | `/metrics` | Scrape / Internal | Prometheus metrics (`quorum_*`, strictly low-cardinality labels, zero PII) |
| `GET` | `/api/v1/system/info`, `/api/v1/system/dependencies`, `/api/v1/system/policies` | Public / Read | Runtime metadata, health breakdown, policy pack metadata |
| `POST/GET` | `/api/v1/system/worker-jobs` | `ticketing:write` / `ticketing:read` | Enqueue and inspect correlated Celery background jobs |
| `GET` | `/api/v1/observability/summary`, `/api/v1/observability/traces` | `audit:read` or `ops:read` | DB-derived telemetry summary & PII-scrubbed Langfuse trace previews |
| `GET/PUT` | `/api/v1/observability/budgets/current` | `ops:read` / `tenants:manage` | Read or update per-tenant daily token & USD budgets |
| `POST` | `/api/v1/observability/retention/purge` | `tenants:manage` | Enforce telemetry retention cutoff without touching `audit_chain` |

### Auth, Customer Portal & Omnichannel Intake
| Method | Path | Permission / Access | Purpose |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/auth/token`, `/api/v1/auth/logout`, `GET /api/v1/auth/me` | Public / Auth | Local OIDC token issuance, session revocation, caller principal |
| `POST` | `/api/v1/auth/otp/challenge`, `/api/v1/auth/otp/verify` | Customer / Staff | Expiring CRM-bound OTP challenge (hashed, rate-limited, max 3 attempts) |
| `GET` | `/api/v1/portal/account`, `/api/v1/portal/orders`, `/api/v1/portal/cases` | `customer` | Authenticated customer account, orders & tenant-owned case list |
| `POST` | `/api/v1/portal/cases`, `/{case_id}/clarify`, `/{case_id}/attachments`, `/{case_id}/feedback`, `/{case_id}/reopen` | `customer` | Create cases, resume clarification/OTP interrupts, upload quarantine-scanned attachments, reopen cases |
| `WS` | `/api/v1/portal/ws?token=...` | Customer | Authenticated real-time customer case update stream |
| `POST` | `/api/v1/intake/ingest`, `POST /api/v1/intake/tickets/{ticket_id}/reply` | `ticketing:write` | Multi-channel ingestion (`web_form`, `chat`, `email`, `ticket_api`), duplicate linking & SLA lifecycle |

### Knowledge, Policy, Approvals, MCP, Orchestrator, Proofs & Operations
| Method | Path | Permission / Access | Purpose |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/knowledge/documents`, `/api/v1/knowledge/search`, `/api/v1/knowledge/retrieve` | `kb:write` / `kb:read` | Tenant-isolated hybrid `pgvector` + BM25 ingestion & retrieval |
| `POST` | `/api/v1/policy/evaluate`, `/api/v1/approvals`, `/{id}/approve`, `/{id}/reject`, `/{id}/request-info` | `policy:evaluate` / `approvals:decide` | Deterministic YAML evaluation & single-use/dual T2 cryptographic approvals |
| `GET/POST` | `/api/v1/mcp/tools`, `/api/v1/mcp/tools/invoke`, `/api/v1/mcp/operations` | `mcp:read` / `mcp:invoke` | Allow-listed Pydantic-validated enterprise tool gateway |
| `POST/GET` | `/api/v1/workflows/cases`, `/{id}`, `/{id}/resume`, `/{id}/cancel` | Staff / Customer | Durable LangGraph 7-agent workflow orchestration |
| `GET` | `/api/v1/proofs/receipts/{receipt_id}`, `/api/v1/proofs/audit/verify`, `/api/v1/proofs/audit/export` | `audit:read` / `customer` | `ResolutionProofReceipt` inspection & SHA-256 ledger integrity verification |
| `GET/POST` | `/api/v1/ops/*`, `WS /api/v1/ops/ws?token=...` | Staff / Auditor | Operations overview, inbox, approvals, escalations, agent graph & live WS stream |
| `GET/PUT/POST` | `/api/v1/integrations/*` | `tenants:manage` / `ops:read` | Enterprise connector config vault, connection tests, signed webhook ingress, sync & reconcile |
| `GET/POST/PUT` | `/api/v1/release/version`, `/tenants/onboard`, `/tenants/deployment-mode`, `/retention/delete-customer-data` | Public / `tenants:manage` | Release metadata, guided `shadow`-mode onboarding, mode gating & right-to-deletion |
| `GET/POST` | `/api/v1/resilience/*`, `/api/v1/chaos/*` *(non-prod only)* | `tenants:manage` / `ops:read` | Circuit breakers, recovery DLQ, incidents & isolated staging Chaos Switchboard |
