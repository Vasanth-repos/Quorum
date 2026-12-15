from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from typing import Any, Generic, TypeVar

import httpx
from quorum_contracts import ConnectorCapabilityDeclaration

T = TypeVar("T")


class ConnectorError(RuntimeError):
    """Base error raised by external enterprise connectors."""


class ConnectorAuthError(ConnectorError):
    """Raised on 401/403 or OAuth token refresh failure."""


class ConnectorRateLimitError(ConnectorError):
    """Raised when provider returns HTTP 429 or exhausted query cost."""

    def __init__(self, message: str, *, retry_after_seconds: int = 60) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class ConnectorCapabilityError(ConnectorError):
    """Raised when an operation is disallowed by the connector's capability declaration."""


class WebhookVerificationError(ConnectorError):
    """Raised when webhook cryptographic signature or replay timestamp fails validation."""


@dataclass(frozen=True)
class RateLimitSnapshot:
    remaining: int | None = None
    limit: int | None = None
    reset_seconds: int | None = None
    retry_after_seconds: int | None = None


@dataclass(frozen=True)
class TokenRefreshResult:
    access_token: str
    refresh_token: str | None = None
    expires_in_seconds: int | None = None
    token_type: str = "Bearer"
    scope: str | None = None


@dataclass(frozen=True)
class PaginatedCursorPage(Generic[T]):
    items: list[T]
    next_cursor: str | None = None
    has_more: bool = False
    rate_limit: RateLimitSnapshot = field(default_factory=RateLimitSnapshot)


def parse_rate_limit_headers(headers: httpx.Headers) -> RateLimitSnapshot:
    def _int_hdr(*names: str) -> int | None:
        for name in names:
            val = headers.get(name)
            if val is not None and str(val).strip().isdigit():
                return int(str(val).strip())
        return None

    return RateLimitSnapshot(
        remaining=_int_hdr("x-rate-limit-remaining", "ratelimit-remaining"),
        limit=_int_hdr("x-rate-limit", "ratelimit-limit"),
        reset_seconds=_int_hdr("ratelimit-reset"),
        retry_after_seconds=_int_hdr("retry-after"),
    )


def decimal_to_minor(value: str | int | float | Decimal | None) -> int:
    if value is None:
        return 0
    try:
        dec = Decimal(str(value).strip())
        return int((dec * 100).to_integral_value())
    except (InvalidOperation, ValueError):
        return 0


def parse_timestamp_header(raw_ts: str) -> datetime:
    cleaned = raw_ts.strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", cleaned):
        num = float(cleaned)
        # HubSpot sends millisecond epochs; Stripe/Svix/Zendesk commonly send seconds.
        if num > 10_000_000_000:
            num = num / 1000.0
        return datetime.fromtimestamp(num, tz=timezone.utc)
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw_ts.strip())
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception as exc:
        raise WebhookVerificationError(f"Unparseable webhook timestamp header: {raw_ts!r}") from exc


def validate_replay_window(
    raw_ts: str,
    *,
    max_age_seconds: int = 300,
    now: datetime | None = None,
) -> datetime:
    if not raw_ts or not raw_ts.strip():
        raise WebhookVerificationError("Missing webhook replay timestamp header")
    ts = parse_timestamp_header(raw_ts)
    ref = now or datetime.now(timezone.utc)
    age = abs((ref - ts).total_seconds())
    if age > max_age_seconds:
        raise WebhookVerificationError(
            f"Webhook timestamp outside replay window ({int(age)}s > {max_age_seconds}s)"
        )
    return ts


def constant_time_equals(expected: str, provided: str) -> bool:
    if not expected or not provided:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), provided.encode("utf-8"))


def sha256_hex(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def ensure_capability(capabilities: ConnectorCapabilityDeclaration, flag: str, action: str) -> None:
    if not bool(getattr(capabilities, flag, False)):
        raise ConnectorCapabilityError(
            f"Provider {capabilities.provider} ({capabilities.domain}) does not support {action} "
            f"(capability `{flag}` is False)."
        )


def raise_for_provider_response(response: httpx.Response, *, provider: str) -> None:
    if response.status_code == 429:
        snap = parse_rate_limit_headers(response.headers)
        raise ConnectorRateLimitError(
            f"{provider} rate limit exceeded (HTTP 429)",
            retry_after_seconds=snap.retry_after_seconds or 60,
        )
    if response.status_code in (401, 403):
        raise ConnectorAuthError(f"{provider} authentication/scope rejected (HTTP {response.status_code})")
    if response.status_code >= 400:
        detail = response.text[:300]
        raise ConnectorError(f"{provider} API error HTTP {response.status_code}: {detail}")


def headers_lower(headers: dict[str, str]) -> dict[str, str]:
    return {k.lower(): v for k, v in headers.items()}


def first_present(dct: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in dct and dct[key] is not None:
            return dct[key]
    return None


def outbound_correlation_headers(correlation_id: str | None = None) -> dict[str, str]:
    """Build outbound X-Correlation-ID header for traced external connector calls."""
    if correlation_id and correlation_id.strip() and correlation_id.strip() != "-":
        return {"X-Correlation-ID": correlation_id.strip()}
    return {}
