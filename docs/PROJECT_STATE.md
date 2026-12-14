# Project State — Quorum

**Last Updated:** 2026-12-14  
**Current Branch:** `vs`  
**Phase Status:** **Phase 10 (Independent Outcome Verification and Resolution Proof Ledger) Implemented — Pre-Production (NOT Production-Ready)**

---

## 1. Phase 01–10 Implementation Status

| Component | Location | Status | Notes |
| :--- | :--- | :--- | :--- |
| **Shared Contracts** | `packages/contracts/` | **Implemented** | Phase 01–09 contracts + Phase 10 `VerificationOutcomeStatus`, `CompensationStatus`, `ResolutionProofReceiptOut`, `CustomerProofReceiptOut`, `AuditChainEntryOut`, `AuditCheckpointOut`, `LedgerIntegrityReport`, `AuditLedgerExportOut` (`proof.py`, `proof.ts`) |
| **API Foundation** | `apps/api/quorum_api/` | **Implemented** | Typed `ApiSettings` + `validate_production_posture()` (enforcing non-default `quorum_audit_anchor_hmac_secret` in production), SQLAlchemy 2.0, Presidio-scrubbed JSON logs, unified `ErrorResponse`, `/health/*`, `/api/v1/*` |
| **Alembic Migrations** | `apps/api/alembic/` | **Implemented** | `0001`–`0009` plus `0010_phase10_verification_proof_ledger` (`audit_chain_entries`, `audit_chain_checkpoints`, `resolution_proof_receipts`) |
| **Phase 10 Independent Verification & Proof Ledger** | `apps/api/quorum_api/verification/`, `ledger_db.py`, `routes_proofs.py` | **Implemented** | Pre-write minimal snapshot + explicit expected postconditions; bounded eventual-consistency polling (`quorum_verification_poll_max_attempts=3`); zero write retries on timeout (`VERIFICATION_PENDING`) or uncertain external outcome (`UNKNOWN_EXTERNAL_OUTCOME`); safe compensation (`oms_cancel_replacement_request`) where supported; structured `ResolutionProofReceiptRecord` + customer-safe `CustomerProofReceiptOut`; canonically serialized SHA-256 hash-chained `audit_chain_entries` + separate-HMAC signed/anchored `audit_chain_checkpoints`; integrity verification & export ([PROOF_LEDGER.md](./PROOF_LEDGER.md)) |
| **Phase 09 End-to-End Workflows (A–E)** | `apps/api/quorum_api/orchestrator/`, `routes_workflows.py` | **Implemented** | Workflows A–E (`Damaged Product`, `Order Tracking`, `Refund Request`, `Account Access`, `Troubleshooting`), explicit outcome taxonomy, multi-intent `sub_issues`, and `POST /{workflow_id}/followup` ([END_TO_END_WORKFLOWS.md](./END_TO_END_WORKFLOWS.md)) |
| **Phase 08 Multi-Agent Workforce** | `apps/api/quorum_api/orchestrator/`, `routes_workflows.py` | **Implemented** | Explicit 7-agent LangGraph `StateGraph` (`PostgresSaver`/`SqliteSaver`), configurable LiteLLM Gemini Pro/Flash gateway, strict plan validation, `interrupt()`/`Command(resume=...)`, bounded `max_replans = 2`, budgets/deadlines/cancel ([AGENT_CONTRACTS.md](./AGENT_CONTRACTS.md)) |
| **Phase 07 Secure MCP Tool Gateway** | `apps/api/quorum_api/mcp/`, `routes_mcp.py` | **Implemented** | Official `mcp` SDK `2.3.0` catalog (`14` typed tools; zero SQL/shell/unrestricted-HTTP/payout tools); 7-step gateway authorization & direct agent write guard ([MCP_GATEWAY.md](./MCP_GATEWAY.md)) |
| **Phase 06 Policy & Approval Engine** | `policies/loader.py`, `apps/api/quorum_api/policy/`, `routes_policy.py` | **Implemented** | AST-whitelisted YAML evaluator with pack-level `expires_at` fail-closed check, reversibility safeguard, forbidden payout deny, persistent dual/single-use HMAC credentials, live pre-execution re-evaluation |
| **Phase 05 Knowledge & Retrieval Engine** | `apps/api/quorum_api/knowledge/`, `retrieval/`, `routes_knowledge.py` | **Implemented** | PDF/MD/TXT/HTML upload + malware scan, hashing, versioning, effective/expiry pre-filtering, pgvector + BM25 + reranking, synthetic pack (`§4.2`, `§PM-101`), scoped 6-system Retrieval Agent |
| **Phase 04 Omnichannel Intake & Intelligence** | `apps/api/quorum_api/intake/`, `routes_intake.py` | **Implemented** | Canonical ingestion (`web_form`, `chat`, `email`, `ticket_api`), Intake & Classifier agents, 48h duplicate detector, 10-state lifecycle & SLA deadlines |
| **Phase 03 Auth, RBAC & Privacy** | `apps/api/quorum_api/security/`, `routes_security.py` | **Implemented** | OIDC auth, 6 backend roles, `MinimalCustomerView`, tenant/ownership isolation, CSRF protection, CRM-verified OTP, Presidio PII redaction, malware quarantine, and audit trail |
| **Adapters & Sandbox Systems** | `integrations/`, `apps/api/quorum_api/sandbox/` | **Implemented** | Channel adapters, `EmbeddingProvider`, `OTPDeliveryAdapter`, `MalwareScannerAdapter`, `S3StorageClient`, and 6 enterprise sandbox modules guarded against direct agent write bypass |
| **Test Suites** | `tests/` | **Implemented** | Unit (`15` incl. Phase 10 checkpoint tamper detection & safe compensation), Integration (`40` incl. HTTP 200 missing record, bounded eventual consistency, uncertain outcome, customer-safe proof views & audit export), Labeled Evaluation (`3`), E2E (`1`) |
| **Legacy Prototype Reference** | `backend/`, `frontend/` | **Preserved** | Intact baseline PS04 implementation pending `apps/web` Operations Console & Observability migration |

