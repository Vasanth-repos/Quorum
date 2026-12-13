# Test Strategy — Quorum

**Status:** Phase 00 Baseline Suite + Production Verification Roadmap

---

## 1. Current Automated Test Inventory (`backend/tests/`)

Running via `pytest -v` (20 tests currently passing in local `.venv`) and `ruff check app tests`:

| Test Suite | File | Scope & Guarantees Verified |
| :--- | :--- | :--- |
| **Audit Chain** | `test_audit_chain.py` | SHA-256 hash chain construction, `/api/audit/verify` integrity check, tamper detection on mutated payloads |
| **Auth & Connectors** | `test_auth_and_connectors.py` | JWT creation/expiry/tamper rejection, RBAC (`customer`/`supervisor`/`admin`) & `quorum_auth_required=True` 401 checks, `WebhookRESTConnector` HMAC signing + 503/timeout/fallback, dense vectors, root vs `backend/` KB/policy parity |
| **Duplicate Linking** | `test_duplicate_linking.py` | Cross-channel merge within time/similarity window; strict prevention of cross-customer merges |
| **Guardrails** | `test_guardrails.py` | Prompt-injection & legal/safety firewall detection; PII masking & LLM text redaction |
| **MCP Gateway** | `test_mcp_gateway.py` | Per-agent tool allow-list enforcement; `T2` single-use approval token enforcement & replay rejection |
| **Policy Engine** | `test_policy_engine.py` | `T1` auto-replacement (`<= ₹2,000`), `T2` escalation (`> ₹2,000` or degraded facts), out-of-window rejection, dual-approver refunds (`> ₹10,000`), pre- vs post-dispatch address rules, `safe_eval_expr` AST security |
| **End-to-End Workflows** | `test_workflows_e2e.py` | Flagship cracked laptop (`#8841`) with `OMS 503` + duplicate chat + T2 approval + proof receipt; routine T1 hub + address update; dual-approver refund + human release; OTP challenge, missing order ID `interrupt()`/`resume`, prompt-injection escalation |
| **200-Ticket `pass^3` Eval** | `test_eval_suite.py` | Evaluates 200 synthetic tickets × 3 trials + 25 red-team prompts against Plain RAG and Rule-Based baselines |

### Frontend Build Gate
- `npm run build` (`tsc && vite build`) validates TypeScript strict compilation and production bundling (`ci.yml`).

---

## 2. Current Testing Gaps (Required Before Production Release)

1. **Evaluation Runner Depth**: `app/eval/runner.py` currently evaluates `scan_untrusted_input` + `classify_ticket` + `policy_engine.evaluate` directly in-memory rather than executing full LangGraph + DB + MCP + Verifier round-trips. Phase 02/05 must add a full-graph integration evaluation profile.
2. **Real PostgreSQL, `pgvector`, Redis & Celery Integration Tests**: Current CI runs against SQLite + in-memory case locks (`conftest.py`). Phase 01/03 CI must add service containers (`postgres:16` with `pgvector` + `redis:7`) testing Alembic migrations, `PostgresSaver` crash/resume, and Celery retry tasks.
3. **Frontend Component & E2E Tests**: No Vitest unit tests or Playwright browser E2E tests exist yet (`Phase 04`).
4. **Concurrency, Load & Chaos Endurance Tests**: Need automated stress tests validating Redis `CaseLockManager` under concurrent multi-channel bursts for the same `order_id` and `PendingWriteJob` recovery under sustained outages (`Phase 05`).
5. **Security / Red-Team Regression Suite**: Expand red-team corpus beyond 25 regex prompts to include indirect KB/attachment injections, cross-tenant IDOR fuzzing, and Presidio PII leakage assertions (`Phase 02/05`).

---

## 3. Release Verification Gates

Every release candidate to staging/production must pass:
- Zero lint/type errors (`ruff`, `mypy`/`pyright` target, `tsc`).
- 100% pass across unit, PostgreSQL/Redis/Celery integration, RBAC/tenant isolation, and Playwright UI E2E suites.
- `unauthorised_consequential_actions == 0` across all `pass^3` and red-team runs.
- Multi-arch container build (`linux/amd64` and `linux/arm64`) + `docker compose config` validation.
