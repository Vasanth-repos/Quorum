# ADR-005: LangGraph Durable Checkpointing & Target Enterprise Stack Alignment

- **Status:** Accepted (Partial Implementation — Gap Tracked)
- **Date:** 2026-12-13
- **Context:** Long-running support cases pause for missing customer info, OTP verification, human `T2` approvals, and system recovery. In addition, the enterprise platform requires React + Vite + Tailwind + shadcn/ui + React Flow, FastAPI + LangGraph + LiteLLM + Presidio + Alembic + Celery + S3 + Langfuse + PostgreSQL/`pgvector` + Redis on Windows dev and Linux ARM64 prod.
- **Decision:**
  - Use a central LangGraph `StateGraph` (`PostgresSaver` in production, `SqliteSaver` in local single-process dev) to persist state and execute `interrupt()`/`resume` across crashes and restarts.
  - Preserve working baseline modules (`PolicyEngine`, `MCPToolGateway`, `audit_chain`, `WebhookRESTConnector`, `QuorumState`) while closing stack gaps systematically in Phases 01–05 (`docs/IMPLEMENTATION_ROADMAP.md`).
- **Consequences:**
  - Zero feature rewrites of proven invariants; incremental hardening from demo baseline to enterprise production.
  - Explicitly forbids declaring production readiness until Alembic, mandatory auth/multi-tenancy, Presidio, LiteLLM, Celery, S3, Langfuse, external payment reconciliation, and Tailwind/shadcn migrations are verified.