---

## 2. Verified Commands & Results (Observed 2026-12-14)

| Check | Command | Observed Result |
| :--- | :--- | :--- |
| **Python Formatting** | `.\.venv\Scripts\python.exe -m ruff format packages integrations policies apps/api apps/worker tests` | **Passed** (`5 files reformatted, 124 files left unchanged`) |
| **Python Lint** | `.\.venv\Scripts\python.exe -m ruff check packages integrations policies apps/api apps/worker tests` | **Passed** (`All checks passed!`) |
| **Python Type Check** | `.\.venv\Scripts\python.exe -m mypy` | **Passed** (`Success: no issues found in 95 source files`) |
| **Phase 01–10 Pytest Suite** | `.\.venv\Scripts\python.exe -m pytest -v tests` | **Passed** (`59 passed` in `149.40s` — covers HTTP 200 missing-record closure block, bounded eventual-consistency polling, zero write retries on timeout/uncertain outcome, safe compensating cancellation, linked proof receipts from live operation/approval records, customer-safe receipt isolation, signed checkpoint verification, tamper detection even under downstream hash recomputation, and ledger export) |
| **Frontend Checks (`apps/web`)** | `Set-Location apps\web; npm run lint; npm run typecheck; npm test; npm run build` | **Passed** (`eslint`, `tsc --noEmit`, `1` Vitest test `passed`, `vite build` `built in 11.73s`) |

---

## 3. Known Blockers & Remaining Scope

1. **Docker Engine Unavailable on Local Host**: `docker`, `podman`, `psql`, `redis-server`, and `minio` are not installed on this Windows machine; live multi-container Postgres (`PostgresSaver` + `pgvector`), PostgreSQL RLS, and S3 Object Lock anchoring remain unverified locally.
2. **External Production Telemetry & `apps/web` Console Remaining**: Phase 10 completed independent outcome verification, Resolution Proof Receipts, and the tamper-evident hash-chained ledger; full Prometheus/Grafana/Langfuse observability wiring, Celery production deployment, and migrating the React console into `apps/web` remain for subsequent phases.
