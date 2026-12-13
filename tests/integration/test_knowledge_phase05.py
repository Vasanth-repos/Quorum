from __future__ import annotations

import hashlib
from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from quorum_contracts import KBSearchResponse
from quorum_integrations import EICAR_SIGNATURE
from sqlalchemy.orm import sessionmaker

from policies.loader import load_policy_pack
from quorum_api import db as api_db
from quorum_api.config import settings
from quorum_api.db import utcnow
from quorum_api.main import create_app
from quorum_api.sandbox_db import SandboxBillingInvoice
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security.seed import seed_security_directory
from tests.conftest import login_headers


def _make_minimal_pdf(text_line: str) -> bytes:
    """Generate a valid single-page PDF with embedded ASCII text using only stdlib."""
    safe = text_line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT\n/F1 12 Tf\n72 720 Td\n({safe}) Tj\nET\n".encode("latin-1")
    objs: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> /MediaBox [0 0 612 792] /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        b"5 0 obj\n<< /Length "
        + str(len(stream)).encode("ascii")
        + b" >>\nstream\n"
        + stream
        + b"endstream\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_start = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_start}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


@pytest.fixture()
def phase05_env(tmp_path: Path):
    old_url = settings.quorum_database_url
    db_path = tmp_path / "phase05_kb.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    settings.quorum_database_url = db_url

    alembic_ini = Path(__file__).resolve().parents[2] / "apps" / "api" / "alembic.ini"
    command.upgrade(Config(str(alembic_ini)), "head")

    eng = api_db.create_db_engine(db_url)
    sf = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    api_db.engine = eng
    api_db.SessionLocal = sf

    with sf() as s:
        seed_security_directory(s)
        seed_sandbox_data(s)

    client = TestClient(create_app())
    try:
        yield client, sf
    finally:
        eng.dispose()
        settings.quorum_database_url = old_url


