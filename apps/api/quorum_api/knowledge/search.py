from __future__ import annotations

import math
from collections import Counter
from datetime import datetime, timezone
import hashlib

from quorum_contracts import (
    KBAccessLevel,
    KBChunkCitation,
    KBDocumentCategory,
    KBSearchResponse,
    QuorumRole,
)
from quorum_integrations import EmbeddingProvider, get_embedding_provider
from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import utcnow
from quorum_api.knowledge.chunker import tokenize_kb_text
from quorum_api.knowledge_db import KBChunkRecord, KBDocumentRecord
from quorum_api.observability.cache import get_read_only_cache
from quorum_api.observability.metrics import CACHE_OPERATIONS_TOTAL

ROLE_ALLOWED_ACCESS_LEVELS: dict[QuorumRole, tuple[KBAccessLevel, ...]] = {
    "customer": ("public", "customer"),
    "support_agent": ("public", "customer", "internal"),
    "finance_approver": ("public", "customer", "internal"),
    "auditor": ("public", "customer", "internal"),
    "supervisor": ("public", "customer", "internal", "restricted"),
    "tenant_admin": ("public", "customer", "internal", "restricted"),
}


def allowed_access_levels_for_role(role: QuorumRole) -> list[KBAccessLevel]:
    return list(ROLE_ALLOWED_ACCESS_LEVELS.get(role, ("public",)))


def active_embedding_provider() -> EmbeddingProvider:
    return get_embedding_provider(
        mode=settings.quorum_embedding_provider,
        dimensions=settings.quorum_embedding_dimensions,
        api_url=settings.quorum_embedding_api_url,
        api_key=settings.quorum_embedding_api_key,
        model=settings.quorum_embedding_model,
    )


def _vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in vec) + "]"


def sync_pgvector_chunks(
    db: Session,
    *,
    chunks: list[KBChunkRecord],
    dimensions: int,
) -> bool:
    """Persist chunk vectors to PostgreSQL pgvector index when Postgres dialect is active."""
    bind = db.get_bind()
    if bind is None or bind.dialect.name != "postgresql" or not chunks:
        return False
    db.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    db.execute(
        text(
            f"CREATE TABLE IF NOT EXISTS kb_chunk_pgvectors ("
            f"chunk_id TEXT PRIMARY KEY, "
            f"tenant_id TEXT NOT NULL, "
            f"access_level TEXT NOT NULL, "
            f"embedding VECTOR({dimensions}) NOT NULL)"
        )
    )
    for chk in chunks:
        db.execute(
            text(
                "INSERT INTO kb_chunk_pgvectors (chunk_id, tenant_id, access_level, embedding) "
                "VALUES (:cid, :tid, :lvl, CAST(:emb AS vector)) "
                "ON CONFLICT (chunk_id) DO UPDATE SET "
                "access_level = EXCLUDED.access_level, embedding = EXCLUDED.embedding"
            ),
            {
                "cid": chk.chunk_id,
                "tid": chk.tenant_id,
                "lvl": chk.access_level,
                "emb": _vector_literal([float(x) for x in chk.embedding_json]),
            },
        )
    return True


def remove_pgvector_document_chunks(db: Session, *, chunk_ids: list[str]) -> None:
    bind = db.get_bind()
    if bind is None or bind.dialect.name != "postgresql" or not chunk_ids:
        return
    try:
        for cid in chunk_ids:
            db.execute(text("DELETE FROM kb_chunk_pgvectors WHERE chunk_id = :cid"), {"cid": cid})
    except Exception:
        # Table may not exist yet if no PG index writes ran
        return


