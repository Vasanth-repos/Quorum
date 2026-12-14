# API & Integration Contracts — Quorum

**Status:** Phase 00 Baseline Inventory + Target Enterprise Contracts  
**Base Protocol:** HTTP/1.1+ JSON (FastAPI) + WebSocket (`/ws/events`)

---

## 1. Authentication & Authorization Headers

- **Scheme**: `Authorization: Bearer <jwt_token>`
- **Current Auth Mode**: `POST /api/auth/login` issues HS256 JWTs for demo accounts. When `QUORUM_AUTH_REQUIRED=false` (local dev default), unauthenticated calls run in demo admin context; when `true` or when a Bearer token is supplied, strict RBAC (`customer` < `supervisor` < `admin`) is enforced.
- **Target Production Mode (Phase 01)**: `QUORUM_AUTH_REQUIRED=true` unconditional; `tenant_id` claim extracted from JWT and enforced on every query and WebSocket channel.

---

## 2. Current REST Endpoints

### Health, Metrics & Auth
| Method | Path | Min Role | Request / Response Summary |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public | `{"status": "ok", "service": "quorum-backend"}` |
| `GET` | `/metrics` | Public *(restrict in prod)* | Prometheus text exposition (`CONTENT_TYPE_LATEST`) |
| `POST` | `/api/auth/login` | Public | `{username, passcode}` -> `{access_token, token_type, user}` |
| `GET` | `/api/auth/me` | Authenticated / Demo | Active user identity, role, `auth_required` flag |
| `GET` | `/api/auth/accounts` | Public *(dev only; disable in prod)* | Lists demo account metadata |

### Cases (`backend/app/api/routes_cases.py`)
| Method | Path | Min Role | Contract & Behavior |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/cases` | `customer` | Body: `InboundMessageRequest` (`channel`, `sender_email`, `sender_phone`, `customer_name`, `subject`, `message`, `order_id`, `attachments`, `new_shipping_address`). Returns full `CaseDetail` (or merged master ticket summary). |
| `GET` | `/api/cases` | `customer` | Lists master tickets (`master_ticket_id IS NULL`). Scoped to `user.email` when authenticated as `customer`. |
| `GET` | `/api/cases/{case_id}` | `customer` | Returns full `CaseDetail` (`status`, `active_node`, `plan`, `verified_facts`, `policy_decision`, `state_diff`, `receipt_id`, `tool_calls`, `messages`). Enforces ownership for `customer`. |
| `POST` | `/api/cases/{case_id}/reply` | `customer` | Body: `CustomerFollowUpRequest`. Resumes `AWAITING_CUSTOMER` checkpoint (`order_id` / follow-up). |
| `POST` | `/api/cases/{case_id}/verify-otp` | `customer` | Body: `OTPVerifyRequest` (`otp_code`). Verifies OTP (`max 3` attempts) and resumes `otp_challenge`. |
| `POST` | `/api/cases/{case_id}/recover` | `supervisor` | Replays `PendingWriteJob` entries using stored `idempotency_key`. |
| `GET` | `/api/cases/events/recent` | `customer` | Returns up to 80 recent telemetry events. *(Phase 01: restrict/filter by tenant & role.)* |

### Approvals, Refunds & Hand-offs (`backend/app/api/routes_approvals.py`)
| Method | Path | Min Role | Contract & Behavior |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/approvals` | `supervisor` | Lists `ApprovalRequest` items with `before_state`, `expected_after_state`, `clause_id`, `risk_flags`. |
| `POST` | `/api/approvals/{approval_id}/decide` | `supervisor` | Body: `ApprovalDecisionRequest` (`approver_id`, `decision`: `approve\|reject\|edit`, `note`, `edited_payload`). Handles single/dual approval (`> ₹10,000`), mints single-use `ApprovalToken`, and resumes orchestrator. |
| `GET` | `/api/handoffs` | `supervisor` | Lists `DepartmentHandoff` sub-tickets with SLA & evidence packs. |
| `GET` | `/api/refunds` | `supervisor` | Lists `RefundDraft` items (`DRAFT` / `RELEASED`). |
| `POST` | `/api/refunds/{refund_id}/release` | `supervisor` | Body: `{approver_id, second_approver_id?}`. Human-only release gate; enforces distinct dual approvers `> ₹10,000`. |
| `GET` | `/api/fraud-queue` | `supervisor` | Lists `fraud_flagged` or `ESCALATED` cases. |

