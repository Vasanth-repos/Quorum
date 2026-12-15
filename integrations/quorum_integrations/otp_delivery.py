from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

import httpx


@dataclass(frozen=True)
class OTPDeliveryReceipt:
    provider: str
    channel: Literal["email", "sms"]
    destination_masked: str
    sent_at: datetime


@runtime_checkable
class OTPDeliveryAdapter(Protocol):
    def send_otp(
        self,
        *,
        tenant_id: str,
        customer_id: str,
        channel: Literal["email", "sms"],
        destination: str,
        destination_masked: str,
        otp_code: str,
        ttl_seconds: int,
    ) -> OTPDeliveryReceipt: ...


class LocalTestOTPDeliveryAdapter:
    """In-memory OTP delivery sink for local dev & tests; never logs plaintext OTPs."""

    def __init__(self) -> None:
        self.sent_messages: list[dict[str, str]] = []

    def send_otp(
        self,
        *,
        tenant_id: str,
        customer_id: str,
        channel: Literal["email", "sms"],
        destination: str,
        destination_masked: str,
        otp_code: str,
        ttl_seconds: int,
    ) -> OTPDeliveryReceipt:
        self.sent_messages.append(
            {
                "tenant_id": tenant_id,
                "customer_id": customer_id,
                "channel": channel,
                "destination": destination,
                "destination_masked": destination_masked,
                "otp_code": otp_code,
                "ttl_seconds": str(ttl_seconds),
            }
        )
        outbox_path = os.environ.get("QUORUM_DEV_OTP_OUTBOX_FILE", "").strip()
        if outbox_path:
            p = Path(outbox_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(
                json.dumps(
                    {
                        "tenant_id": tenant_id,
                        "customer_id": customer_id,
                        "channel": channel,
                        "otp_code": otp_code,
                    }
                ),
                encoding="utf-8",
            )
        return OTPDeliveryReceipt(
            provider="local_test",
            channel=channel,
            destination_masked=destination_masked,
            sent_at=datetime.now(timezone.utc),
        )

    def clear(self) -> None:
        self.sent_messages.clear()


class WebhookOTPDeliveryAdapter:
    """External SMS/Email OTP delivery webhook adapter for real environments."""

    def __init__(self, *, endpoint_url: str, api_key: str = "", timeout_s: float = 5.0) -> None:
        self._endpoint_url = endpoint_url
        self._api_key = api_key
        self._timeout_s = timeout_s

    def send_otp(
        self,
        *,
        tenant_id: str,
        customer_id: str,
        channel: Literal["email", "sms"],
        destination: str,
        destination_masked: str,
        otp_code: str,
        ttl_seconds: int,
    ) -> OTPDeliveryReceipt:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        with httpx.Client(timeout=self._timeout_s) as client:
            resp = client.post(
                self._endpoint_url,
                headers=headers,
                json={
                    "tenant_id": tenant_id,
                    "customer_id": customer_id,
                    "channel": channel,
                    "destination": destination,
                    "otp_code": otp_code,
                    "ttl_seconds": ttl_seconds,
                },
            )
            resp.raise_for_status()
        return OTPDeliveryReceipt(
            provider="external_webhook",
            channel=channel,
            destination_masked=destination_masked,
            sent_at=datetime.now(timezone.utc),
        )
