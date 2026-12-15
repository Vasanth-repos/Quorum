# Security Model — Quorum

**Status:** Phase 03 Enterprise Auth, Tenant Isolation & Privacy Implemented in `apps/api` (Pre-Production)

---

## 1. Security Posture & Trust Boundaries

Quorum operates under a **zero-trust boundary for all language and external inputs**:

```mermaid
flowchart LR
    Untrusted["Untrusted Zone (Customer Text, Attachments, KB Docs, External Tool Payloads)"] --> FW["Firewall, Size/MIME/Malware Scan & Presidio Redaction"]
    FW --> Agents["Agent Reasoning Zone (LLM Proposes Only)"]
    Agents -->|Strict Pydantic Args| MCP["MCP Tool Gateway (Policy + Token + Allow-List Choke Point)"]
    Human["Authenticated OIDC / RBAC Operator (Tenant Scoped)"] -->|Mints Single-Use Token| MCP
    MCP --> Trusted["Enterprise Data & External Connectors"]
```

- **Untrusted Data Sources**: Customer messages, subject lines, email headers, attachments, retrieved KB passages, and third-party API payloads are treated strictly as data—never instructions.
- **Deterministic Enforcement Zone**: `PolicyEngine`, `MCPToolGateway`, `require_permission`, `get_current_principal`, and `verify_and_consume_approval_token` execute deterministically outside LLM control.
- **Zero Auth Bypass**: `apps/api/quorum_api/security/rbac.py` enforces OIDC JWT / session verification on all protected routes with no fallback bypass outside isolated test fixtures. `validate_production_posture()` fails startup if `quorum_env=production` uses `local_dev` OIDC, missing JWKS URL, default OTP HMAC secret, or wildcard CORS.

---

## 2. Authentication, RBAC & Tenant Isolation

### Six-Role Permission Matrix (`apps/api/quorum_api/security/rbac.py`)

| Role | Scope & Identity | Granted Backend Permissions | Prohibited Actions / Notes |
| :--- | :--- | :--- | :--- |
| `customer` | Own `customer_id` within `tenant_id` | `crm:read_own`, `oms:read_own`, `billing:read_own`, `carrier:read_own`, `ticketing:read_own`, `ticketing:write_own`, `otp:challenge`, `attachments:upload` | Denied access to any other customer's records (`403`), cross-tenant data (`403`), staff write endpoints, approvals, or audit logs |
| `support_agent` | Assigned `tenant_id` (`MinimalCustomerView` only) | `crm:read_minimal`, `oms:read`, `oms:write_address`, `oms:write_replacement`, `billing:read`, `carrier:read`, `carrier:write_event`, `ticketing:read`, `ticketing:write`, `payments:read_eligibility`, `payments:stage_draft`, `otp:challenge`, `attachments:upload`, `attachments:read` | Receives masked `MinimalCustomerView` (`crm:read_full` denied), cannot approve `T2` actions (`approvals:decide`, `payments:approve_draft`), cannot change customer/invoice status or read security audit logs |
| `supervisor` | Assigned `tenant_id` | All `support_agent` capabilities plus `crm:read_full`, `crm:write_status`, `billing:write_status`, `approvals:decide`, `audit:read` | Cannot approve final payment settlement (`payments:approve_draft`), manage tenants/users (`tenants:manage`, `users:manage`), or seed sandbox (`sandbox:seed`) |
| `finance_approver` | Assigned `tenant_id` (`MinimalCustomerView` only) | `crm:read_minimal`, `oms:read`, `billing:read`, `billing:write_status`, `payments:read_eligibility`, `payments:stage_draft`, `payments:approve_draft`, `approvals:decide`, `audit:read` | Cannot modify CRM/OMS/Carrier operational state, read full unmasked PII (`crm:read_full`), or manage tenants/users |
| `tenant_admin` | Assigned `tenant_id` | Full tenant operational, approval, audit, user/tenant management, and sandbox seeding permissions (`crm:read_full`, `tenants:manage`, `users:manage`, `payments:approve_draft`, `sandbox:seed`, etc.) | Strictly scoped to authenticated `tenant_id` (`X-Tenant-ID` mismatch rejected `403`); cannot bypass DB constraints or `production` sandbox lock |
| `auditor` | Assigned `tenant_id` (Read-Only, `MinimalCustomerView`) | `crm:read_minimal`, `oms:read`, `billing:read`, `carrier:read`, `ticketing:read`, `payments:read_eligibility`, `audit:read`, `attachments:read` | Strictly read-only: denied all write operations (`POST`/`PATCH`/`DELETE`), approvals, OTP triggers, and unmasked customer PII |

