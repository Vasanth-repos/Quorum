# ADR-003: Draft-Only Refund Staging & External Human Fund Release

- **Status:** Accepted
- **Date:** 2026-12-13
- **Context:** Autonomous AI systems must never directly trigger irreversible monetary disbursements.
- **Decision:**
  - Agents only have access to `payments_stage_refund_draft` (`T2`), which creates a `RefundDraft` in `DRAFT` status after single (or dual, `> ₹10,000`) human approval.
  - No MCP tool exists for releasing funds.
  - In production (Phase 03), actual fund disbursement must occur in an authorized human-controlled external payment workflow, reconciled back into Quorum via signed webhook (`POST /api/webhooks/payments/refund-settled`).
- **Consequences:**
  - Eliminates autonomous financial loss from model errors or prompt injection.
  - Current demo endpoint `POST /api/refunds/{refund_id}/release` is explicitly flagged as a temporary simulation to be replaced by external webhook reconciliation in Phase 03.