def test_kb_ingestion_formats_hashing_versioning_reindex_delete(phase05_env):
    client, _sf = phase05_env
    admin_hdr = login_headers(client, username="admin1@quorum.local")

    # 1. PDF upload
    pdf_bytes = _make_minimal_pdf("Section 4.2 ProBook Z15 laptop replacement manual")
    r_pdf = client.post(
        "/api/v1/knowledge/documents",
        headers=admin_hdr,
        data={
            "doc_key": "laptop-pdf-manual",
            "title": "ProBook Z15 PDF Manual",
            "category": "product_manual",
            "access_level": "customer",
        },
        files={"file": ("manual.pdf", pdf_bytes, "application/pdf")},
    )
    assert r_pdf.status_code == 201, r_pdf.text
    assert r_pdf.json()["source_format"] == "pdf"
    assert r_pdf.json()["chunk_count"] >= 1

    # 2. Approved HTML upload + unsafe <script> rejection
    good_html = (
        b"<section><h2>Clause \xc2\xa74.2 Screen Care</h2><p>Handle cracked screens carefully.</p></section>"
    )
    r_html = client.post(
        "/api/v1/knowledge/documents",
        headers=admin_hdr,
        data={
            "doc_key": "html-guide",
            "title": "Approved HTML Guide",
            "category": "troubleshooting_guide",
            "access_level": "public",
        },
        files={"file": ("guide.html", good_html, "text/html")},
    )
    assert r_html.status_code == 201, r_html.text
    assert r_html.json()["source_format"] == "html"

    bad_html = b"<div><script>alert(1)</script><p>Bad doc</p></div>"
    r_bad_html = client.post(
        "/api/v1/knowledge/documents",
        headers=admin_hdr,
        data={"doc_key": "bad-html", "title": "Bad HTML", "access_level": "public"},
        files={"file": ("bad.html", bad_html, "text/html")},
    )
    assert r_bad_html.status_code == 422

    # Malware rejection
    r_eicar = client.post(
        "/api/v1/knowledge/documents",
        headers=admin_hdr,
        data={"doc_key": "evil-txt", "title": "Evil Text", "access_level": "public"},
        files={"file": ("evil.txt", EICAR_SIGNATURE, "text/plain")},
    )
    assert r_eicar.status_code == 422

    # 3. Markdown versioning + content-hash deduplication + reindex + delete
    md_v1 = "## Clause §9.1 Warranty Extension\nCoverage lasts 12 months for registered devices."
    r_v1 = client.post(
        "/api/v1/knowledge/documents",
        headers=admin_hdr,
        data={
            "doc_key": "warranty-note",
            "title": "Warranty Note",
            "category": "faq",
            "access_level": "public",
            "text_content": md_v1,
            "filename": "warranty.md",
        },
    )
    assert r_v1.status_code == 201
    doc_v1 = r_v1.json()
    assert doc_v1["version_number"] == 1
    assert doc_v1["content_hash"] == hashlib.sha256(md_v1.encode("utf-8")).hexdigest()

    # Exact duplicate upload returns same document without creating v2
    r_dup = client.post(
        "/api/v1/knowledge/documents",
        headers=admin_hdr,
        data={
            "doc_key": "warranty-note",
            "title": "Warranty Note",
            "category": "faq",
            "access_level": "public",
            "text_content": md_v1,
            "filename": "warranty.md",
        },
    )
    assert r_dup.status_code == 201
    assert r_dup.json()["document_id"] == doc_v1["document_id"]

    # Updated content creates v2 and supersedes v1
    md_v2 = "## Clause §9.1 Warranty Extension Updated\nCoverage extended to 24 months for ProBook Z15."
    r_v2 = client.post(
        "/api/v1/knowledge/documents",
        headers=admin_hdr,
        data={
            "doc_key": "warranty-note",
            "title": "Warranty Note v2",
            "category": "faq",
            "access_level": "public",
            "text_content": md_v2,
            "filename": "warranty.md",
        },
    )
    assert r_v2.status_code == 201
    assert r_v2.json()["version_number"] == 2
    v2_id = r_v2.json()["document_id"]

    search_v2 = client.post(
        "/api/v1/knowledge/search",
        headers=admin_hdr,
        json={"query": "ProBook warranty 24 months", "top_k": 5},
    )
    assert search_v2.status_code == 200
    docs_returned = {r["document_id"] for r in search_v2.json()["results"]}
    assert v2_id in docs_returned
    assert doc_v1["document_id"] not in docs_returned

    # Re-index & delete
    r_reidx = client.post(f"/api/v1/knowledge/documents/{v2_id}/reindex", headers=admin_hdr)
    assert r_reidx.status_code == 200

    r_del = client.delete(f"/api/v1/knowledge/documents/{v2_id}", headers=admin_hdr)
    assert r_del.status_code == 200
    assert r_del.json()["status"] == "DELETED"

    search_after_del = client.post(
        "/api/v1/knowledge/search",
        headers=admin_hdr,
        json={"query": "ProBook warranty 24 months", "top_k": 5},
    )
    assert v2_id not in {r["document_id"] for r in search_after_del.json()["results"]}


