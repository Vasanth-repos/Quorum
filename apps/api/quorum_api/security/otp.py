from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import timedelta, timezone
from typing import Literal

from fastapi import HTTPException, status
from quorum_contracts import OTPChallengeOut, OTPVerifyResultOut
from quorum_integrations import LocalTestOTPDeliveryAdapter, OTPDeliveryAdapter
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import utcnow
from quorum_api.sandbox_db import SandboxCRMCustomer
from quorum_api.security.audit import record_security_event
from quorum_api.security.pii import mask_email, mask_phone
from quorum_api.security_db import OTPChallengeRecord

_default_otp_delivery = LocalTestOTPDeliveryAdapter()


def get_default_otp_delivery() -> LocalTestOTPDeliveryAdapter:
    return _default_otp_delivery


def _hash_otp(challenge_id: str, otp_code: str) -> str:
    msg = f"{challenge_id}:{otp_code.strip()}".encode("utf-8")
    return hmac.new(settings.quorum_otp_hmac_secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def issue_otp_challenge(
    db: Session,
    *,
    tenant_id: str,
    customer_id: str,
    channel: Literal["email", "sms"],
    actor_user_id: str,
    actor_role: str,
    delivery_adapter: OTPDeliveryAdapter | None = None,
) -> OTPChallengeOut:
    """Issue an expiring CSPRNG OTP delivered strictly to a verified CRM contact on file."""
    customer = (
        db.query(SandboxCRMCustomer)
        .filter(
            SandboxCRMCustomer.tenant_id == tenant_id,
            SandboxCRMCustomer.customer_id == customer_id,
        )
        .first()
    )
    if not customer:
        raise HTTPException(status_code=404, detail=f"Customer '{customer_id}' not found in CRM")

    verified = customer.verified_contacts or {}
    if channel == "email":
        if not verified.get("email_verified") or not customer.email:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Customer does not have a verified email address on file.",
            )
        destination = customer.email
        destination_masked = mask_email(customer.email)
    else:
        if not verified.get("phone_verified") or not customer.phone:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Customer does not have a verified phone number on file.",
            )
        destination = customer.phone
        destination_masked = mask_phone(customer.phone)

    now = utcnow()
    window_start = now - timedelta(seconds=settings.quorum_otp_rate_limit_window_seconds)
    recent_count = (
        db.query(OTPChallengeRecord)
        .filter(
            OTPChallengeRecord.tenant_id == tenant_id,
            OTPChallengeRecord.customer_id == customer_id,
            OTPChallengeRecord.created_at >= window_start,
        )
        .count()
    )
    if recent_count >= settings.quorum_otp_rate_limit_max:
        record_security_event(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            event_type="IDENTITY_OTP_RATE_LIMITED",
            resource_type="otp_challenge",
            resource_id=customer_id,
            outcome="DENIED",
            metadata={"channel": channel},
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="OTP rate limit exceeded; try again later or escalate to human verification.",
        )

    challenge_id = f"OTP-{uuid.uuid4().hex[:10].upper()}"
    otp_code = f"{secrets.randbelow(1_000_000):06d}"
    expires_at = now + timedelta(seconds=settings.quorum_otp_ttl_seconds)

    rec = OTPChallengeRecord(
        challenge_id=challenge_id,
        tenant_id=tenant_id,
        customer_id=customer_id,
        channel=channel,
        destination_masked=destination_masked,
        otp_hash=_hash_otp(challenge_id, otp_code),
        expires_at=expires_at,
        attempts=0,
        max_attempts=3,
        consumed=False,
        escalated=False,
        created_at=now,
    )
    db.add(rec)
    adapter = delivery_adapter or _default_otp_delivery
    adapter.send_otp(
        tenant_id=tenant_id,
        customer_id=customer_id,
        channel=channel,
        destination=destination,
        destination_masked=destination_masked,
        otp_code=otp_code,
        ttl_seconds=settings.quorum_otp_ttl_seconds,
    )

    record_security_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        event_type="IDENTITY_OTP_ISSUED",
        resource_type="otp_challenge",
        resource_id=challenge_id,
        outcome="ALLOWED",
        metadata={"customer_id": customer_id, "channel": channel, "destination_masked": destination_masked},
    )
    db.commit()
    return OTPChallengeOut(
        challenge_id=challenge_id,
        tenant_id=tenant_id,
        customer_id=customer_id,
        channel=channel,
        destination_masked=destination_masked,
        expires_at=expires_at,
        max_attempts=3,
    )


