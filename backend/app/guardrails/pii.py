from __future__ import annotations

import re
from typing import Any

# Presidio-aligned PII recognizers + DPDP minimal-retention masking utilities.
EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]+)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
PHONE_RE = re.compile(r"(\+?\d{1,3}[-\s]?)?(\d{5}[-\s]?\d{5}|\d{3}[-\s]?\d{3}[-\s]?\d{4})")
CARD_LAST4_RE = re.compile(r"\b(?:card|ending|last\s*4|acct|account)\s*(?:no\.?|#|:)?\s*(\d{4})\b", re.IGNORECASE)
AADHAAR_OR_PAN_RE = re.compile(r"\b([A-Z]{5}\d{4}[A-Z]|\d{4}\s\d{4}\s\d{4})\b")


def mask_email(email: str | None) -> str:
    if not email or "@" not in email:
        return "[REDACTED_EMAIL]"
    local, domain = email.split("@", 1)
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f"{prefix}***@{domain}"


def mask_phone(phone: str | None) -> str:
    if not phone:
        return "[REDACTED_PHONE]"
    digits = re.sub(r"\D", "", phone)
    if len(digits) < 4:
        return "****"
    return f"{'*' * (len(digits) - 4)}{digits[-4:]}"


def mask_address(address: str | None) -> str:
    if not address:
        return "[REDACTED_ADDRESS]"
    parts = [p.strip() for p in address.split(",")]
    if len(parts) >= 2:
        return f"[REDACTED STREET], {parts[-1]}"
    return "[REDACTED_ADDRESS]"


def redact_pii_text(text: str) -> str:
    """Redact PII from text before sending to external LLM prompts or logs."""
    if not text:
        return text
    redacted = EMAIL_RE.sub(lambda m: mask_email(m.group(0)), text)
    redacted = PHONE_RE.sub(lambda m: mask_phone(m.group(0)), redacted)
    redacted = AADHAAR_OR_PAN_RE.sub("[REDACTED_GOV_ID]", redacted)
    return redacted


def redact_customer_dict(customer: dict[str, Any], identity_verified: bool) -> dict[str, Any]:
    """Return customer facts safe for the verification level."""
    if identity_verified:
        return dict(customer)
    return {
        "customer_id": customer.get("customer_id"),
        "name": customer.get("name", "").split(" ")[0] + " ***" if customer.get("name") else "[REDACTED]",
        "email": mask_email(customer.get("email")),
        "phone": mask_phone(customer.get("phone")),
        "address": mask_address(customer.get("address")),
        "payment_last4": "****",
        "tier": customer.get("tier", "standard"),
        "pii_masked": True,
    }
