from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from sqlalchemy.orm import Session

from app.db.models import ApprovalToken


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def mint_approval_token(
    db: Session,
    *,
    approval_id: str,
    case_id: str,
    action: str,
    amount: float,
    approver: str,
    ttl_minutes: int = 120,
) -> str:
    """Mint a single-use approval token bound to (case_id, action, amount)."""
    raw = f"qrm_tok_{secrets.token_urlsafe(24)}"
    token_id = f"TOK-{secrets.token_hex(6).upper()}"
    now = datetime.now(timezone.utc)
    rec = ApprovalToken(
        token_id=token_id,
        token_hash=_hash_token(raw),
        approval_id=approval_id,
        case_id=case_id,
        action=action,
        amount=round(float(amount), 2),
        approver=approver,
        used=False,
        created_at=now,
        expires_at=now + timedelta(minutes=ttl_minutes),
    )
    db.add(rec)
    db.flush()
    return raw


def verify_and_consume_approval_token(
    db: Session,
    *,
    raw_token: str | None,
    case_id: str,
    action: str,
    amount: float,
) -> tuple[bool, str, dict[str, object] | None]:
    """Enforce single-use, bound approval tokens in the tool gateway layer."""
    if not raw_token:
        return False, "Missing T2 approval token; consequential action blocked in tool layer.", None

    token_hash = _hash_token(raw_token)
    rec = db.query(ApprovalToken).filter(ApprovalToken.token_hash == token_hash).first()
    if not rec:
        return False, "Invalid approval token.", None
    if rec.used:
        return False, f"Approval token {rec.token_id} has already been used (single-use enforcement).", None

    now = datetime.now(timezone.utc)
    expires_at = rec.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < now:
        return False, f"Approval token {rec.token_id} has expired.", None

    if rec.case_id != case_id:
        return False, f"Token bound to case {rec.case_id}, not {case_id}.", None
    if rec.action != action:
        return False, f"Token bound to action '{rec.action}', not '{action}'.", None
    if abs(float(rec.amount) - round(float(amount), 2)) > 0.01:
        return False, f"Token bound to amount ₹{rec.amount}, not ₹{amount}.", None

    rec.used = True
    rec.used_at = now
    db.flush()
    return True, "Token verified and consumed.", {
        "token_id": rec.token_id,
        "approval_id": rec.approval_id,
        "approver": rec.approver,
        "used_at": now.isoformat(),
    }
