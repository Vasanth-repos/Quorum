from __future__ import annotations

import math
import re
from collections import Counter

STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "is", "are", "was", "were", "be", "to", "of",
    "in", "on", "for", "with", "at", "by", "from", "my", "me", "i", "you", "your",
    "it", "this", "that", "as", "if", "not", "can", "please", "have", "has", "had",
})

TOKEN_RE = re.compile(r"[a-z0-9_]+")


def tokenize(text: str, *, drop_stopwords: bool = False) -> list[str]:
    tokens = TOKEN_RE.findall((text or "").lower())
    if drop_stopwords:
        return [t for t in tokens if t not in STOPWORDS]
    return tokens


def ngrams_1_2(text: str) -> list[str]:
    unigrams = tokenize(text, drop_stopwords=True)
    bigrams = [f"{unigrams[i]}_{unigrams[i + 1]}" for i in range(len(unigrams) - 1)]
    return unigrams + bigrams


def compute_bm25_scores(corpus_tokens: list[list[str]], query_tokens: list[str], k1: float = 1.5, b: float = 0.75) -> list[float]:
    n_docs = len(corpus_tokens)
    if n_docs == 0:
        return []
    avgdl = sum(len(doc) for doc in corpus_tokens) / n_docs or 1.0

    df: Counter[str] = Counter()
    doc_tfs: list[Counter[str]] = []
    for doc in corpus_tokens:
        c = Counter(doc)
        doc_tfs.append(c)
        for term in c:
            df[term] += 1

    scores: list[float] = []
    for doc, tf_map in zip(corpus_tokens, doc_tfs, strict=True):
        dl = len(doc)
        score = 0.0
        for q in query_tokens:
            tf = tf_map.get(q, 0)
            if tf == 0:
                continue
            n_q = df.get(q, 0)
            idf = math.log((n_docs - n_q + 0.5) / (n_q + 0.5) + 1.0)
            denom = tf + k1 * (1.0 - b + b * dl / avgdl)
            score += idf * (tf * (k1 + 1.0)) / denom
        scores.append(score)
    return scores


def tfidf_cosine_scores(query: str, documents: list[str]) -> list[float]:
    if not documents:
        return []
    all_texts = [query] + documents
    docs_terms = [ngrams_1_2(t) for t in all_texts]
    n_all = len(docs_terms)

    df: Counter[str] = Counter()
    for terms in docs_terms:
        for term in set(terms):
            df[term] += 1

    def vec_for(terms: list[str]) -> dict[str, float]:
        tf = Counter(terms)
        vec: dict[str, float] = {}
        for term, count in tf.items():
            idf = math.log((1.0 + n_all) / (1.0 + df[term])) + 1.0
            vec[term] = count * idf
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        return {k: v / norm for k, v in vec.items()}

    q_vec = vec_for(docs_terms[0])
    out: list[float] = []
    for terms in docs_terms[1:]:
        d_vec = vec_for(terms)
        sim = sum(q_vec[k] * d_vec[k] for k in q_vec if k in d_vec)
        out.append(float(sim))
    return out
