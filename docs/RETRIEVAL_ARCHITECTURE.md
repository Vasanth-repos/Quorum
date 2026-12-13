# Knowledge & Retrieval Architecture — Quorum

**Status:** Phase 05 Implemented in `apps/api` (`Pre-Production`)  
**Policy Pack Classification:** All included policies (`policies/quorum_synthetic_v1.yaml` & `policies/synthetic_kb/*.md`) are explicitly labeled **Synthetic Tenant Policies** for Quorum testing and operational evaluation.

---

## 1. End-to-End Ingestion, Indexing & Hybrid Retrieval Flow

```mermaid
flowchart TD
    Upload["Upload: PDF / Markdown / Text / Approved HTML"] --> Val["Validation: Size + MIME + Magic Bytes + Malware Scanner + Safe HTML Sanitizer"]
    Val --> Parse["Parse & Normalize (NFKC) + Extract Clause IDs (§4.2, §5.1, etc.) + Firewall Injection Scan"]
    Parse --> Hash["SHA-256 Content Hash & Version Check (SUPERSEDE prior version if configured)"]
    Hash --> Chunk["Metadata-Aware Chunker (section_title, clause_id, page_number, tokens)"]
    Chunk --> Emb["Configurable EmbeddingProvider (local_deterministic | openai_compatible)"]
    Emb --> DB["PostgreSQL / SQLite (kb_documents, kb_chunks) + pgvector (kb_chunk_pgvectors)"]

    Query["Search / Retrieval Query"] --> Pre["SQL Pre-Filter BEFORE Retrieval:<br/>tenant_id AND status='ACTIVE' AND access_level IN role_levels<br/>AND effective_from <= now AND (expires_at IS NULL OR expires_at > now)"]
    Pre --> Sem["pgvector Cosine Similarity (<=>) / Vector Dot-Product"]
    Pre --> BM25["Okapi BM25 Lexical Score"]
    Sem --> Rerank["Hybrid Reranker (+ Clause Exact Boost + Token Coverage)"]
    BM25 --> Rerank
    Rerank --> Cite["KBChunkCitation (policy_version, clause_id, hash, untrusted_data=true)"]
```

---

## 2. Pre-Retrieval Security & Access Boundaries

- **Strict Pre-Filtering Before Scoring**: Queries filter in SQL on `(tenant_id, status='ACTIVE', access_level, effective_from, expires_at)` **before** loading chunk vectors or computing BM25 scores.
  - `customer`: `public`, `customer`
  - `support_agent`, `finance_approver`, `auditor`: `public`, `customer`, `internal`
  - `supervisor`, `tenant_admin`: `public`, `customer`, `internal`, `restricted`
- **Cross-Tenant Isolation**: Zero shared vector lookups; PostgreSQL `kb_chunk_pgvectors` filters explicitly on `tenant_id` and allowed access levels.
- **Expiration Exclusion**: Expired or not-yet-effective policy documents are excluded automatically from active retrieval and Retrieval Agent evaluations.
- **Untrusted Data Rule**: Every `KBChunkCitation` and domain `FactRecord` marks `untrusted_data=True`. Retrieved text is reference evidence only and never executes tool calls or overrides `PolicyEngine`.

---

## 3. Retrieval Agent Source-of-Truth & Conflict Matrix (`apps/api/quorum_api/retrieval/retrieval_agent.py`)

| Domain Field | Authoritative Source | Freshness & Provenance | Conflict & Incomplete-Evidence Rule |
| :--- | :--- | :--- | :--- |
| `customer_identity`, `verified_contacts` | **CRM** | `FactRecord(source='crm', provenance='authoritative_crm')`; masked if identity unverified | If CRM record missing -> `evidence_status='INCOMPLETE'` (`crm:customer:...`) |
| `order_status`, `order_line_items`, `item_value_minor` | **OMS** | `FactRecord(source='oms', provenance='authoritative_oms')` | If `order_id` missing from OMS -> explicit `INCOMPLETE`, never fabricated |
| `invoice_amount_minor`, `payment_status` | **Billing** | `FactRecord(source='billing', provenance='authoritative_billing')` | OMS `total_minor` vs Billing `amount_minor` divergence (> ₹100 / different currency) -> `CONFLICTING` |
| `shipment_status`, `delivered_at` | **Carrier** | `FactRecord(source='carrier', provenance='authoritative_carrier')` | OMS `CANCELLED` vs Carrier `DELIVERED` (or `DELIVERED` vs `LOST_SUSPECTED`) -> `CONFLICTING` |
| `ticket_history` | **Ticketing** | `FactRecord(source='ticketing', provenance='authoritative_ticketing')` | Tenant & customer scoped summary only |
| `policy_clauses` | **Knowledge Base** | `FactRecord(source='knowledge_base', ...)` + `KBChunkCitation`s | Missing active clause citations -> explicit `INCOMPLETE` |

---

## 4. Synthetic Tenant Policy Pack Coverage (`policies/quorum_synthetic_v1.yaml`)

- **Clause `§4.2`**: Damaged-product replacement eligible within **7 days** of delivery (Tier T1 up to INR 2,000 with complete verified OMS facts; T2 approval above INR 2,000 or on incomplete/conflicting evidence).
- **Clause `§2.3`**: Delivery exceptions & lost parcel Logistics Ops hand-off (`24h` SLA).
- **Clause `§3.1`**: Pre-dispatch shipping address update (`PLACED` / `PACKED` only).
- **Clause `§5.1`**: Refund draft staging only (never auto-disbursed; dual distinct approvers strictly above INR 10,000).
- **Clause `§6.4`**: Account access recovery & OTP verification strictly to CRM-verified contact.
- **Clause `§7.2` / `§PM-101`**: Technical troubleshooting steps & Tier-2 Engineering hardware fault escalation (`12h` SLA).