def verify_otp_challenge(
    db: Session,
    *,
    tenant_id: str,
    challenge_id: str,
    otp_code: str,
    actor_user_id: str,
    actor_role: str,
    expected_customer_id: str | None = None,
) -> OTPVerifyResultOut:
    rec = (
        db.query(OTPChallengeRecord)
        .filter(
            OTPChallengeRecord.tenant_id == tenant_id,
            OTPChallengeRecord.challenge_id == challenge_id,
        )
        .first()
    )
    if not rec:
        raise HTTPException(status_code=404, detail=f"OTP challenge '{challenge_id}' not found")
    if expected_customer_id and rec.customer_id != expected_customer_id:
        record_security_event(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            event_type="ACCESS_DENIED",
            resource_type="otp_challenge",
            resource_id=challenge_id,
            outcome="DENIED",
            metadata={"reason": "Customer ownership mismatch on OTP challenge"},
        )
        db.commit()
        raise HTTPException(status_code=403, detail="Cannot verify another customer's OTP challenge")

    if rec.consumed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="OTP challenge has already been consumed (replay prevented).",
        )
    if rec.escalated or rec.attempts >= rec.max_attempts:
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail="OTP challenge locked after maximum failed attempts; escalated to human review.",
        )

    now = utcnow()
    expires_at = rec.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < now:
        record_security_event(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            event_type="IDENTITY_OTP_EXPIRED",
            resource_type="otp_challenge",
            resource_id=challenge_id,
            outcome="DENIED",
            metadata={"customer_id": rec.customer_id},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="OTP challenge has expired.")

    candidate_hash = _hash_otp(challenge_id, otp_code)
    if hmac.compare_digest(candidate_hash, rec.otp_hash):
        rec.consumed = True
        record_security_event(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            event_type="IDENTITY_OTP_VERIFIED",
            resource_type="otp_challenge",
            resource_id=challenge_id,
            outcome="ALLOWED",
            metadata={"customer_id": rec.customer_id},
        )
        db.commit()
        return OTPVerifyResultOut(
            challenge_id=challenge_id,
            verified=True,
            escalated=False,
            remaining_attempts=max(0, rec.max_attempts - rec.attempts),
            reason="Identity verified via OTP.",
        )

    rec.attempts += 1
    remaining = max(0, rec.max_attempts - rec.attempts)
    if rec.attempts >= rec.max_attempts:
        rec.escalated = True
        record_security_event(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            event_type="IDENTITY_OTP_ESCALATED",
            resource_type="otp_challenge",
            resource_id=challenge_id,
            outcome="ESCALATED",
            metadata={"customer_id": rec.customer_id, "attempts": rec.attempts},
        )
        db.commit()
        return OTPVerifyResultOut(
            challenge_id=challenge_id,
            verified=False,
            escalated=True,
            remaining_attempts=0,
            reason="Maximum OTP attempts exceeded; escalated to human verification.",
        )

    record_security_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        event_type="IDENTITY_OTP_FAILED",
        resource_type="otp_challenge",
        resource_id=challenge_id,
        outcome="DENIED",
        metadata={"customer_id": rec.customer_id, "remaining_attempts": remaining},
    )
    db.commit()
    return OTPVerifyResultOut(
        challenge_id=challenge_id,
        verified=False,
        escalated=False,
        remaining_attempts=remaining,
        reason="Incorrect OTP code.",
    )
