from __future__ import annotations

import hashlib
import re
import unicodedata

from quorum_contracts.intake import (
    CanonicalInboundMessage,
    IntakeAgentOutput,
    IntakeExtractedEntities,
)
from sqlalchemy.orm import Session

from quorum_api.sandbox_db import SandboxCRMCustomer
from quorum_api.security.pii import redact_pii_text

ORDER_ID_RE = re.compile(r"(?:#|order\s*(?:id|no\.?|number)?\s*[:#]?\s*)(\d{3,8})\b", re.I)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(r"\+?\d{1,3}[-\s]?\d{4,5}[-\s]?\d{4,6}|\b\d{10}\b")
SKU_RE = re.compile(r"\b([A-Z]{3}-[A-Z0-9]{2,6}-[A-Z0-9]{2,6})\b")
TRACKING_RE = re.compile(r"\b(TRK-[A-Z0-9-]{4,24})\b", re.I)

ORDER_MENTION_HINT_RE = re.compile(
    r"\b(order|package|shipment|delivery|parcel|laptop|item|refund|replacement|damaged|broken|cracked|missing|late|tracking)\b",
    re.I,
)
ACCOUNT_SENSITIVE_HINT_RE = re.compile(
    r"\b(password|login|locked\s*out|2fa|otp|mfa|reset\s*account|change\s*(?:email|phone)|account\s*access)\b",
    re.I,
)
UNKNOWN_ONLY_HINT_RE = re.compile(
    r"^\s*(hi|hello|hey|help|question|misc|general|test|ping)\b",
    re.I,
)


