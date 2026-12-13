from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

QuorumRole = Literal[
    "customer",
    "support_agent",
    "supervisor",
    "finance_approver",
    "tenant_admin",
    "auditor",
]


class OIDCTokenRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=160)
    password: str = Field(..., min_length=1, max_length=200)
    tenant_id: str = Field(..., min_length=2, max_length=64)
    issue_cookie: bool = False


class OIDCTokenResponse(BaseModel):
    access_token: str
    id_token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int
    tenant_id: str
    role: QuorumRole
    csrf_token: str | None = None


class SessionPrincipalOut(BaseModel):
    user_id: str
    subject: str
    tenant_id: str
    role: QuorumRole
    email: str
    customer_id: str | None = None
    permissions: list[str]


class MinimalCustomerView(BaseModel):
    """Scoped customer view for Support Agents when full PII is not required."""

    customer_id: str
    tenant_id: str
    account_status: str
    tier: str
    email_masked: str
    phone_masked: str
    email_verified: bool
    phone_verified: bool


class OTPChallengeCreateRequest(BaseModel):
    customer_id: str = Field(..., min_length=2, max_length=64)
    channel: Literal["email", "sms"] = "email"


class OTPChallengeOut(BaseModel):
    challenge_id: str
    tenant_id: str
    customer_id: str
    channel: Literal["email", "sms"]
    destination_masked: str
    expires_at: datetime
    max_attempts: int


class OTPVerifyRequest(BaseModel):
    challenge_id: str = Field(..., min_length=4, max_length=64)
    otp_code: str = Field(..., min_length=6, max_length=12)


class OTPVerifyResultOut(BaseModel):
    challenge_id: str
    verified: bool
    escalated: bool
    remaining_attempts: int
    reason: str


class AttachmentUploadOut(BaseModel):
    attachment_id: str
    tenant_id: str
    ticket_id: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    scan_status: Literal["PENDING", "CLEAN", "QUARANTINED"]
    quarantine_reason: str | None = None
    s3_key: str
    created_at: datetime


class SecurityAuditEventOut(BaseModel):
    event_id: str
    tenant_id: str
    actor_user_id: str | None = None
    actor_role: str | None = None
    event_type: str
    resource_type: str
    resource_id: str | None = None
    outcome: Literal["ALLOWED", "DENIED", "ESCALATED"]
    correlation_id: str
    request_id: str
    metadata_json: dict[str, Any]
    created_at: datetime
