from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import text

from app.config import settings
from app.rag.tfidf import compute_bm25_scores, tfidf_cosine_scores, tokenize

EMBEDDING_DIMS = 64


def compute_dense_vector(text_input: str, dims: int = EMBEDDING_DIMS) -> list[float]:
    """Deterministic lightweight hashed-projection embedding for pgvector & local dense scoring."""
    vec = [0.0] * dims
    tokens = tokenize(text_input)
    features = list(tokens)
    for tok in tokens:
        if len(tok) >= 4:
            features.extend(tok[i : i + 3] for i in range(len(tok) - 2))
    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "big") % dims
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [round(v / norm, 6) for v in vec]
    return vec


def _vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in vec) + "]"


@dataclass
class KBPassage:
    passage_id: str
    clause_id: str
    source_file: str
    title: str
    content: str
    tokens: list[str]


class HybridKBRetriever:
    """Combines BM25 lexical matching + TF-IDF cosine similarity + phrase rerank, returning citable clause IDs."""

    def __init__(self, kb_dir: str | Path | None = None) -> None:
        self.kb_dir = Path(kb_dir or settings.quorum_kb_dir)
        self.passages: list[KBPassage] = []
        self._load_passages()
        self.corpus_texts = [f"{p.title}\n{p.content}" for p in self.passages]
        self.corpus_tokens = [p.tokens for p in self.passages]
        self._pgvector_ready = False
        self._sync_pgvector_index()

    def _sync_pgvector_index(self) -> None:
        if not settings.quorum_database_url.startswith("postgresql") or not self.passages:
            return
        try:
            from app.db.session import engine

            with engine.begin() as conn:
                conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
                conn.execute(
                    text(
                        f"CREATE TABLE IF NOT EXISTS kb_passage_vectors ("
                        f"passage_id TEXT PRIMARY KEY, "
                        f"clause_id TEXT NOT NULL, "
                        f"embedding VECTOR({EMBEDDING_DIMS}) NOT NULL)"
                    )
                )
                for p in self.passages:
                    vec = compute_dense_vector(f"{p.title}\n{p.content}")
                    conn.execute(
                        text(
                            "INSERT INTO kb_passage_vectors (passage_id, clause_id, embedding) "
                            "VALUES (:pid, :cid, CAST(:emb AS vector)) "
                            "ON CONFLICT (passage_id) DO UPDATE SET "
                            "clause_id = EXCLUDED.clause_id, embedding = EXCLUDED.embedding"
                        ),
                        {"pid": p.passage_id, "cid": p.clause_id, "emb": _vector_literal(vec)},
                    )
            self._pgvector_ready = True
        except Exception:
            self._pgvector_ready = False

    def _pgvector_scores(self, query: str) -> dict[str, float]:
        if not self._pgvector_ready:
            return {}
        try:
            from app.db.session import engine

            q_vec = _vector_literal(compute_dense_vector(query))
            with engine.connect() as conn:
                rows = conn.execute(
                    text(
                        "SELECT passage_id, GREATEST(0.0, 1.0 - (embedding <=> CAST(:qvec AS vector))) AS sim "
                        "FROM kb_passage_vectors"
                    ),
                    {"qvec": q_vec},
                ).fetchall()
            return {str(r[0]): float(r[1]) for r in rows}
        except Exception:
            return {}

    def _load_passages(self) -> None:
        if not self.kb_dir.exists():
            return
        for md_file in sorted(self.kb_dir.glob("*.md")):
            text = md_file.read_text(encoding="utf-8")
            sections = re.split(r"(?m)^##\s+", text)
            for idx, sec in enumerate(sections):
                sec = sec.strip()
                if not sec or sec.startswith("# "):
                    continue
                lines = sec.splitlines()
                title = lines[0].strip()
                body = "\n".join(lines[1:]).strip()
                clause_match = re.search(r"`([^`]+)`|^(FAQ-\d+|PROD-[A-Z0-9-]+)", title)
                clause_id = clause_match.group(1) or clause_match.group(2) if clause_match else f"{md_file.stem}-{idx}"
                passage_id = f"{md_file.stem}:{idx}"
                tokens = tokenize(f"{title} {body}")
                self.passages.append(
                    KBPassage(
                        passage_id=passage_id,
                        clause_id=clause_id,
                        source_file=md_file.name,
                        title=title,
                        content=body,
                        tokens=tokens,
                    )
                )

    def search(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        if not self.passages:
            return []

        q_tokens = tokenize(query)
        bm25_raw = compute_bm25_scores(self.corpus_tokens, q_tokens)
        bm25_max = max(bm25_raw) if bm25_raw else 0.0
        bm25_norm = [s / bm25_max if bm25_max > 0 else 0.0 for s in bm25_raw]

        vec_scores = tfidf_cosine_scores(query, self.corpus_texts)
        pg_scores = self._pgvector_scores(query)

        reranked: list[tuple[float, KBPassage]] = []
        q_lower = query.lower()
        for b_s, v_s, passage in zip(bm25_norm, vec_scores, self.passages, strict=True):
            if pg_scores:
                pg_s = pg_scores.get(passage.passage_id, 0.0)
                combined = 0.45 * b_s + 0.35 * v_s + 0.20 * pg_s
            else:
                combined = 0.55 * b_s + 0.45 * v_s
            boost = 0.0
            if passage.clause_id.lower() in q_lower:
                boost += 0.25
            for kw in ("refund", "damaged", "cracked", "laptop", "address", "otp", "lost", "usb-c", "monitor", "headphones"):
                if kw in q_lower and kw in passage.content.lower():
                    boost += 0.06
            reranked.append((float(combined + boost), passage))

        reranked.sort(key=lambda x: x[0], reverse=True)
        return [
            {
                "passage_id": p.passage_id,
                "clause_id": p.clause_id,
                "source_file": p.source_file,
                "title": p.title,
                "content": p.content,
                "score": round(s, 4),
            }
            for s, p in reranked[:top_k]
        ]


_retriever_singleton: HybridKBRetriever | None = None


def get_kb_retriever() -> HybridKBRetriever:
    global _retriever_singleton
    if _retriever_singleton is None:
        _retriever_singleton = HybridKBRetriever()
    return _retriever_singleton
