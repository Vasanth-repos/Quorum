# Operational Runbooks — Quorum Reliability, Recovery & Fault Handling

**Phase 11 Runbook Index** for SRE, On-Call Support Supervisors, and Platform Administrators operating Quorum.

---

## 1. OMS Outage (`OMS HTTP 503` / `CircuitBreaker("oms") OPEN`)

### Detection
- Operational alerts with `component = oms_adapter` (`OMS_UNAVAILABLE_DEGRADED` / `OMS_CIRCUIT_OPEN_DEGRADED`) appear in `GET /api/v1/resilience/alerts`.
- `GET /api/v1/resilience/status` reports `circuit_breakers[service="oms"].state == "OPEN"`.
- Retrieval outputs set `evidence_status = "DEGRADED"`, `facts_degraded = True`, `degraded_sources = ["oms"]`, and list unavailable OMS fields (`order_status`, `sku`, `inventory_available`, `shipping_address`) in `unknown_fields`.

### Safety Guarantee (No Automatic Action on Incomplete Facts)
- Billing and Carrier records continue to supply customer/payment/tracking provenance (`reconstructed_from_billing_and_carrier_degraded`).
- `PolicyEngine` deterministically evaluates `rule_id = "degraded-missing-authoritative-eligibility"` (`decision = "DENY"`), blocking all mutating replacements/refunds/address writes until OMS recovers.
- Workflows escalate safely with `IncidentRecord` evidence packs (`GET /api/v1/resilience/incidents`).

### Remediation
1. Confirm upstream OMS health outside Quorum.
2. Allow the circuit breaker's `quorum_cb_recovery_timeout_seconds` window (`30s` default) to transition `OPEN -> HALF_OPEN`, or run `POST /api/v1/resilience/circuit-breakers/reset` (`tenant_admin` only) once OMS health is verified.
3. Re-process escalated cases listed under `GET /api/v1/resilience/incidents`.

---

## 2. Payment Refund Draft Timeout (`OUTCOME_UNCERTAIN`)

### Detection
- `MCPToolGateway` records `MCPOperationRecord(status = "OUTCOME_UNCERTAIN")` (`HTTP 504`), creates a persistent `RecoveryJobRecord(job_type = "RECONCILE_UNCERTAIN_OP")`, and emits `CRITICAL` alert `PAYMENT_OUTCOME_UNCERTAIN`.
- Independent Verifier emits `ResolutionProofReceipt(verification_outcome = "UNKNOWN_EXTERNAL_OUTCOME")` without opening or retrying a second payment draft write.

### Safety Rule
- **NEVER manually trigger a second `payments_stage_refund_draft` before reconciling the original `idempotency_key` against Payments.**

### Remediation
1. Run `POST /api/v1/resilience/recovery/run` (`policy:evaluate` permission) to perform read-back reconciliation against Payments for the order/draft.
2. If Payments actually persisted the draft, Quorum marks `MCPOperationRecord.status = "RECONCILED"` and `RecoveryJobRecord.status = "RECONCILED"`.
3. After `max_attempts = 3` failed reconciliation cycles, the job moves to `DeadLetterRecord` (`GET /api/v1/resilience/dead-letters`), raising `CRITICAL` alert `RECOVERY_DEAD_LETTERED` and `P1` incident `RECOVERY_EXHAUSTED_DLQ` for Finance Ops inspection.

---

## 3. Worker Crash / Process Restart During Active Workflow

### Detection
- `WorkflowRunRecord.status` stays `RUNNING` after a worker container restart while LangGraph checkpoints remain persisted in SQLite/PostgreSQL.

### Remediation
1. Call `POST /api/v1/resilience/recovery/workflows/{workflow_id}/recover`.
2. Quorum inspects the durable LangGraph checkpoint for `thread_id = "thr-{workflow_id}"` and reconciles `WorkflowRunRecord.status`, `active_agent`, `replan_count`, and pending interrupt flags (`AWAITING_CUSTOMER` / `AWAITING_APPROVAL`) without restarting from zero or duplicating prior writes.
3. Resume customer clarification or human approval via `POST /api/v1/workflows/{workflow_id}/resume`.

---

## 4. Model Provider Rate Limits (`MODEL_DEGRADED`) & Circuit Breaker

