# ADR-004: Mandatory Source-System Read-Back & Hash-Chained Proof Receipts

- **Status:** Accepted
- **Date:** 2026-12-13
- **Context:** Enterprise APIs can return HTTP 200 without committing downstream state, and LLM replies can falsely claim an action succeeded.
- **Decision:**
  - `Executor` captures `before_snapshot` and `expected_post_condition` prior to writes.
  - An independent `Verifier` agent (`backend/app/agents/verifier.py`) performs read-only (`T0`) MCP queries against the source system after execution, computes `state_diff`, and fails verification if post-conditions do not match.
  - Only upon verified success (or confirmed escalation) does `Verifier` write a `ResolutionProofReceipt` anchored in the SHA-256 hash-chained `audit_chain`.
- **Consequences:**
  - Prevents false-positive ticket closures (`RESOLVED` without verified state change).
  - Provides cryptographic tamper-evidence across case history, approvals, tool calls, and state diffs.
