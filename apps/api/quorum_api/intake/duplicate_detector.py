from __future__ import annotations

import math
import re
from collections import Counter
from datetime import timedelta

from quorum_contracts.intake import DuplicateAction, DuplicateEvaluationResult
from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import utcnow
from quorum_api.intake_db import InboundMessageRecord, IntakeTicketRecord

STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "is",
        "are",
        "was",
        "were",
        "be",
        "to",
        "of",
        "in",
        "on",
        "for",
        "with",
        "at",
        "by",
        "from",
        "my",
        "me",
        "i",
        "you",
        "your",
        "it",
        "this",
        "that",
        "as",
        "if",
        "not",
        "can",
        "please",
        "have",
        "has",
        "had",
    }
)
TOKEN_RE = re.compile(r"[a-z0-9_]+")


def _ngrams_1_2(text: str) -> list[str]:
    tokens = [t for t in TOKEN_RE.findall((text or "").lower()) if t not in STOPWORDS]
    bigrams = [f"{tokens[i]}_{tokens[i + 1]}" for i in range(len(tokens) - 1)]
    return tokens + bigrams


def _tfidf_cosine_pair(text_a: str, text_b: str) -> float:
    docs = [_ngrams_1_2(text_a), _ngrams_1_2(text_b)]
    if not docs[0] or not docs[1]:
        return 0.0
    df: Counter[str] = Counter()
    for terms in docs:
        for term in set(terms):
            df[term] += 1

    vecs: list[dict[str, float]] = []
    for terms in docs:
        tf = Counter(terms)
        vec = {t: cnt * (math.log(3.0 / (1.0 + df[t])) + 1.0) for t, cnt in tf.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        vecs.append({k: v / norm for k, v in vec.items()})

    return float(sum(vecs[0][k] * vecs[1][k] for k in vecs[0] if k in vecs[1]))


def compute_issue_similarity(text_a: str, text_b: str) -> float:
    """Combine semantic TF-IDF cosine similarity with RapidFuzz token-set similarity."""
    a = (text_a or "").strip()
    b = (text_b or "").strip()
    if not a or not b:
        return 0.0
    if a.lower() == b.lower():
        return 1.0
    cos = _tfidf_cosine_pair(a, b)
    fuzzy = fuzz.token_set_ratio(a, b) / 100.0
    return round(min(1.0, max(cos, 0.35 * cos + 0.65 * fuzzy)), 4)


def _as_utc(dt):
    if dt.tzinfo is None:
        from datetime import timezone

        return dt.replace(tzinfo=timezone.utc)
    return dt


def evaluate_duplicate_candidate(
    db: Session,
    *,
    tenant_id: str,
    current_ticket_id: str,
    verified_customer_id: str | None,
    order_id: str | None,
    primary_intent: str,
    normalized_text: str,
    window_hours: int | None = None,
) -> DuplicateEvaluationResult:
    """
    Evaluate cross-channel duplicate tickets inside a 48-hour candidate window.

    Safety Invariant:
    Never merge solely on text similarity across different or unverified customers.
    """
    effective_window = window_hours if window_hours is not None else settings.quorum_duplicate_window_hours
    cutoff = utcnow() - timedelta(hours=effective_window)
    auto_threshold = float(settings.quorum_duplicate_auto_merge_threshold)
    review_threshold = float(settings.quorum_duplicate_review_threshold)

    open_masters = (
        db.query(IntakeTicketRecord)
        .filter(
            IntakeTicketRecord.tenant_id == tenant_id,
            IntakeTicketRecord.ticket_id != current_ticket_id,
            IntakeTicketRecord.master_ticket_id.is_(None),
            IntakeTicketRecord.status.notin_(["RESOLVED"]),
        )
        .order_by(IntakeTicketRecord.created_at.asc())
        .all()
    )

    best_uncertain: DuplicateEvaluationResult | None = None

    for cand in open_masters:
        if _as_utc(cand.created_at) < cutoff:
            continue

        # Enforce hard customer boundary: never merge different verified customers.
        if verified_customer_id and cand.customer_id and verified_customer_id != cand.customer_id:
            continue

        same_verified_customer = bool(
            verified_customer_id and cand.customer_id and verified_customer_id == cand.customer_id
        )

        # If neither customer identity nor verified match exists, text similarity MUST NOT merge.
        cand_msgs = (
            db.query(InboundMessageRecord)
            .filter(
                InboundMessageRecord.tenant_id == tenant_id,
                InboundMessageRecord.ticket_id == cand.ticket_id,
            )
            .order_by(InboundMessageRecord.received_at.asc())
            .all()
        )
        cand_corpus = f"{cand.subject} " + " ".join(m.redacted_text for m in cand_msgs)
        similarity = compute_issue_similarity(normalized_text, cand_corpus)

        same_order = bool(order_id and cand.order_id and order_id == cand.order_id)

        if same_verified_customer and same_order:
            return DuplicateEvaluationResult(
                action="AUTO_MERGE",
                master_ticket_id=cand.ticket_id,
                similarity_score=similarity,
                same_verified_customer=True,
                matched_order_id=order_id,
                reason=f"Verified customer {verified_customer_id} reported the same order {order_id} within {effective_window}h.",
            )

        # If one has a distinct non-null order_id that differs, never auto-merge as duplicate
        if order_id and cand.order_id and order_id != cand.order_id:
            continue

        if same_verified_customer:
            intents_compatible = (
                primary_intent == cand.primary_intent
                or primary_intent in (cand.secondary_intents_json or [])
                or cand.primary_intent == "unknown"
            )
            if similarity >= auto_threshold and intents_compatible:
                return DuplicateEvaluationResult(
                    action="AUTO_MERGE",
                    master_ticket_id=cand.ticket_id,
                    similarity_score=similarity,
                    same_verified_customer=True,
                    matched_order_id=order_id if same_order else None,
                    reason=f"Verified customer {verified_customer_id} high similarity ({similarity:.2f}) & intent match within {effective_window}h.",
                )
            if similarity >= review_threshold:
                action: DuplicateAction = "UNCERTAIN_REVIEW"
                candidate_res = DuplicateEvaluationResult(
                    action=action,
                    master_ticket_id=cand.ticket_id,
                    similarity_score=similarity,
                    same_verified_customer=True,
                    matched_order_id=None,
                    reason=(
                        f"Uncertain duplicate candidate for verified customer {verified_customer_id}: "
                        f"similarity={similarity:.2f}, intents=({primary_intent}, {cand.primary_intent})."
                    ),
                )
                if best_uncertain is None or similarity > best_uncertain.similarity_score:
                    best_uncertain = candidate_res
        elif same_order and not verified_customer_id:
            # Unverified sender claims an already-active order_id: hold for human review, never auto-merge
            candidate_res = DuplicateEvaluationResult(
                action="UNCERTAIN_REVIEW",
                master_ticket_id=cand.ticket_id,
                similarity_score=similarity,
                same_verified_customer=False,
                matched_order_id=order_id,
                reason=f"Unverified sender referenced open order {order_id}; requires human review.",
            )
            if best_uncertain is None:
                best_uncertain = candidate_res

    if best_uncertain is not None:
        return best_uncertain

    return DuplicateEvaluationResult(
        action="NONE",
        master_ticket_id=None,
        similarity_score=0.0,
        same_verified_customer=False,
        matched_order_id=None,
        reason="No matching duplicate ticket within customer and 48h window boundaries.",
    )
