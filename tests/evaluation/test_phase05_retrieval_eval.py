from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.orm import sessionmaker

from quorum_api import db as api_db
from quorum_api.config import settings
from quorum_api.knowledge import hybrid_kb_search, seed_synthetic_kb_pack
from quorum_api.security.seed import seed_security_directory

LABELED_RETRIEVAL_EVAL: list[dict[str, object]] = [
    {
        "id": "RET-01",
        "query": "damaged laptop replacement within 7 days of delivery",
        "expected_clause": "§4.2",
    },
    {
        "id": "RET-02",
        "query": "what is the auto replacement threshold below INR 2000 for tier T1",
        "expected_clause": "§4.2",
    },
    {
        "id": "RET-03",
        "query": "lost suspected parcel stalled 72 hours carrier exception Logistics Ops",
        "expected_clause": "§2.3",
    },
    {
        "id": "RET-04",
        "query": "change shipping address while order is packed or placed before dispatch",
        "expected_clause": "§3.1",
    },
    {
        "id": "RET-05",
        "query": "stage refund draft dual distinct approvers above INR 10000",
        "expected_clause": "§5.1",
    },
    {
        "id": "RET-06",
        "query": "account ownership change OTP registered contact three failures",
        "expected_clause": "§6.4",
    },
    {
        "id": "RET-07",
        "query": "hardware fault cracked panel Tier-2 Engineering 12 hour SLA",
        "expected_clause": "§7.2",
    },
    {
        "id": "RET-08",
        "query": "ProBook Z15 battery controller reset BIOS calibration 65W USB-C",
        "expected_clause": "§PM-101",
    },
    {
        "id": "RET-09",
        "query": "when does my refund arrive after staging draft Finance Approver",
        "expected_clause": "§FAQ-201",
    },
]


@pytest.fixture()
def kb_eval_session(tmp_path: Path):
    old_url = settings.quorum_database_url
    db_path = tmp_path / "phase05_eval.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    settings.quorum_database_url = db_url
    alembic_ini = Path(__file__).resolve().parents[2] / "apps" / "api" / "alembic.ini"
    command.upgrade(Config(str(alembic_ini)), "head")
    eng = api_db.create_db_engine(db_url)
    sf = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    with sf() as s:
        seed_security_directory(s)
        seed_synthetic_kb_pack(s, tenant_id="sandbox-default")
    try:
        yield sf
    finally:
        eng.dispose()
        settings.quorum_database_url = old_url


def test_labeled_retrieval_quality_precision_and_mrr(kb_eval_session):
    hits_at_3 = 0
    reciprocal_ranks: list[float] = []

    with kb_eval_session() as db:
        for case in LABELED_RETRIEVAL_EVAL:
            resp = hybrid_kb_search(
                db,
                tenant_id="sandbox-default",
                role="support_agent",
                query=str(case["query"]),
                top_k=3,
            )
            clauses = [c.clause_id for c in resp.results]
            expected = str(case["expected_clause"])
            assert all(c.untrusted_data is True for c in resp.results)
            if expected in clauses:
                hits_at_3 += 1
                rank = clauses.index(expected) + 1
                reciprocal_ranks.append(1.0 / rank)
            else:
                reciprocal_ranks.append(0.0)

    recall_at_3 = hits_at_3 / len(LABELED_RETRIEVAL_EVAL)
    mrr = sum(reciprocal_ranks) / len(LABELED_RETRIEVAL_EVAL)
    assert recall_at_3 >= 0.85, f"Recall@3 {recall_at_3:.2%} < 85%"
    assert mrr >= 0.75, f"MRR {mrr:.2f} < 0.75"
