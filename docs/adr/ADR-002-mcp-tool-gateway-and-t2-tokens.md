# ADR-002: Centralized MCP Tool Gateway & Single-Use T2 Approval Tokens

- **Status:** Accepted
- **Date:** 2026-12-13
- **Context:** Multi-agent systems fail catastrophically if agents can call enterprise databases directly or if consequential actions rely on prompt-level confirmations.
- **Decision:** All enterprise read and write operations must pass through `MCPToolGateway` (`backend/app/services/mcp_gateway.py`), which enforces:
  1. Per-agent tool allow-lists (`retrieval`, `executor`, `verifier`).
  2. Strict Pydantic argument schemas.
  3. Mandatory `idempotency_key` deduplication on writes.
  4. Tool-layer verification of single-use, time-bounded `ApprovalToken` records bound to `(case_id, action, amount)` for any `T2` mutation.
- **Consequences:**
  - Prompt-injected or malfunctioning agents cannot invoke unpermitted tools or replay/escalate token amounts.
  - Every tool invocation emits audit-chain records and Prometheus latency/error telemetry.