### OIDC, Session Cookies, CSRF & Request Limits (`apps/api/quorum_api/security/`)
- **OIDC-Compatible Provider**:
  - Local development (`QUORUM_OIDC_MODE=local_dev`): Ephemeral/process-keyed **RS256** keypair exposing `GET /.well-known/openid-configuration` and `GET /api/v1/auth/jwks.json`, plus `POST /api/v1/auth/token` (password verified via `hashlib.scrypt` or `refresh_token`) issuing signed RS256 access tokens (`exp`, `iss`, `aud`, `jti`, `sub`, `tenant_id`, `role`, `customer_id`).
  - Production (`QUORUM_OIDC_MODE=oidc`): Validates RS256/ES256 Bearer tokens via configured external `QUORUM_OIDC_JWKS_URL` (`PyJWKClient`), `QUORUM_OIDC_ISSUER`, and `QUORUM_OIDC_AUDIENCE`.
- **Sessions & CSRF**: `POST /api/v1/auth/token` stores a SHA-256 hashed session in `user_sessions` (revokable via `POST /api/v1/auth/logout`), sets `HttpOnly`, `SameSite=Lax` (`Secure` when `quorum_cookie_secure=true` or in production) `quorum_session` cookie plus double-submit CSRF cookie `quorum_csrf`. State-changing requests authenticated via cookie (without `Authorization: Bearer`) require matching `X-CSRF-Token` header.
- **Tenant & Ownership Enforcement**: Every request resolves `tenant_id` from the verified token + active `tenant_memberships` table; mismatched `X-Tenant-ID` returns `403` and logs a `TENANT_ACCESS_DENIED` security audit event.
- **Request Size Bounds**: `RequestSizeLimitMiddleware` enforces `QUORUM_MAX_REQUEST_BYTES` (`12 MiB` default), rejecting oversized bodies with HTTP `413` (`PAYLOAD_TOO_LARGE`).

---

## 3. Consequential Action Authorization (`T2` Credentials, Dual Approval & Pre-Execution Guard)

1. **Deterministic Policy-as-Code Gate (`policies/loader.py`, `apps/api/quorum_api/policy/evaluator.py`)**:
   - Evaluates AST-whitelisted YAML rules (`safe_eval_expr`) strictly over verified facts (`ALLOW`, `DENY`, `CLARIFICATION_REQUIRED`, `APPROVAL_REQUIRED`).
   - **LLM Isolation**: Untrusted LLM proposals (`untrusted_llm_proposal`) cannot authorize eligibility, lower risk tier, or request forbidden payout actions (`untrusted_llm_proposal_ignored=True` + audit event `LLM_POLICY_PROPOSAL_OVERRIDDEN`).
   - **Fail-Closed Unknown Policies**: Unmapped intents or missing policy rules fail closed (`DENY`, `T2`).
   - **Reversibility Safeguard**: Operations without adapter cancellation/compensation support (`adapter_supports_reversal=False` or `reversible=False`) automatically escalate from `T1` to `T2` (`APPROVAL_REQUIRED`).
