# SYNTHETIC TENANT POLICIES — Support Resolution Policy Guide (Version 2026.12-synthetic-v1)

> **SYNTHETIC POLICY NOTICE:** All rules in this document are fictional synthetic tenant policies authored strictly for Quorum platform operations, evaluation, and verification.

## Clause §4.2 — Damaged Product Replacement Within Seven Days (`§4.2`)
- **Eligibility Window**: Customers who receive a physically damaged, defective, or wrong item are eligible for replacement when reported within **7 days of confirmed delivery** (`days_since_delivery <= 7`) and customer identity is verified.
- **Tier T1 Auto-Replacement**: Orders valued at or below **INR 2,000** (`200000` minor units) with complete non-degraded OMS records qualify for automatic replacement (`create_replacement_request`).
- **Tier T2 Human Approval**: Orders strictly exceeding **INR 2,000** (for example flagship laptop ProBook Z15 orders around INR 54,990) OR cases with degraded/reconstructed OMS facts escalate to **T2 Supervisor Approval** before creating a replacement.

## Clause §2.3 — Order Tracking & Delivery Exceptions (`§2.3`)
- Verified customers receive live carrier scan milestones and estimated delivery dates (`T0`).
- Shipments marked `EXCEPTION`, `LOST_SUSPECTED`, or stalled without movement beyond **72 hours** trigger a **Logistics Ops** exception hand-off (`SLA: 24 hours`) with full carrier telemetry and billing invoice evidence.

## Clause §3.1 — Pre-Dispatch Shipping Address Changes (`§3.1`)
- Customers may update their shipping address automatically (`T1`) **only while the OMS order remains in `PLACED` or `PACKED` status**.
- Once an order transitions to `DISPATCHED` or `DELIVERED`, OMS address modification is denied and requires carrier exception escalation.

## Clause §5.1 — Refund Drafts & External Settlement Separation (`§5.1`)
- Refund requests on `DELIVERED`, `RETURNED`, or `CANCELLED` orders require verified customer identity and valid invoice matching.
- **No Automated Fund Release**: Quorum agents can only stage a `DRAFT` refund record (`T2`). Money disbursement happens strictly outside Quorum via an authenticated human payment workflow. Refunds exceeding **INR 10,000** (`1000000` minor units) require **dual distinct human approvers**.

## Clause §6.4 — Account Access, Ownership & Contact Updates (`§6.4`)
- Requests to recover locked accounts, transfer ownership, or modify registered email/phone details require OTP identity verification sent strictly to the **CRM-verified contact on file**.
- Three failed OTP attempts trigger `ESCALATED` status for human security review.

## Clause §7.2 — Technical Troubleshooting & Hardware Fault Escalation (`§7.2`)
- Guided firmware, BIOS battery calibration, driver updates, and display cable diagnostics are delivered from verified product manuals (`T0`).
- Confirmed hardware defects (cracked panels, dead boards, swollen batteries, burn marks) escalate cleanly to **Tier-2 Engineering** (`SLA: 12 hours`).
