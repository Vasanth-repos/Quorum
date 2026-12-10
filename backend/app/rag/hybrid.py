from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from rank_bm25 import BM25Okapi
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app.config import settings


@dataclass
class KBPassage:
    passage_id: str
    clause_id: str
    source_file: str
    title: str
    content: str
    tokens: list[str]


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9_]+", text.lower())


class HybridKBRetriever:
    """Combines BM25 lexical matching + vector cosine similarity + phrase rerank, returning citable clause IDs."""

    def __init__(self, kb_dir: str | Path | None = None) -> None:
        self.kb_dir = Path(kb_dir or settings.quorum_kb_dir)
        self.passages: list[KBPassage] = []
        self._load_passages()

        corpus_texts = [f"{p.title}\n{p.content}" for p in self.passages]
        self.bm25 = BM25Okapi([p.tokens for p in self.passages]) if self.passages else None
        self.vectorizer = TfidfVectorizer(ngram_range=(1, 2), stop_words="english")
        self.tfidf_matrix = self.vectorizer.fit_transform(corpus_texts) if corpus_texts else None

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
                tokens = _tokenize(f"{title} {body}")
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
        if not self.passages or self.bm25 is None or self.tfidf_matrix is None:
            return []

        q_tokens = _tokenize(query)
        bm25_scores = np.array(self.bm25.get_scores(q_tokens), dtype=float)
        if bm25_scores.max() > 0:
            bm25_scores = bm25_scores / bm25_scores.max()

        q_vec = self.vectorizer.transform([query])
        vec_scores = cosine_similarity(q_vec, self.tfidf_matrix).flatten()

        # Hybrid score + exact keyword rerank boost
        combined = 0.55 * bm25_scores + 0.45 * vec_scores
        reranked: list[tuple[float, KBPassage]] = []
        q_lower = query.lower()
        for score, passage in zip(combined, self.passages, strict=True):
            boost = 0.0
            if passage.clause_id.lower() in q_lower:
                boost += 0.25
            for kw in ("refund", "damaged", "cracked", "laptop", "address", "otp", "lost", "usb-c", "monitor", "headphones"):
                if kw in q_lower and kw in passage.content.lower():
                    boost += 0.06
            reranked.append((float(score + boost), passage))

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
