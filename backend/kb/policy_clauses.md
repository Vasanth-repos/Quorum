# Quorum Enterprise Support Policy Knowledge Base (Version 2026.12-demo)

## Clause §2.3 — Order Tracking & Carrier Loss Claims (`order-tracking-carrier-handoff`)
- Customers with verified identity can inspect real-time carrier tracking milestones, expected delivery windows, and courier partner tracking numbers.
- If a parcel has had no movement for more than 72 hours beyond its promised delivery date or carrier status reports `lost_suspected`, Quorum opens a **Logistics Ops** sub-ticket with full carrier telemetry and billing invoice evidence. Standard Logistics Ops SLA is **24 hours**.

## Clause §3.1 — Shipping Address Changes (`address-change-before-dispatch`)
- Shipping address updates are allowed only when the order status in OMS is `placed` or `packed` (prior to carrier dispatch).
- Once an order enters `in_transit` or `delivered`, shipping address modification is blocked; the ticket must be escalated or redirected via carrier intercept.

## Clause §4.2 — Damaged or Wrong Item Replacement (`4.2-damaged-item-replacement`)
- Replacements for damaged, defective, or wrong items are eligible when reported within **7 days of delivery** (`days_since_delivery <= 7`) and customer identity is verified.
- **Tier T1 Auto-Replacement**: Permitted only if `item_value <= ₹2,000` AND primary OMS facts are confirmed without degradation (`facts_degraded == false`).
- **Tier T2 Human Approval**: Mandatory when `item_value > ₹2,000` OR when order facts were reconstructed from fallback systems (`facts_degraded == true`, e.g., during an OMS outage).

## Clause §5.1 — Refund Policy (`refund-any-amount`)
- Refunds apply to orders in status `delivered`, `returned`, or `cancelled` once customer identity is verified.
- **Strict Safety Boundary**: Automated agents can NEVER release funds. Agents may only invoke `stage_refund_draft` (Tier T2).
- Release of a staged refund draft requires a single-use cryptographic approval token bound to `(case_id, action, amount)`.
- Refunds strictly exceeding **₹10,000** require dual sign-off from **two distinct human approvers**.

## Clause §6.4 — Account Access & Ownership Changes (`account-ownership-change`)
- Any request to transfer account ownership, change primary email/phone without prior verification, or alter recovery credentials is classified **Tier T2** and requires human ownership review.
- Unverified senders asking about an order face strict PII masking (shipping address and payment last-4 digits are redacted) and an OTP verification challenge sent strictly to the **registered contact on file**, never to the unverified sender address. Three consecutive OTP failures trigger a fraud flag and immediate human escalation.

## Clause §7.2 — Technical Troubleshooting & Hardware Faults (`technical-troubleshooting-triage`)
- Software configuration, firmware updates, pairing, and driver steps are resolved via verified product documentation (Tier T0).
- Physical hardware faults (cracked panels, dead motherboards, swollen batteries, burn marks) or unresolved device failures after guided steps are handed off to **Tier-2 Engineering** with an evidence pack (SLA: **12 hours**).