def test_cross_tenant_impossible_and_access_level_prefiltering(phase05_env):
    client, _sf = phase05_env
    admin_hdr = login_headers(client, username="admin1@quorum.local")
    cust_hdr = login_headers(client, username="priya.nair@example.invalid")
    agent_hdr = login_headers(client, username="agent1@quorum.local")
    sup_hdr = login_headers(client, username="supervisor1@quorum.local")
    beta_hdr = login_headers(client, username="beta.admin@quorum.local", tenant_id="tenant-beta")

    for lvl, marker in [
        ("customer", "ALPHA_CUSTOMER_GUIDE"),
        ("internal", "ALPHA_INTERNAL_RUNBOOK"),
        ("restricted", "ALPHA_RESTRICTED_ESCALATION"),
    ]:
        r = client.post(
            "/api/v1/knowledge/documents",
            headers=admin_hdr,
            data={
                "doc_key": f"doc-{lvl}",
                "title": f"Alpha {lvl} SOP",
                "category": "operational_procedure",
                "access_level": lvl,
                "text_content": f"## Clause §8.{lvl[:1]}\nSecret marker token {marker} for tenant procedures.",
                "filename": f"{lvl}.md",
            },
        )
        assert r.status_code == 201

    # Tenant Beta searches exact unique marker -> MUST return 0 candidates
    beta_res = KBSearchResponse(
        **client.post(
            "/api/v1/knowledge/search",
            headers=beta_hdr,
            json={"query": "ALPHA_CUSTOMER_GUIDE ALPHA_INTERNAL_RUNBOOK", "top_k": 10},
        ).json()
    )
    assert beta_res.total_candidates_scanned == 0
    assert beta_res.results == []

    # Customer in tenant Alpha only sees public+customer
    cust_res = KBSearchResponse(
        **client.post(
            "/api/v1/knowledge/search",
            headers=cust_hdr,
            json={"query": "ALPHA_INTERNAL_RUNBOOK ALPHA_RESTRICTED_ESCALATION ALPHA_CUSTOMER_GUIDE"},
        ).json()
    )
    assert set(cust_res.allowed_access_levels) == {"public", "customer"}
    assert cust_res.total_candidates_scanned == 1
    assert cust_res.results[0].access_level == "customer"

    # Support agent sees customer + internal, NEVER restricted
    agent_res = KBSearchResponse(
        **client.post(
            "/api/v1/knowledge/search",
            headers=agent_hdr,
            json={"query": "ALPHA_RESTRICTED_ESCALATION ALPHA_INTERNAL_RUNBOOK"},
        ).json()
    )
    assert "restricted" not in agent_res.allowed_access_levels
    assert all(r.access_level != "restricted" for r in agent_res.results)

    # Supervisor sees restricted too
    sup_res = KBSearchResponse(
        **client.post(
            "/api/v1/knowledge/search",
            headers=sup_hdr,
            json={"query": "ALPHA_RESTRICTED_ESCALATION"},
        ).json()
    )
    assert any(r.access_level == "restricted" for r in sup_res.results)


def test_expired_policies_excluded_and_synthetic_clause_4_2_citations(phase05_env):
    client, _sf = phase05_env
    admin_hdr = login_headers(client, username="admin1@quorum.local")
    agent_hdr = login_headers(client, username="agent1@quorum.local")

    # Verify synthetic YAML policy pack loads cleanly & carries Clause §4.2
    pack = load_policy_pack("policies/quorum_synthetic_v1.yaml")
    assert "synthetic" in pack.policy_pack.lower()
    assert any(r.clause == "§4.2" for r in pack.rules)

    # Seed active synthetic KB pack (contains §4.2 7-day replacement policy)
    seeded = client.post("/api/v1/knowledge/seed-synthetic-pack", headers=admin_hdr)
    assert seeded.status_code == 201
    assert len(seeded.json()) >= 2

    # Upload expired policy + future-effective policy
    past_start = (utcnow() - timedelta(days=30)).isoformat()
    past_end = (utcnow() - timedelta(days=1)).isoformat()
    r_exp = client.post(
        "/api/v1/knowledge/documents",
        headers=admin_hdr,
        data={
            "doc_key": "old-expired-policy",
            "title": "Expired 2020 Damage Policy",
            "category": "support_policy",
            "access_level": "customer",
            "effective_from": past_start,
            "expires_at": past_end,
            "text_content": "## Clause §4.0 Legacy Rule\nEXPIRED_MARKER_99 damaged product 30-day window.",
        },
    )
    assert r_exp.status_code == 201
    assert r_exp.json()["status"] == "EXPIRED"

    future_start = (utcnow() + timedelta(days=10)).isoformat()
    r_fut = client.post(
        "/api/v1/knowledge/documents",
        headers=admin_hdr,
        data={
            "doc_key": "future-policy",
            "title": "Future 2027 Damage Policy",
            "category": "support_policy",
            "access_level": "customer",
            "effective_from": future_start,
            "text_content": "## Clause §4.9 Future Rule\nFUTURE_MARKER_77 not active yet.",
        },
    )
    assert r_fut.status_code == 201

    search_exp = client.post(
        "/api/v1/knowledge/search",
        headers=agent_hdr,
        json={"query": "EXPIRED_MARKER_99 FUTURE_MARKER_77", "top_k": 5},
    ).json()
    excerpts = " ".join(r["excerpt"] for r in search_exp["results"])
    assert "EXPIRED_MARKER_99" not in excerpts
    assert "FUTURE_MARKER_77" not in excerpts

    # Search Clause §4.2 damaged product replacement within 7 days
    search_42 = client.post(
        "/api/v1/knowledge/search",
        headers=agent_hdr,
        json={"query": "damaged item replacement within 7 days delivery clause 4.2", "top_k": 3},
    )
    assert search_42.status_code == 200
    results = search_42.json()["results"]
    assert len(results) >= 1
    assert results[0]["clause_id"] == "§4.2"
    assert results[0]["untrusted_data"] is True
    assert "7 days" in results[0]["excerpt"]