def normalize_message_text(text: str) -> str:
    """Normalize unicode and strip control characters while keeping message meaning intact."""
    nfkc = unicodedata.normalize("NFKC", text or "")
    cleaned = "".join(ch if (ch >= " " or ch in "\n\t") else " " for ch in nfkc)
    lines = [" ".join(line.split()) for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def hash_sender_ref(sender_ref: str) -> str:
    return hashlib.sha256(sender_ref.strip().lower().encode("utf-8")).hexdigest()


def normalize_order_id(raw: str | None) -> str | None:
    if not raw:
        return None
    stripped = raw.strip()
    digits = stripped.lstrip("#")
    if not digits:
        return None
    if digits.isdigit():
        return f"#{digits}"
    m = ORDER_ID_RE.search(stripped)
    if m:
        return f"#{m.group(1)}"
    return stripped


def run_intake_agent(
    db: Session,
    *,
    message: CanonicalInboundMessage,
    authenticated_customer_id: str | None = None,
    authenticated_role: str | None = None,
    is_otp_verified: bool = False,
) -> IntakeAgentOutput:
    """Agent 1 (Intake): Normalize, extract entities, redact PII, detect missing info & verification need."""
    norm_subject = normalize_message_text(message.subject)
    norm_text = normalize_message_text(message.text)
    redacted_text = redact_pii_text(norm_text)

    combined = f"{norm_subject}\n{norm_text}"

    # Extract order reference (preferring explicit metadata only as untrusted hint unless valid pattern)
    declared_order = message.raw_metadata.get("declared_order_id")
    extracted_order = normalize_order_id(str(declared_order) if declared_order else None)
    if not extracted_order:
        om = ORDER_ID_RE.search(combined)
        if om:
            extracted_order = f"#{om.group(1)}"

    sender_email: str | None = None
    if "@" in message.sender_ref:
        sender_email = message.sender_ref.strip().lower()
    elif isinstance(message.raw_metadata.get("declared_email"), str):
        sender_email = str(message.raw_metadata["declared_email"]).strip().lower()
    else:
        em = EMAIL_RE.search(combined)
        if em:
            sender_email = em.group(0).strip().lower()

    sender_phone: str | None = None
    if isinstance(message.raw_metadata.get("declared_phone"), str):
        sender_phone = str(message.raw_metadata["declared_phone"]).strip()
    elif PHONE_RE.fullmatch(message.sender_ref.strip()):
        sender_phone = message.sender_ref.strip()
    else:
        pm = PHONE_RE.search(combined)
        if pm:
            sender_phone = pm.group(0).strip()

    sku_m = SKU_RE.search(combined)
    tracking_m = TRACKING_RE.search(combined)

    # Match against verified tenant CRM customer directory (read-only lookup)
    crm_customer: SandboxCRMCustomer | None = None
    if authenticated_role == "customer" and authenticated_customer_id:
        crm_customer = (
            db.query(SandboxCRMCustomer)
            .filter(
                SandboxCRMCustomer.tenant_id == message.tenant_id,
                SandboxCRMCustomer.customer_id == authenticated_customer_id,
            )
            .first()
        )
    elif sender_email:
        crm_customer = (
            db.query(SandboxCRMCustomer)
            .filter(
                SandboxCRMCustomer.tenant_id == message.tenant_id,
                SandboxCRMCustomer.email == sender_email,
            )
            .first()
        )
    if crm_customer is None and sender_phone and authenticated_role != "customer":
        crm_customer = (
            db.query(SandboxCRMCustomer)
            .filter(
                SandboxCRMCustomer.tenant_id == message.tenant_id,
                SandboxCRMCustomer.phone == sender_phone,
            )
            .first()
        )

    verified_customer_id: str | None = None
    identity_required = False
    identity_reason: str | None = None

    if authenticated_role == "customer" and authenticated_customer_id:
        # Customer is already authenticated via OIDC/session token; reject sender_ref spoofing.
        if crm_customer and sender_email and sender_email != crm_customer.email.lower():
            identity_required = True
            identity_reason = "Inbound sender email conflicts with authenticated customer CRM record."
        else:
            verified_customer_id = authenticated_customer_id
    elif crm_customer is not None:
        verified_customer_id = crm_customer.customer_id
    else:
        identity_required = True
        identity_reason = "Sender identity could not be matched to a verified tenant CRM record."

    if ACCOUNT_SENSITIVE_HINT_RE.search(combined) and not is_otp_verified:
        identity_required = True
        identity_reason = (
            identity_reason
            or "Sensitive account access or profile request requires verified identity / OTP challenge."
        )

    missing_fields: list[str] = []
    clarification_needed = False
    clarification_question: str | None = None

    has_order_context = bool(ORDER_MENTION_HINT_RE.search(combined))
    if has_order_context and not extracted_order:
        missing_fields.append("order_id")
        if not identity_required:
            clarification_needed = True
            clarification_question = (
                "Could you please share your order ID (for example #8841) so I can review your order details?"
            )
    elif not has_order_context and not ACCOUNT_SENSITIVE_HINT_RE.search(combined):
        if UNKNOWN_ONLY_HINT_RE.match(norm_text) and len(norm_text.split()) <= 6:
            missing_fields.append("issue_details")
            if not identity_required:
                clarification_needed = True
                clarification_question = (
                    "Could you share a brief description of your issue and an order ID if applicable?"
                )

    pii_redacted = redacted_text != norm_text

    return IntakeAgentOutput(
        normalized_subject=norm_subject,
        normalized_text=norm_text,
        redacted_text=redacted_text,
        entities=IntakeExtractedEntities(
            customer_id_hint=authenticated_customer_id
            or (crm_customer.customer_id if crm_customer else None),
            verified_customer_id=verified_customer_id,
            order_id=extracted_order,
            email=sender_email,
            phone=sender_phone,
            sku=sku_m.group(1) if sku_m else None,
            tracking_id=tracking_m.group(1).upper() if tracking_m else None,
        ),
        missing_fields=missing_fields,
        pii_redacted=pii_redacted,
        identity_verification_required=identity_required,
        identity_verification_reason=identity_reason,
        clarification_needed=clarification_needed,
        clarification_question=clarification_question,
        untrusted_data_warning=True,
    )
