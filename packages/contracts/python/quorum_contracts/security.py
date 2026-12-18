from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

QuorumRole = Literal[
    "customer",
    "support_agent",
    "supervisor",
    "finance_approver",
    "tenant_admin",
    "auditor",
]

DemoRoleKey = Literal["customer", "supervisor"]

_EMAIL_FORMAT_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class OIDCTokenRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=160)
    password: str = Field(..., min_length=1, max_length=200)
    tenant_id: str = Field(..., min_length=2, max_length=64)
    issue_cookie: bool = False


class CustomerRegisterRequest(BaseModel):
    """Self-service customer registration payload. Role elevation fields are forbidden."""

    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(..., min_length=2, max_length=140)
    email: str = Field(..., min_length=5, max_length=160)
    password: str = Field(..., min_length=8, max_length=200)
    tenant_id: str = Field(default="sandbox-default", min_length=2, max_length=64)
    issue_cookie: bool = False

    @field_validator("full_name")
    @classmethod
    def _clean_full_name(cls, v: str) -> str:
        cleaned = " ".join(v.strip().split())
        if len(cleaned) < 2:
            raise ValueError("Full name must be at least 2 characters.")
        return cleaned

    @field_validator("email")
    @classmethod
    def _clean_email(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if not _EMAIL_FORMAT_RE.match(cleaned):
            raise ValueError("Please provide a valid email address.")
        return cleaned


class DemoRoleOption(BaseModel):
    role: DemoRoleKey
    label: str
    description: str
    tenant_id: str


class DemoOptionsOut(BaseModel):
    enabled: bool
    forgot_password_configured: bool = False
    forgot_password_notice: str
    roles: list[DemoRoleOption] = Field(default_factory=list)


class DemoLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: DemoRoleKey
    tenant_id: str = Field(default="sandbox-default", min_length=2, max_length=64)
    issue_cookie: bool = False


class ForgotPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=5, max_length=160)
    tenant_id: str = Field(default="sandbox-default", min_length=2, max_length=64)

    @field_validator("email")
    @classmethod
    def _clean_forgot_email(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if not _EMAIL_FORMAT_RE.match(cleaned):
            raise ValueError("Please provide a valid email address.")
        return cleaned


class ForgotPasswordResponse(BaseModel):
    message: str


class TenantOptionOut(BaseModel):
    tenant_id: str
    name: str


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