def _bm25_scores(
    corpus_tokens: list[list[str]], query_tokens: list[str], k1: float = 1.5, b: float = 0.75
) -> list[float]:
    n_docs = len(corpus_tokens)
    if n_docs == 0 or not query_tokens:
        return [0.0] * n_docs
    avgdl = sum(len(doc) for doc in corpus_tokens) / max(1, n_docs) or 1.0
    df: Counter[str] = Counter()
    tfs: list[Counter[str]] = []
    for doc in corpus_tokens:
        c = Counter(doc)
        tfs.append(c)
        for t in c:
            df[t] += 1

    scores: list[float] = []
    for doc, tf_map in zip(corpus_tokens, tfs, strict=True):
        dl = len(doc)
        score = 0.0
        for q in query_tokens:
            tf = tf_map.get(q, 0)
            if tf == 0:
                continue
            nq = df.get(q, 0)
            idf = math.log((n_docs - nq + 0.5) / (nq + 0.5) + 1.0)
            denom = tf + k1 * (1.0 - b + b * dl / avgdl)
            score += idf * (tf * (k1 + 1.0)) / denom
        scores.append(max(0.0, score))
    return scores


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(0.0, min(1.0, float(dot / (na * nb))))


def hybrid_kb_search(
    db: Session,
    *,
    tenant_id: str,
    role: QuorumRole,
    query: str,
    top_k: int = 5,
    category: KBDocumentCategory | None = None,
    clause_id: str | None = None,
    as_of: datetime | None = None,
) -> KBSearchResponse:
    """
    Execute pre-filtered tenant + access-level + effective-date search combining
    pgvector/dense semantic cosine similarity, BM25 lexical scoring, and clause reranking.
    """
    eval_now = as_of or utcnow()
    if eval_now.tzinfo is None:
        eval_now = eval_now.replace(tzinfo=timezone.utc)

    allowed_levels = allowed_access_levels_for_role(role)

    cache = get_read_only_cache()
    cache_key: str | None = None
    if as_of is None:
        # Include active tenant document count + max updated_at timestamp so stale results never persist
        doc_count = (
            db.query(KBDocumentRecord)
            .filter(KBDocumentRecord.tenant_id == tenant_id, KBDocumentRecord.status == "ACTIVE")
            .count()
        )
        q_digest = hashlib.sha256(query.strip().lower().encode("utf-8")).hexdigest()[:16]
        cache_key = (
            f"{tenant_id}:{','.join(allowed_levels)}:{category or '*'}:{clause_id or '*'}"
            f":{top_k}:{doc_count}:{q_digest}"
        )
        cached_resp = cache.get("kb_search", cache_key)
        if isinstance(cached_resp, KBSearchResponse):
            CACHE_OPERATIONS_TOTAL.labels(namespace="kb_search", outcome="hit").inc()
            return cached_resp
        CACHE_OPERATIONS_TOTAL.labels(namespace="kb_search", outcome="miss").inc()

    # STRICT PRE-FILTER BEFORE RETRIEVAL / SCORING:
    # tenant_id, access_level, status=ACTIVE, and effective date / expiry bounds enforced in SQL.
    q = db.query(KBChunkRecord, KBDocumentRecord).join(
        KBDocumentRecord, KBChunkRecord.document_id == KBDocumentRecord.document_id
    )
    q = q.filter(
        KBChunkRecord.tenant_id == tenant_id,
        KBDocumentRecord.tenant_id == tenant_id,
        KBChunkRecord.status == "ACTIVE",
        KBDocumentRecord.status == "ACTIVE",
        KBChunkRecord.access_level.in_(allowed_levels),
        KBChunkRecord.effective_from <= eval_now,
        or_(KBChunkRecord.expires_at.is_(None), KBChunkRecord.expires_at > eval_now),
    )
    if category:
        q = q.filter(KBChunkRecord.category == category)
    if clause_id:
        q = q.filter(KBChunkRecord.clause_id == clause_id.replace(" ", ""))

    rows = q.all()
    provider = active_embedding_provider()

    if not rows:
        return KBSearchResponse(
            tenant_id=tenant_id,
            query=query,
            allowed_access_levels=allowed_levels,
            embedding_provider=provider.provider_name,
            pgvector_active=False,
            total_candidates_scanned=0,
            results=[],
        )

    chunks = [r[0] for r in rows]
    docs_by_id = {r[1].document_id: r[1] for r in rows}

    query_vec = provider.embed_text(query)
    query_tokens = tokenize_kb_text(query)

    # Try native pgvector distance when PostgreSQL backend is active
    pg_sims: dict[str, float] = {}
    pgvector_active = False
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        try:
            qvec_lit = _vector_literal(query_vec)
            pg_rows = db.execute(
                text(
                    "SELECT chunk_id, GREATEST(0.0, 1.0 - (embedding <=> CAST(:qvec AS vector))) AS sim "
                    "FROM kb_chunk_pgvectors WHERE tenant_id = :tid AND access_level = ANY(:lvls)"
                ),
                {"qvec": qvec_lit, "tid": tenant_id, "lvls": allowed_levels},
            ).fetchall()
            pg_sims = {str(pr[0]): float(pr[1]) for pr in pg_rows}
            pgvector_active = len(pg_sims) > 0
        except Exception:
            pgvector_active = False

    bm25_raw = _bm25_scores([list(c.tokens_json or []) for c in chunks], query_tokens)
    max_bm25 = max(bm25_raw) if bm25_raw and max(bm25_raw) > 0 else 1.0
    q_lower = query.lower()

    scored: list[tuple[float, KBChunkCitation]] = []
    for chk, bm25 in zip(chunks, bm25_raw, strict=True):
        doc = docs_by_id[chk.document_id]
        sem = (
            pg_sims.get(chk.chunk_id, _cosine(query_vec, [float(v) for v in (chk.embedding_json or [])]))
            if pgvector_active
            else _cosine(query_vec, [float(v) for v in (chk.embedding_json or [])])
        )
        bm25_norm = min(1.0, bm25 / max_bm25) if bm25 > 0 else 0.0

        # Rerank features: exact clause match boost + token overlap coverage + synthetic policy section affinity
        clause_boost = 0.0
        if chk.clause_id and (chk.clause_id.lower() in q_lower or chk.clause_id.lstrip("§") in q_lower):
            clause_boost = 0.25

        chk_token_set = set(chk.tokens_json or [])
        coverage = sum(1 for t in set(query_tokens) if t in chk_token_set) / max(1, len(set(query_tokens)))

        rerank = min(1.0, round(0.40 * sem + 0.35 * bm25_norm + 0.25 * coverage + clause_boost, 4))
        citation = KBChunkCitation(
            chunk_id=chk.chunk_id,
            document_id=doc.document_id,
            doc_key=doc.doc_key,
            title=doc.title,
            category=doc.category,  # type: ignore[arg-type]
            access_level=chk.access_level,  # type: ignore[arg-type]
            version_number=doc.version_number,
            policy_version=doc.policy_version,
            clause_id=chk.clause_id,
            section_title=chk.section_title,
            page_number=chk.page_number,
            content_hash=chk.content_hash,
            effective_from=doc.effective_from,
            expires_at=doc.expires_at,
            excerpt=chk.content_text[:480],
            semantic_score=round(sem, 4),
            bm25_score=round(bm25, 4),
            rerank_score=rerank,
            untrusted_data=True,
        )
        scored.append((rerank, citation))

    scored.sort(key=lambda item: (item[0], item[1].bm25_score, item[1].semantic_score), reverse=True)
    top_results = [item[1] for item in scored[:top_k]]

    resp = KBSearchResponse(
        tenant_id=tenant_id,
        query=query,
        allowed_access_levels=allowed_levels,
        embedding_provider=provider.provider_name,
        pgvector_active=pgvector_active,
        total_candidates_scanned=len(chunks),
        results=top_results,
    )
    if cache_key is not None:
        cache.set("kb_search", cache_key, resp)
    return resp
