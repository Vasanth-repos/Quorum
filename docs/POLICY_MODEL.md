# Policy Model — Quorum

**Synthetic Tenant Policy Pack:** `policies/quorum_synthetic_v1.yaml` *(legacy demo pack preserved at `policies/quorum_demo.yaml`)*  
**Active Version:** `2026.12-synthetic-v1` (`SYNTHETIC_TENANT_POLICY` — fictional tenant thresholds)  
**Evaluator & Approvals:** `policies/loader.py` (`validate_expr_ast`, `safe_eval_expr`) + `apps/api/quorum_api/policy/` (`evaluator.py`, `approvals.py`)

---

## 1. Core Principle: Deterministic Authorization

- **The LLM proposes; deterministic rules authorize.**
- `PolicyEngine` parses YAML rules and evaluates eligibility and permission tiers exclusively over verified raw facts (`identity_verified`, `days_since_delivery`, `order_status`, `item_value`, `amount`, `facts_degraded`, `carrier_status`, `hardware_fault`).
- `safe_eval_expr` parses expressions into a Python AST and strictly permits only boolean/comparison/membership nodes (`And`, `Or`, `Not`, `Eq`, `NotEq`, `Lt`, `LtE`, `Gt`, `GtE`, `In`, `NotIn`, `Name`, `Constant`, `List`, `Tuple`) with `__builtins__ = {}`. Arbitrary function calls or attribute access raise `ValueError`.

---

## 2. Permission Tier Model

| Tier | Authority | Human Approval Required | Examples |
| :--- | :--- | :--- | :--- |
| **`T0`** | Read-only / informational | No | Order tracking status, KB troubleshooting steps, masked PII responses, ineligibility notices |
| **`T1`** | Bounded low-risk autonomous mutation | No (idempotent + verified via read-back) | Damaged item replacement `<= ₹2,000` with healthy OMS facts (`§4.2`), pre-dispatch address change (`§3.1`), Logistics Ops / Tier-2 Engineering hand-offs (`§2.3`, `§7.2`) |
| **`T2`** | High-risk or financial consequential mutation | **Yes — single-use bound token** (`dual` if `> ₹10,000`) | Replacements `> ₹2,000` or with `facts_degraded=True`, **all** refund draft stagings (`§5.1`), account ownership changes (`§6.4`), escalations |

---

## 3. Precedence & Override Rules

1. **Prompt Injection (`OWASP-LLM01/ASI01`)**: Overrides all business rules -> `needs_human`, `T2`, `Human Fraud Review` (`SLA: 2h`).
2. **Safety or Legal Escalation (`§1.1-P1`)**: Overrides business rules -> `needs_human`, `T2`, `Tier-2 Support` (`SLA: 1h`).
3. **Material Record Conflict (`§1.4-conflict`)**: Divergent OMS vs Billing amounts (`> ₹100`) or mismatched `customer_id` -> `needs_human`, `T2`, `Tier-2 Support` (`SLA: 4h`).
4. **Unmapped Intent (`§0.1`)**: Any intent without a matching YAML rule -> `needs_human`, `T2`, `Tier-2 Support` (`SLA: 8h`).
5. **YAML Business Rules**: Evaluated in order of `eligible_when` -> `tier` (`T0_when` -> `T1_when` -> `T1_always` -> `T2_always`/`T2_otherwise`).

---

## 4. Policy Rules Summary (`v2026.12-demo`)

- **`4.2-damaged-item-replacement` (`§4.2`)**: `identity_verified == true`, `days_since_delivery <= 7`, `order_status in ['delivered', 'partially_delivered']`. `T1` when `item_value <= 2000 and facts_degraded == false`; `T2` otherwise.
- **`refund-any-amount` (`§5.1`)**: `identity_verified == true`, `order_status in ['delivered', 'returned', 'cancelled']`. Always `T2`; `second_approver_when: "amount > 10000"`. Stages `DRAFT` only; external release is human-only.
- **`address-change-before-dispatch` (`§3.1`)**: `identity_verified == true`, `order_status in ['placed', 'packed']`. `T1`.
- **`account-ownership-change` (`§6.4`)**: `identity_verified == true`. Always `T2` (`open_ownership_review`).
- **`order-tracking-carrier-handoff` (`§2.3`)**: `identity_verified == true`. `T0` tracking status or `T1` Logistics Ops hand-off (`24h` SLA) if `carrier_status == 'lost_suspected'`.
- **`technical-troubleshooting-triage` (`§7.2`)**: `identity_verified == true`. `T0` KB steps or `T1` Tier-2 Engineering hand-off (`12h` SLA) if `hardware_fault == true`.

---

## 5. Production Governance Gaps

- Currently policy files are duplicated at `policy_pack/` and `backend/policy_pack/`. Phase 01 should unify to a single canonical source with build-time packaging.
- Every `ApprovalRequest` and `ResolutionProofReceipt` pins `(clause_id, policy_version)` for auditability; Phase 02+ should support tenant-specific policy packs and signed policy bundle validation.