### Audit, Chaos & Evaluation
| Method | Path | Min Role | Contract & Behavior |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/audit/receipts` | `supervisor` | Lists `ResolutionProofReceipt` records. |
| `GET` | `/api/audit/receipts/{case_id}` | `supervisor` | Fetches single proof receipt by `case_id`. |
| `GET` | `/api/audit/chain` | `supervisor` | Returns `{integrity, entries}` for `audit_chain`. |
| `GET` | `/api/audit/verify` | `supervisor` | Recomputes SHA-256 chain from `GENESIS_HASH` and reports tampering if any. |
| `GET` | `/api/chaos` | `admin` | Current Chaos Switchboard flags & circuit breaker state. *(Disable/gate to non-prod in Phase 01.)* |
| `POST` | `/api/chaos` | `admin` | Body: `ChaosSwitchUpdate`. Updates fault flags. |
| `POST` | `/api/chaos/reset` | `admin` | Resets all chaos flags and circuit breaker. |
| `GET` | `/api/chaos/enterprise-snapshot` | `admin` | Inspects simulated CRM/OMS/Billing/Carrier/Replacement counts & rows. |
| `GET` / `POST` | `/api/eval` / `/api/eval/run` | `admin` | Returns/runs 200-ticket `pass^3` + 25 red-team evaluation report. |

---

## 3. WebSocket Contract (`/ws/events`)

- **Current**: Unauthenticated broadcast channel emitting `agent_node`, `case_updated`, `duplicate_merged`, `approval_updated`, `chaos_updated`. Skipped on Vercel serverless; UI falls back to 4s polling.
- **Target (Phase 01)**: Require JWT during WebSocket upgrade, scope broadcasts by `tenant_id` and role, and implement Redis Pub/Sub fan-out across multi-worker API pods.

---

## 4. Enterprise Connector Contract (`EnterpriseConnector`)

Implemented in `backend/app/services/connectors.py` (`WebhookRESTConnector` + `SimulatedEnterpriseServices`):
- **Outbound Signing**: `POST <base_url>/<operation>` with `Authorization: Bearer <api_key>`, `X-Quorum-Signature: sha256=<hmac_sha256(body)>`, canonical JSON body, configurable timeout.
- **Operations**: `crm/customer`, `oms/order`, `oms/order/address`, `oms/replacements`, `oms/replacements/by-ticket`, `billing/invoice`, `carrier/tracking`, `payments/refund-drafts`, `payments/refund-drafts/by-ticket`, `ticketing/history`, `ticketing/update`, `ticketing/handoffs`, `ticketing/handoffs/by-ticket`.
- **Error Semantics**: HTTP `503` / transport error -> `ServiceUnavailableError` (trips circuit breaker); HTTP `504` / timeout -> `ServiceTimeoutError` (bounded retry with idempotency key); HTTP `404` -> `None`.

---

## 5. Planned Enterprise APIs (Phase 02–03)

- `POST /api/attachments/presign` & `POST /api/attachments/complete` (S3-compatible upload + malware scan status)
- `POST /api/webhooks/payments/refund-settled` (Signed webhook from external payment processor updating `RefundDraft` + `ResolutionProofReceipt`)
- `GET /api/jobs/{job_id}` (Celery async workflow / evaluation job status polling)
- Standard pagination (`limit`, `cursor`) and rate limiting (`429 Retry-After`) across all list/submit routes.

---

## 6. Phase 02–07 Monorepo APIs (`/api/v1/*`, `apps/api`)

All protected `/api/v1/*` routes enforce OIDC Bearer JWT or revocable session cookie (`quorum_session` + `X-CSRF-Token` for cookie mutations), DB `tenant_memberships`, 6-role backend RBAC (`customer`, `support_agent`, `supervisor`, `finance_approver`, `tenant_admin`, `auditor`), customer ownership checks, and `QUORUM_MAX_REQUEST_BYTES` (`413`).

### Phase 07 Secure MCP Tool Gateway Endpoints

| Method & Path | Permission / Auth | Purpose |
| :--- | :--- | :--- |
| `GET /api/v1/mcp/tools` | `mcp:read` | List registered typed MCP tool definitions (12 allow-listed tools; zero SQL/shell/http/payout tools) |
| `POST /api/v1/mcp/tools/invoke` | `mcp:invoke` or `mcp:invoke_own` | Run 7-step MCP authorization, schema (`extra='forbid'`), scope, policy, T2 credential, and idempotency pipeline |
| `GET /api/v1/mcp/operations` | `mcp:read` | List tenant-scoped `MCPOperationRecordOut` logs correlated by `case_id` and `workflow_id` (redacted I/O) |

### Phase 06 Deterministic Policy & Approval Workflows

| Method & Path | Permission / Auth | Purpose |
| :--- | :--- | :--- |
| `POST /api/v1/policy/evaluate` | `policy:evaluate` | Deterministically evaluate YAML policy (`ALLOW`, `DENY`, `CLARIFICATION_REQUIRED`, `APPROVAL_REQUIRED`), pin clauses/version/evidence/expiry, ignore untrusted LLM overrides |
| `POST /api/v1/approvals` | `approvals:create` | Persist `T2` approval request with exact `parameters_hash`, minor-unit amount, before/after preview, and baseline `source_state_hash` |
| `GET /api/v1/approvals` & `GET /api/v1/approvals/{approval_id}` | `approvals:read` | Tenant-scoped listing and inspection of approval requests (`PENDING`, `PARTIALLY_APPROVED`, `APPROVED`, `REJECTED`, `INFO_REQUESTED`, `EXPIRED`, `INVALIDATED`, `EXECUTED`) |
| `POST /api/v1/approvals/{approval_id}/approve` | `approvals:decide` | Authorized role approval with anti-self-approval (`403`) & two-person dual-approver check (`409`), minting single-use HMAC-bound credential |
| `POST /api/v1/approvals/{approval_id}/reject` | `approvals:decide` | Reject approval request and revoke unconsumed credentials |
| `POST /api/v1/approvals/{approval_id}/request-info` | `approvals:decide` | Transition approval to `INFO_REQUESTED` with clarification prompt |
| `POST /api/v1/approvals/expire-stale` | `approvals:decide` | Expire stale approval requests past `expires_at` and revoke credentials |
| `POST /api/v1/approvals/{approval_id}/execute` | `approvals:execute` | Verify cryptographic HMAC binding, single-use & expiry, re-evaluate live CRM/OMS/Billing/Carrier state pre-execution (`409` invalidation if changed), and execute non-disbursement action |

### Phase 05 Enterprise Knowledge & Retrieval Endpoints

| Method & Path | Permission / Auth | Purpose |
| :--- | :--- | :--- |
| `POST /api/v1/knowledge/documents` | `kb:write` | Upload/validate/parse (PDF, Markdown, Text, Approved HTML), SHA-256 hash, version, chunk, and embed KB document |
| `GET /api/v1/knowledge/documents` | `kb:read` or `kb:read_public` | List tenant KB documents filtered by caller's allowed access levels |
| `POST /api/v1/knowledge/documents/{document_id}/reindex` | `kb:write` | Re-chunk and re-embed active tenant KB document cleanly |
| `DELETE /api/v1/knowledge/documents/{document_id}` | `kb:admin` | Soft-delete KB document (`DELETED`) and purge its pgvector/active index entries |
| `POST /api/v1/knowledge/search` | `kb:read` or `kb:read_public` | Pre-filtered tenant + access-level + effective-date pgvector + BM25 + rerank search returning `KBChunkCitation`s |
| `POST /api/v1/knowledge/seed-synthetic-pack` | `kb:write` | Ingest synthetic tenant policy guide & product manual/FAQ pack (`2026.12-synthetic-v1`, incl. Clause `§4.2`) |
| `POST /api/v1/retrieval/gather` | `retrieval:run` | Run scoped Retrieval Agent across CRM, OMS, Billing, Carrier, Ticketing, and KB with conflict & incomplete-evidence detection |

### Phase 04 Omnichannel Intake, Classification & Duplicate Endpoints

| Method & Path | Permission / Auth | Purpose |
| :--- | :--- | :--- |
| `POST /api/v1/intake/messages` | `ticketing:write` or `ticketing:write_own` | Ingest `CanonicalInboundMessage`, run Intake & Classifier agents, evaluate 48h duplicate detector, persist ticket & SLA timestamps |
| `POST /api/v1/intake/web-form` | `ticketing:write` or `ticketing:write_own` | Web form channel adapter normalization (`WebFormChannelAdapter`) + omnichannel intake pipeline |
| `POST /api/v1/intake/chat` | `ticketing:write` or `ticketing:write_own` | Customer chat channel adapter normalization (`ChatChannelAdapter`) + omnichannel intake pipeline |
| `POST /api/v1/intake/email` | `ticketing:write` or `ticketing:write_own` | Email channel adapter normalization (`EmailChannelAdapter`) + omnichannel intake pipeline |
| `POST /api/v1/intake/ticket-api` | `ticketing:write` or `ticketing:write_own` | External Ticket API adapter normalization (`TicketAPIChannelAdapter`) + omnichannel intake pipeline |
| `GET /api/v1/intake/tickets` | `ticketing:read` or `ticketing:read_own` | List master omnichannel tickets (tenant-scoped + customer ownership enforced) |
| `GET /api/v1/intake/tickets/{ticket_id}` | `ticketing:read` or `ticketing:read_own` | Fetch ticket details with cross-channel message history, SLA timestamps, and lifecycle history |
| `POST /api/v1/intake/tickets/{ticket_id}/reply` | `ticketing:write` or `ticketing:write_own` | Customer follow-up reply (supplies missing `order_id` or reopens `RESOLVED` ticket cleanly) |
| `POST /api/v1/intake/tickets/{ticket_id}/transition` | `ticketing:write` | Server-validated 10-state lifecycle transition with `expected_version` optimistic concurrency |
| `GET /api/v1/intake/duplicate-candidates` | `ticketing:read` | List cross-channel duplicate review candidates (`PENDING_HUMAN_REVIEW`, `MERGED`, `REJECTED`) |
| `POST /api/v1/intake/duplicate-candidates/{candidate_id}/decide` | `ticketing:write` | Human reviewer decision (`CONFIRM_MERGE` or `REJECT_MERGE`) on uncertain duplicates |

### Phase 03 Authentication, Identity Verification, Privacy & Attachment Endpoints

| Method & Path | Permission / Auth | Purpose |
| :--- | :--- | :--- |
| `GET /.well-known/openid-configuration` | Public | OIDC discovery document advertising issuer and JWKS URI |
| `GET /api/v1/auth/jwks.json` | Public (local dev IdP) | RS256 public JWKS for token verification |
| `POST /api/v1/auth/token` | Public (`password` / `refresh_token`) | Issues RS256 `access_token` + `refresh_token`, creates `user_sessions` row, sets `quorum_session` + `quorum_csrf` cookies |
| `POST /api/v1/auth/logout` | Authenticated principal | Revokes active session in `user_sessions` and clears session/CSRF cookies |
| `GET /api/v1/auth/me` | Authenticated principal | Returns `SessionPrincipalOut` (`user_id`, `tenant_id`, `role`, `customer_id`, `permissions`) |
| `POST /api/v1/identity/otp/challenge` | `otp:challenge` + ownership | Verifies contact matches CRM record; issues HMAC-hashed 6-digit OTP via `OTPDeliveryAdapter` (`3`/`300s` rate limit) |
| `POST /api/v1/identity/otp/verify` | `otp:challenge` + ownership | Verifies OTP (`300s` TTL, replay-blocked, max `3` wrong attempts before `ESCALATED`) |
| `POST /api/v1/attachments` | `attachments:upload` + ownership | Validates MIME, magic bytes, size (`10 MiB`), scans via `MalwareScannerAdapter`, quarantines infected uploads (`422`) |
| `GET /api/v1/audit/security-events` | `audit:read` | Paginated tenant-scoped security audit trail (`SecurityAuditEventOut`) |
| `POST /api/v1/privacy/redact` | Authenticated principal | Redacts free-text PII/credentials via Microsoft Presidio |

### Phase 02 Stateful Enterprise Sandbox APIs (`/api/v1/sandbox/*`)

Strictly isolated from production (`quorum_env=production` or `quorum_sandbox_enabled=false` returns `403`). Every write endpoint requires `Idempotency-Key`, backend RBAC permission, and optimistic concurrency (`expected_version` -> `409` on stale version). Staff without `crm:read_full` (`support_agent`, `finance_approver`, `auditor`) receive masked `MinimalCustomerView` on CRM reads. Money uses integer minor units (`amount_minor`, `total_minor`) + ISO `currency`.

| Module | Base Prefix | Key Endpoints |
| :--- | :--- | :--- |
| **CRM** | `/api/v1/sandbox/crm` | `GET /customers` (`MinimalCustomerView` or full for `crm:read_full`), `GET /customers/{id}`, `PATCH /customers/{id}/status` |
| **OMS** | `/api/v1/sandbox/oms` | `GET /orders`, `GET /orders/{id}`, `GET /inventory`, `PATCH /orders/{id}/address`, `GET /replacements`, `POST /replacements` |
| **Billing** | `/api/v1/sandbox/billing` | `GET /invoices`, `GET /invoices/{id}`, `PATCH /invoices/{id}/status` |
| **Carrier** | `/api/v1/sandbox/carrier` | `GET /shipments`, `GET /shipments/{tracking_id}`, `POST /shipments/{tracking_id}/events` |
| **Ticketing** | `/api/v1/sandbox/ticketing` | `GET /tickets`, `GET /tickets/{id}`, `POST /tickets`, `POST /tickets/{id}/transition` |
| **Payments (Drafts Only)** | `/api/v1/sandbox/payments` | `GET /eligibility/{order_id}`, `GET /refund-drafts`, `POST /refund-drafts`, `PATCH /refund-drafts/{id}/status` (`payments:approve_draft`, *no auto fund release*) |
| **Sandbox Seeder** | `/api/v1/sandbox/admin` | `POST /seed` (`sandbox:seed`; also runnable via `python -m quorum_api.sandbox_seed`) |
| **Phase 08–09 Workflows** | `/api/v1/workflows` | `GET /models/status`, `POST /cases`, `POST /{workflow_id}/resume`, `POST /{workflow_id}/followup`, `POST /{workflow_id}/cancel`, `GET /{workflow_id}`, `GET /` (durable LangGraph checkpoints, explicit `outcome_type`, multi-intent `sub_issues`, and `OperationalEvent` telemetry) |
| **Phase 10 Proof Receipts & Ledger** | `/api/v1/proofs`, `/api/v1/audit-ledger` | `GET /proofs/receipts`, `GET /proofs/receipts/{id}` (customer-safe for `customer`), `GET /proofs/receipts/{id}/customer-view`, `POST /audit-ledger/checkpoints`, `GET /audit-ledger/verify`, `GET /audit-ledger/export` |
