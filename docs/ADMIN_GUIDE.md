# Administrator Guide — Quorum Autonomous Support Resolution Platform

**Audience:** Platform Administrators, Support Supervisors, Finance Approvers, Security Auditors  
**Version:** `1.0.0-rc1`

---

## 1. Roles & Separation of Duties

| Role | Primary Capabilities | Restricted Boundaries |
| :--- | :--- | :--- |
| **Customer** | Submit cases, verify OTP, upload scanned attachments, track verified receipts & reopen closed cases | Zero access to other customers' records, staff UI, approvals, or internal traces |
| **Support Agent** | View ticket inbox, workspace evidence, KB troubleshooting docs, and customer communications | Cannot approve `T2` consequential actions or alter policies/tenants |
| **Supervisor** | Review & decide `T2` operational approvals (replacements > INR 2,000, ownership review), claim escalations | Cannot self-approve dual-approver actions (`finance_approver` distinct user required) |
| **Finance Approver** | Review & approve `T2` refund drafts (including dual-approver checks > INR 10,000) | Quorum stages **DRAFT** refund records only; human disbursement occurs outside Quorum |
| **Tenant Administrator** | Guided onboarding, deployment-mode promotion, connectors, KB docs, user role assignment, budgets, telemetry retention | Cannot enable Chaos fault injection in production (`QUORUM_ENV=production`) |
| **Read-Only Auditor** | Inspect Proof Ledger, verify SHA-256 hash chain against checkpoints, view redacted telemetry | Read-only across all endpoints (`HTTP 403` on mutations) |

---

## 2. Guided New-Tenant Onboarding & Rollout Stages

1. **Provision in Shadow Mode**: Call `POST /api/v1/release/tenants/onboard` (authenticated `tenant_admin`). Quorum initializes the tenant in **`deployment_mode = "shadow"`** with its admin membership and daily token/cost budget.
2. **Configure Policies & Knowledge Base**: Upload tenant YAML rules/synthetic KB documents via `POST /api/v1/knowledge/documents` (`access_level` properly scoped).
3. **Connect Enterprise Adapters in Sandbox**: Register Zendesk/Shopify/HubSpot/EasyPost/Resend/Stripe credentials under `environment_mode="sandbox"` in Command Centre (`Connectors`). Test connections (`POST /api/v1/integrations/connectors/{id}/test`) and webhook signature verification before pointing live traffic.
4. **Promote Incrementally (`PUT /api/v1/release/tenants/deployment-mode`)**:
   - `shadow`: Evaluates policies and logs recommendations; blocks automated T1/T2 business writes.
   - `read_only`: T0 read/tracking/KB replies allowed; mutating operations require human handling.
   - `low_risk` *(requires `pilot_outcomes_reviewed=true`)*: Enables eligible reversible T1 updates/replacements within policy limits; T2 stays human-approved.
   - `consequential_human` *(requires `pilot_outcomes_reviewed=true`)*: Full policy-enforced workflow while keeping all T2 actions and financial disbursements strictly under human control.

---

## 3. Approving Consequential (`T2`) Requests Safely

- Open the **Approvals Queue** in the Command Centre (`apps/web`).
- Inspect: **policy version & clause ID** (e.g., `§4.2`, `§5.1`, `§6.4`), **before -> after state preview**, exact **monetary amount & currency**, and **evidence freshness**.
- Explicit action details must match stored hashes; any post-approval change in order status or approved amount invalidates the single-use credential token inside `MCPToolGateway` at execution time.
- Refunds > INR 10,000 require two distinct authorized approvers (`approver_1 != approver_2`).
