# Release Notes — Quorum `1.0.0-rc1`

**Release Tag:** `1.0.0-rc1`  
**Branch:** `vs`  
**Classification:** **Staging-Ready / Pilot-Candidate Pre-Production**

---

## Summary of Capabilities Delivered (Phases 01–17)

- **Foundational Monorepo & Schema (`0001`–`0016`)**: FastAPI `/api/v1`, Celery workers, React+Vite+TypeScript+Tailwind+shadcn/ui frontend (`apps/web`), shared contracts (`packages/contracts`), Alembic migrations, PostgreSQL/`pgvector`, Redis, and S3 adapters.
- **Enterprise Sandbox & Security**: 6 stateful enterprise domains (CRM, OMS, Billing, Carrier, Ticketing, Payments Drafts), OIDC/JWKS auth, 6 RBAC roles, strict tenant/customer isolation, HMAC OTP challenges, Presidio PII/OTP scrubbing, and quarantine attachment validation.
- **Omnichannel Intake, Hybrid KB & Policy-as-Code**: Normalized ingestion + duplicate linking, `pgvector`+BM25 hybrid search, pure AST YAML policy evaluator (`T0`/`T1`/`T2`), single-use HMAC approvals, and dual-approver refunds (`> INR 10,000`).
- **Secure MCP Gateway, 7-Agent Orchestrator & Independent Proof Ledger**: Allow-listed Pydantic tools, `LangGraph` `StateGraph` with interrupt/resume + bounded replanning, independent source read-back verification, customer-safe `ResolutionProofReceipt`, SHA-256 `audit_chain` + checkpoint anchors, resilience retries/circuit-breakers/DLQ, and isolated staging Chaos Switchboard.
- **Portals & Real Connectors**: Customer Support Portal (`apps/web`), Supervisor & Glass-Box Command Centre (React Flow execution graph, explicit T2 confirmations), and capability-declared Zendesk/Shopify/HubSpot/EasyPost/Resend/Stripe connectors.
- **Evaluation, Observability & Release Engineering**: 220×3 tau-style benchmark, adversarial security & AST SAST scanners, Prometheus `/metrics` + Grafana alerts, privacy-scrubbed Langfuse tracing, bounded pools + KB TTL cache + HTTP backpressure, multi-stage non-root multi-arch Dockerfiles, Kubernetes TLS/NetworkPolicy manifests, `backup_restore.py`, `release_gate.py`, guided `shadow`-mode tenant onboarding, and right-to-deletion scrubbing.