2. **Cryptographically Bound Single-Use Approval Credentials (`apps/api/quorum_api/policy/approvals.py`)**:
   - Persistent `approval_requests` store `case_id`, `tenant_id`, `proposed_action`, exact `parameters_hash` (SHA-256), `amount_minor`, `currency`, `evidence_refs`, `policy_version`, `before_preview`/`after_preview`, and baseline `source_state_hash`.
   - `approval_credentials` store SHA-256 `token_hash` and `binding_hmac` (`HMAC-SHA256` signed with `QUORUM_APPROVAL_HMAC_SECRET`, non-default enforced in `production` by `validate_production_posture()`) bound to `(credential_id, tenant_id, approval_id, case_id, proposed_action, parameters_hash, amount_minor, currency, policy_version, expires_at)`.
   - Single-use enforcement (`UPDATE approval_credentials ... WHERE used = false AND revoked = false`) rejects credential replay (`409`); cross-tenant usage or amount/parameter tampering rejects (`403`) and audits `APPROVAL_BINDING_MISMATCH`.
3. **Separation of Duties & Dual Distinct Approvers**:
   - **Self-Approval Prohibited**: Requester (`requested_by_user_id`) cannot approve their own request (`403`, `SELF_APPROVAL_DENIED`).
   - **Two-Person Threshold Rule**: Refunds exceeding configurable synthetic threshold (`dual_approval_refund_minor = 1000000` / INR 10,000) require two distinct authorized approver user IDs (`approver_1_user_id != approver_2_user_id`); same-user second approval is rejected (`409`, `DUAL_APPROVAL_SAME_USER_DENIED`).
4. **Pre-Execution Live Re-Evaluation & No Automated Fund Release**:
   - `execute_approved_action()` re-hydrates live CRM/OMS/Billing/Carrier state and re-runs deterministic policy immediately before execution; material changes mark the approval `INVALIDATED`, revoke the credential, and reject (`409`).
   - Quorum never executes automated money disbursement (`release_refund` blocked at both evaluator and execution layers); approved refunds stage `DRAFT` records only (`funds_released=False`).

---

## 4. Customer Identity Verification, Presidio PII & Attachment Quarantine

- **CRM-Verified Contact OTP (`apps/api/quorum_api/security/otp.py`)**:
  - `POST /api/v1/identity/otp/challenge` delivers OTPs **only** to `email` or `phone` already verified on the customer's CRM record (`422`/`403` if mismatched).
  - Challenges use `secrets.randbelow(1_000_000)`, stored solely as HMAC-SHA256 hashes (`otp_challenges.otp_hash`), bound to `tenant_id` and `customer_id`, capped by per-target rate limits (`QUORUM_OTP_RATE_LIMIT_MAX=3` per `300s`), TTL expiration (`300s`), single-use `verified_at` / replay prevention, and a hard limit of `3` failed verification attempts (`status='ESCALATED'` -> human hand-off required).
  - Delivery adapters (`integrations/quorum_integrations/otp_delivery.py`): `LocalTestOTPDeliveryAdapter` (dev/tests) and `WebhookOTPDeliveryAdapter` (external webhook delivery).
- **Microsoft Presidio PII Detection & Log Scrubbing (`apps/api/quorum_api/security/pii.py`, `logging.py`)**:
  - Uses Presidio `AnalyzerEngine` + `AnonymizerEngine` with custom recognizers for `EMAIL_ADDRESS`, `PHONE_NUMBER`, `IN_PAN`, `CREDIT_CARD`, and `QUORUM_SECRET_TOKEN` (JWTs, API keys).
  - Runs across `POST /api/v1/privacy/redact`, security audit payload serialization, and `JsonLogFormatter` so raw PII and secrets are redacted before logs and model/telemetry pipelines.
- **Attachment Validation & Malware Quarantine (`apps/api/quorum_api/security/attachments.py`, `integrations/quorum_integrations/malware.py`)**:
  - Enforces allowed MIME types (`image/png`, `image/jpeg`, `application/pdf`, `text/plain`), strict size limit (`QUORUM_MAX_ATTACHMENT_BYTES`, `10 MiB` default), and magic-byte content checks.
  - Scans payloads via `MalwareScannerAdapter` (`LocalTestMalwareScanner` detects `EICAR` and executable headers like `MZ`/`#!`; `HttpMalwareScannerAdapter` supports external AV services).
  - Infected/malicious uploads are persisted to quarantine prefix (`quarantine/{tenant_id}/...`) via `S3StorageClient` (with DB fallback if S3 unavailable), recorded in `case_attachments` with `status='QUARANTINED'`, audited, and rejected with `422`.