### Behavior
- `LLMGateway` wraps LiteLLM calls in bounded exponential backoff (`<= 3` retries) and `CircuitBreaker("llm_planner")`.
- On rate-limit exhaustion or `OPEN` circuit, workflows transition cleanly to `DEGRADED_MODEL_UNAVAILABLE` (`model_status = "MODEL_DEGRADED"`) rather than bypassing policy checks or fabricating replies.

### Remediation
- Monitor provider quota / switch `QUORUM_PLANNER_MODEL` or `QUORUM_WORKER_MODEL`, then allow `HALF_OPEN` recovery or `POST /api/v1/resilience/circuit-breakers/reset`.

---

## 5. Verification Mismatch & Bounded Re-planning (`max_replans = 2`)

- If post-write source read-back mismatches expected postconditions, Verifier triggers at most `2` replans before escalating (`ESCALATED`) with an `IncidentRecord` containing redacted evidence and proof receipt ID.
- Note: `VERIFICATION_PENDING` and `UNKNOWN_EXTERNAL_OUTCOME` never trigger blind write retries.

---

## 6. Isolated Chaos Switchboard Operations (Development / Staging Only)

- **Hard Security Lockout**: `/api/v1/chaos/*` returns `HTTP 403` in `QUORUM_ENV=production`, whenever `QUORUM_CHAOS_SWITCHBOARD_ENABLED=false`, and for all non-`tenant_admin` roles (`tenants:manage` required).
- `Settings.validate_production_posture()` fails fast on API boot if `QUORUM_ENV=production` and `QUORUM_CHAOS_SWITCHBOARD_ENABLED=true`.
- Supported fault keys: `oms_http_503`, `payment_draft_timeout`, `carrier_timeout`, `identity_mismatch`, `missing_order_id`, `conflicting_records`, `prompt_injection`, `model_rate_limit`, `worker_restart`, `duplicate_requests`, `verification_mismatch`.
- Always reset faults cleanly after drills with `POST /api/v1/chaos/reset`.

---

## 7. Database Backup, Restore Verification & Disaster Recovery (Phase 17)

1. **Automated Backup**:
   - SQLite (dev/single-node): `python scripts/backup_restore.py backup --source sqlite:///apps/api/quorum_phase01.db --out-dir ./backups`
   - PostgreSQL (`pg_dump --format=custom`): `python scripts/backup_restore.py backup --source postgresql+psycopg://... --out-dir ./backups`
   - Emits SHA-256 checksum manifest (`quorum_backup_*.manifest.json`).
2. **Restore Integrity Check**:
   - Run `python scripts/backup_restore.py restore-verify --backup-file <path> --target <restore_path> --expected-sha256 <hash>` before promoting backups or after any incident. Verifies `PRAGMA integrity_check == ok` and core tables (`tenants`, `intake_tickets`, `workflow_runs`, `audit_chain`, `alembic_version`).
3. **Disaster Recovery Procedure**:
   - Put API/Worker into graceful shutdown (`SIGTERM`), restore verified backup to managed PostgreSQL / SQLite target, run `alembic upgrade head`, verify `GET /health/ready`, reconcile incomplete `RUNNING` workflows via `POST /api/v1/resilience/recovery/workflows/{workflow_id}/recover`, and verify `GET /api/v1/proofs/audit/verify`.

---

## 8. Release Rollback & Incident Response Procedures

1. **Zero-Downtime / Controlled Rollback**:
   - Kubernetes: `kubectl -n quorum rollout undo deployment/quorum-api deployment/quorum-worker deployment/quorum-web`
   - Compose: re-pin previous immutable image digest/tag and restart services cleanly.
   - Schema changes follow expand/contract discipline; if emergency downgrade is required after DB backup, run `alembic downgrade <target_rev>`.
2. **Incident Response Triage**:
   - **Severity P1 (Auth/Tenant/Policy Bypass/Disbursement Risk)**: Immediately switch affected tenant to `shadow` or `read_only` mode via `PUT /api/v1/release/tenants/deployment-mode`, freeze active keys, capture `GET /api/v1/proofs/audit/export`, and open postmortem.
   - **Severity P2 (Worker Backlog / Circuit Breaker Open / Budget Exceeded)**: Inspect Grafana Prometheus panel (`quorum_worker_queue_depth`, `quorum_circuit_breaker_state`) and trace `X-Correlation-ID` across API/Worker logs.