def test_retrieval_agent_provenance_conflicts_incomplete_and_pii_masking(phase05_env):
    client, sf = phase05_env
    admin_hdr = login_headers(client, username="admin1@quorum.local")
    sup_hdr = login_headers(client, username="supervisor1@quorum.local")
    cust_hdr = login_headers(client, username="priya.nair@example.invalid")

    client.post("/api/v1/knowledge/seed-synthetic-pack", headers=admin_hdr)

    # 1. Complete verified retrieval on flagship #8841
    res_complete = client.post(
        "/api/v1/retrieval/gather",
        headers=sup_hdr,
        json={
            "query": "Damaged ProBook Z15 laptop replacement clause 4.2",
            "order_id": "#8841",
            "intent_category": "damaged_item",
            "identity_verified": True,
            "top_k": 3,
        },
    )
    assert res_complete.status_code == 200, res_complete.text
    out = res_complete.json()
    assert out["evidence_status"] == "COMPLETE"
    assert out["pii_masked"] is False
    sources = {f["source"] for f in out["facts"]}
    assert sources == {"crm", "oms", "billing", "carrier", "ticketing", "knowledge_base"}
    assert all(f["retrieved_at"] and f["provenance"] and f["record_id"] for f in out["facts"])
    assert out["kb_citations"][0]["clause_id"] == "§4.2"

    # 2. Unverified identity forces strict PII masking
    res_unver = client.post(
        "/api/v1/retrieval/gather",
        headers=sup_hdr,
        json={
            "query": "Where is order #8841?",
            "order_id": "#8841",
            "identity_verified": False,
        },
    ).json()
    assert res_unver["pii_masked"] is True
    crm_fact = next(f for f in res_unver["facts"] if f["source"] == "crm")
    assert "email_masked" in crm_fact["data"]
    assert "email" not in crm_fact["data"]

    # 3. Customer cannot retrieve another customer's order
    assert (
        client.post(
            "/api/v1/retrieval/gather",
            headers=cust_hdr,
            json={"query": "check", "customer_id": "CUST-1002"},
        ).status_code
        == 403
    )

    # 4. Missing evidence returns INCOMPLETE state and NEVER fabricates facts
    res_missing = client.post(
        "/api/v1/retrieval/gather",
        headers=sup_hdr,
        json={
            "query": "Replacement for missing order",
            "order_id": "#999999",
            "identity_verified": True,
        },
    )
    assert res_missing.status_code == 200
    miss_out = res_missing.json()
    assert miss_out["evidence_status"] == "INCOMPLETE"
    assert "oms:order:#999999" in miss_out["missing_evidence"]
    assert not any(f["source"] == "oms" for f in miss_out["facts"])

    # 5. Material contradiction between OMS and Billing surfaced explicitly as CONFLICTING
    with sf() as s:
        inv = s.query(SandboxBillingInvoice).filter(SandboxBillingInvoice.order_id == "#8841").first()
        assert inv is not None
        inv.amount_minor = 100000  # INR 1,000 vs OMS INR 54,990
        s.commit()

    res_conflict = client.post(
        "/api/v1/retrieval/gather",
        headers=sup_hdr,
        json={
            "query": "Check order #8841 refund discrepancy",
            "order_id": "#8841",
            "identity_verified": True,
        },
    )
    assert res_conflict.status_code == 200
    conf_out = res_conflict.json()
    assert conf_out["evidence_status"] == "CONFLICTING"
    assert len(conf_out["conflicts"]) >= 1
    assert conf_out["conflicts"][0]["field"] == "order_amount_minor"