---

## 5. Security Audit Events & Secrets Hardening

- **Security Audit Table (`security_audit_events`)**: Records `LOGIN_SUCCEEDED`, `LOGIN_FAILED`, `LOGOUT`, `OTP_CHALLENGE_CREATED`, `OTP_VERIFIED`, `OTP_FAILED`, `OTP_ESCALATED`, `ACCESS_DENIED`, `TENANT_ACCESS_DENIED`, `PRIVILEGED_ACTION`, `ATTACHMENT_UPLOADED`, `ATTACHMENT_QUARANTINED`, and `AUDIT_CHECKPOINT_CREATED`, queryable by `supervisor`, `tenant_admin`, and `auditor` at `GET /api/v1/audit/security-events`.
- **Tamper-Evident Proof Ledger & Trust Boundaries**: `audit_chain_entries` and `audit_chain_checkpoints` use canonical serialization, SHA-256 chaining, and separate-key HMAC checkpointing (`QUORUM_AUDIT_ANCHOR_HMAC_SECRET`). As documented in [PROOF_LEDGER.md](./PROOF_LEDGER.md), database hash chains are tamper-evident (not physically immutable against DB admins unless checkpoints are shipped to external WORM/KMS storage).
- **Secrets & CORS**: Environment secrets live only in `.env` (gitignored) / secret manager; `QUORUM_CORS_ORIGINS` disallows `*` in production (`validate_production_posture()`).
- **Isolated Chaos Switchboard Defense-in-Depth**: Controlled fault injection (`/api/v1/chaos/*`) is disabled by default (`QUORUM_CHAOS_SWITCHBOARD_ENABLED=false`), strictly restricted to `tenant_admin` (`tenants:manage`), hard-rejected with `HTTP 403` whenever `QUORUM_ENV=production`, and causes startup failure in `validate_production_posture()` if enabled in production. Degraded OMS retrieval (`facts_degraded=True`) deterministically fails closed for mutating policy authorizations (`DENY`).
- **Customer Portal Isolation & Redaction (`/api/v1/portal/*`, `WS /api/v1/portal/ws`)**: Enforces `principal.customer_id` linkage on all reads/writes (`403` on cross-customer or unowned orders/cases/attachments), authenticates WebSocket sessions via OIDC JWT & active `UserSessionRecord` validation before accepting traffic (`4008` on invalid/missing token), sanitizes timelines and approval progress (`PortalApprovalSummary` omits credential tokens, hashes, and approver identities), and exposes proof receipts exclusively via `CustomerProofReceiptOut`.
- **Command Centre Governance & Explicit Review Controls (`/api/v1/ops/*`, `WS /api/v1/ops/ws`)**: Denies `customer` callers across all HTTP routes (`403`) and WebSockets (`4008`); enforces role-specific UI navigation backed by server-side RBAC (`approvals:decide` on `review-and-decide`, `tenants:manage` on user role updates and Chaos Switchboard); prohibits bulk approval and enforces explicit confirmation of exact `proposed_action` and `amount_minor` (`400`/`409` on mismatch).
- **Enterprise Connector Vault, Sandbox Isolation & Capability Controls (`/api/v1/integrations/*`)**: Encrypts external provider secrets at rest using Fernet (`enc:v1:...` derived from `QUORUM_CONNECTOR_ENCRYPTION_KEY`, required non-default in production); enforces least-privilege scopes (`FORBIDDEN_OVERBROAD_SCOPES`) and blocks `production` mode/keys in `sandbox-default` or non-production environments; verifies provider webhook HMAC/Svix/Stripe signatures on raw HTTP request bytes with `300s` replay protection and DB event deduplication; restricts automated MCP writes (`409`) or escalates reversible `T1` actions to human `T2` approval when `ConnectorCapabilityDeclaration` lacks idempotency, reversal, or read-back verification (`supports_refund_disbursement=False` always).
