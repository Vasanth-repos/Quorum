# ADR-001: Deterministic YAML Policy Gate over LLM Authorization

- **Status:** Accepted
- **Date:** 2026-12-13
- **Context:** Support automation platforms face prompt-injection (`OWASP LLM01`) and hallucinated eligibility risks if an LLM decides whether a customer qualifies for a replacement, address update, or refund.
- **Decision:** All business eligibility and permission tiering (`T0`, `T1`, `T2`) is evaluated deterministically by `PolicyEngine` (`backend/app/policy/engine.py`) using versioned YAML policy packs and an AST-restricted expression evaluator (`safe_eval_expr`) over verified source-system facts.
- **Consequences:**
  - The LLM proposes intent/classification and drafts communications, but can never override or bypass policy outcomes.
  - Every decision pins an immutable `(rule_id, clause_id, policy_version)` tuple for auditability.
  - Adding new business rules requires YAML schema validation and deterministic unit tests rather than prompt tuning.
