from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from rapidfuzz import fuzz
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Customer, Ticket
from app.services.chaos import chaos_board


ORDER_ID_RE = re.compile(r"(?:#|order\s*(?:id|no\.?|number)?\s*[:#]?\s*)(\d{3,8})\b", re.I)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(r"\+?\d{1,3}[-\s]?\d{5}[-\s]?\d{5}|\b\d{10}\b")
SKU_RE = re.compile(r"\b([A-Z]{3}-[A-Z0-9]{2,6}-[A-Z0-9]{2,6})\b")


def compute_text_similarity(text_a: str, text_b: str) -> float:
    a = (text_a or "").strip()
    b = (text_b or "").strip()
    if not a or not b:
        return 0.0
    if a.lower() == b.lower():
        return 1.0
    try:
        vec = TfidfVectorizer(ngram_range=(1, 2), stop_words="english")
        mat = vec.fit_transform([a, b])
        cos = float(cosine_similarity(mat[0:1], mat[1:2])[0][0])
    except Exception:
        cos = 0.0
    fuzzy = fuzz.token_set_ratio(a, b) / 100.0
    return round(max(cos, 0.45 * cos + 0.55 * fuzzy), 4)


def extract_entities(
    *,
    message: str,
    subject: str,
    explicit_order_id: str | None = None,
    sender_email: str | None = None,
    sender_phone: str | None = None,
) -> dict[str, Any]:
    combined = f"{subject} {message}"
    order_id = explicit_order_id
    if not order_id:
        m = ORDER_ID_RE.search(combined)
        if m:
            order_id = f"#{m.group(1)}"
    elif not order_id.startswith("#"):
        order_id = f"#{order_id.lstrip('#')}"

    if chaos_board.get_flags().get("missing_order_id"):
        order_id = None

    email = sender_email
    if not email:
        em = EMAIL_RE.search(combined)
        if em:
            email = em.group(0).lower()

    phone = sender_phone
    if not phone:
        pm = PHONE_RE.search(combined)
        if pm:
            phone = pm.group(0)

    sku_m = SKU_RE.search(combined)
    sku = sku_m.group(1) if sku_m else None

    return {
        "order_id": order_id,
        "email": email.lower().strip() if email else None,
        "phone": phone.strip() if phone else None,
        "sku": sku,
    }


def resolve_customer_identity_hint(db: Session, *, email: str | None, phone: str | None) -> str | None:
    if email:
        c = db.query(Customer).filter(Customer.email == email.lower().strip()).first()
        if c:
            return c.customer_id
    if phone:
        c = db.query(Customer).filter(Customer.phone == phone.strip()).first()
        if c:
            return c.customer_id
    return None


def find_duplicate_candidate(
    db: Session,
    *,
    current_ticket_id: str,
    customer_id: str | None,
    sender_email: str | None,
    sender_phone: str | None,
    order_id: str | None,
    intent_category: str | None,
    raw_text: str,
) -> dict[str, Any]:
    """
    Cross-channel duplicate detection (Section 12.3):
    - Candidate cases: open cases of the same customer identity in the last 48h (configurable)
    - Merge into master ticket when order_id matches OR embedding/text similarity >= 0.85 AND intent matches
    - Weaker matches linked as related (not merged)
    - Never merge across different customers
    """
    cutoff = datetime.now(timezone.utc) - timedelta(hours=settings.quorum_duplicate_window_hours)
    open_tickets = (
        db.query(Ticket)
        .filter(
            Ticket.ticket_id != current_ticket_id,
            Ticket.master_ticket_id.is_(None),
            Ticket.status.notin_(["RESOLVED", "ESCALATED"]),
        )
        .order_by(Ticket.created_at.asc())
        .all()
    )

    sim_threshold = float(settings.quorum_duplicate_similarity_threshold)
    weak_matches: list[str] = []

    for cand in open_tickets:
        created = cand.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if created < cutoff:
            continue

        same_customer = False
        if customer_id and cand.customer_id and customer_id == cand.customer_id:
            same_customer = True
        elif sender_email and cand.sender_email and sender_email.lower() == cand.sender_email.lower():
            same_customer = True
        elif sender_phone and cand.sender_phone and sender_phone.strip() == cand.sender_phone.strip():
            same_customer = True

        # Never merge across different customers
        if not same_customer:
            continue

        cand_text = " ".join(m.get("text", "") for m in (cand.messages or []))
        sim = compute_text_similarity(raw_text, cand_text)

        # Rule 1: Exact Order ID match for same customer
        if order_id and cand.order_id and order_id == cand.order_id:
            return {
                "action": "merge",
                "master_ticket_id": cand.ticket_id,
                "match_type": "exact_order_id",
                "similarity": max(sim, 0.95),
                "related_ticket_ids": weak_matches,
            }

        # Rule 2: Similarity >= 0.85 AND matching intent category
        if sim >= sim_threshold and intent_category and cand.intent_category == intent_category:
            return {
                "action": "merge",
                "master_ticket_id": cand.ticket_id,
                "match_type": "semantic_intent",
                "similarity": sim,
                "related_ticket_ids": weak_matches,
            }

        # Rule 3: Weaker match -> link as related, do not merge
        if sim >= 0.45 or (order_id and cand.order_id and order_id != cand.order_id):
            weak_matches.append(cand.ticket_id)

    return {
        "action": "related_only" if weak_matches else "none",
        "master_ticket_id": None,
        "match_type": "related" if weak_matches else "none",
        "similarity": 0.0,
        "related_ticket_ids": weak_matches,
    }
