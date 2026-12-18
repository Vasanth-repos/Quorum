from __future__ import annotations

import logging
import secrets
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import timedelta
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from pydantic import BaseModel
from quorum_contracts import (
    AttachmentUploadOut,
    CustomerRegisterRequest,
    DemoLoginRequest,
    DemoOptionsOut,
    DemoRoleOption,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    OIDCTokenRequest,
    OIDCTokenResponse,
    OTPChallengeCreateRequest,
    OTPChallengeOut,
    OTPVerifyRequest,
    OTPVerifyResultOut,
    PaginatedResponse,
    SecurityAuditEventOut,
    SessionPrincipalOut,
    TenantOptionOut,
)
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import get_db, utcnow
from quorum_api.sandbox_db import SandboxCRMCustomer, SandboxTicket
from quorum_api.security.attachments import validate_and_store_attachment
from quorum_api.security.audit import record_security_event
from quorum_api.security.oidc import (
    get_local_jwks,
    hash_password,
    issue_local_oidc_tokens,
    verify_password,
)
from quorum_api.security.seed import DEV_DEMO_ACCOUNT_SPECS, seed_dev_demo_accounts
from quorum_api.security.otp import issue_otp_challenge, verify_otp_challenge
from quorum_api.security.pii import mask_email, redact_pii_text
from quorum_api.security.rbac import (
    Principal,
    get_current_principal,
    hash_csrf_token,
    require_permission,
)
from quorum_api.security_db import (
    SecurityAuditEventRecord,
    TenantMembershipRecord,
    TenantRecord,
    UserAccountRecord,
    UserSessionRecord,
)

router = APIRouter(tags=["security-auth"])
_logger = logging.getLogger("quorum.api.auth")

_LOGIN_FAIL_WINDOW_SECONDS = 60.0
_LOGIN_FAIL_MAX_ATTEMPTS = 8
_LOGIN_FAIL_LOCK = threading.Lock()
_LOGIN_FAIL_BUCKETS: dict[tuple[str, str], deque[float]] = defaultdict(deque)


def reset_auth_rate_limiter() -> None:
    with _LOGIN_FAIL_LOCK:
        _LOGIN_FAIL_BUCKETS.clear()


def _check_login_rate_limit(client_ip: str, email: str) -> None:
    key = (client_ip, email.strip().lower())
    now = time.monotonic()
    cutoff = now - _LOGIN_FAIL_WINDOW_SECONDS
    with _LOGIN_FAIL_LOCK:
        dq = _LOGIN_FAIL_BUCKETS[key]
        while dq and dq[0] < cutoff:
            dq.popleft()
        if len(dq) >= _LOGIN_FAIL_MAX_ATTEMPTS:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many sign-in attempts. Please wait a minute before trying again.",
                headers={"Retry-After": "60"},
            )


def _record_login_failure(client_ip: str, email: str) -> None:
    key = (client_ip, email.strip().lower())
    now = time.monotonic()
    with _LOGIN_FAIL_LOCK:
        _LOGIN_FAIL_BUCKETS[key].append(now)


def _clear_login_failures(client_ip: str, email: str) -> None:
    key = (client_ip, email.strip().lower())
    with _LOGIN_FAIL_LOCK:
        _LOGIN_FAIL_BUCKETS.pop(key, None)


class RedactTextRequest(BaseModel):
    text: str


_FORGOT_PASSWORD_NOTICE = (
    "Self-service password reset is not configured in this environment. "
    "Contact your tenant administrator for account recovery."
)


def _is_dev_demo_enabled() -> bool:
    return (
        settings.quorum_env.lower().strip() == "development"
        and settings.quorum_sandbox_enabled
        and settings.quorum_oidc_mode == "local_dev"
    )


def _validate_password_strength(password: str) -> None:
    issues: list[str] = []
    if len(password) < 8:
        issues.append("at least 8 characters")
    if not any(ch.isupper() for ch in password):
        issues.append("one uppercase letter")
    if not any(ch.islower() for ch in password):
        issues.append("one lowercase letter")
    if not any(ch.isdigit() for ch in password):
        issues.append("one digit")
    if not any((not ch.isalnum()) and (not ch.isspace()) for ch in password):
        issues.append("one special character")
    if issues:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Password must include {', '.join(issues)}.",
        )


def _issue_session_and_tokens(
    db: Session,
    *,
    user: UserAccountRecord,
    membership: TenantMembershipRecord,
    tenant_id: str,
    response: Response,
    issue_cookie: bool,
    auth_mode: str,
) -> OIDCTokenResponse:
    now = utcnow()
    session_id = f"SES-{uuid.uuid4().hex[:12].upper()}"
    raw_csrf = secrets.token_urlsafe(24)
    db.add(
        UserSessionRecord(
            session_id=session_id,
            user_id=user.user_id,
            tenant_id=tenant_id,
            csrf_token_hash=hash_csrf_token(raw_csrf),
            revoked=False,
            expires_at=now + timedelta(seconds=settings.quorum_jwt_ttl_seconds),
            created_at=now,
        )
    )
    access_token, id_token, ttl = issue_local_oidc_tokens(
        user_id=user.user_id,
        subject=user.subject,
        email=user.email,
        tenant_id=tenant_id,
        role=membership.role,
        session_id=session_id,
    )
    record_security_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=user.user_id,
        actor_role=membership.role,
        event_type="LOGIN_SUCCESS",
        resource_type="auth_session",
        resource_id=session_id,
        outcome="ALLOWED",
        metadata={"auth_mode": auth_mode},
    )
    db.commit()

    csrf_out: str | None = None
    if issue_cookie:
        csrf_out = raw_csrf
        response.set_cookie(
            key=settings.quorum_session_cookie_name,
            value=access_token,
            httponly=True,
            secure=settings.quorum_cookie_secure,
            samesite="lax",
            max_age=ttl,
            path="/",
        )

    return OIDCTokenResponse(
        access_token=access_token,
        id_token=id_token,
        expires_in=ttl,
        tenant_id=tenant_id,
        role=membership.role,  # type: ignore[arg-type]
        csrf_token=csrf_out,
    )


@router.get("/.well-known/openid-configuration")
def openid_configuration(request: Request) -> dict[str, Any]:
    if settings.quorum_env.lower().strip() == "production" or settings.quorum_oidc_mode != "local_dev":
        raise HTTPException(status_code=404, detail="Local OIDC discovery is disabled")
    base = str(request.base_url).rstrip("/")
    return {
        "issuer": settings.quorum_oidc_issuer,
        "token_endpoint": f"{base}/api/v1/auth/token",
        "jwks_uri": f"{base}/api/v1/auth/jwks.json",
        "id_token_signing_alg_values_supported": ["RS256"],
        "subject_types_supported": ["public"],
    }


@router.get("/api/v1/auth/jwks.json")
def jwks_endpoint() -> dict[str, Any]:
    if settings.quorum_env.lower().strip() == "production" or settings.quorum_oidc_mode != "local_dev":
        raise HTTPException(status_code=404, detail="Local JWKS is disabled")
    return get_local_jwks()


@router.post("/api/v1/auth/token", response_model=OIDCTokenResponse)
def login_for_oidc_tokens(
    body: OIDCTokenRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> OIDCTokenResponse:
    client_ip = request.client.host if request.client else "unknown"
    normalized_email = body.username.lower().strip()
    _check_login_rate_limit(client_ip, normalized_email)

    user = db.query(UserAccountRecord).filter(UserAccountRecord.email == normalized_email).first()
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        _record_login_failure(client_ip, normalized_email)
        record_security_event(
            db,
            tenant_id=body.tenant_id,
            actor_user_id=user.user_id if user else None,
            event_type="LOGIN_FAILED",
            resource_type="auth_session",
            outcome="DENIED",
            metadata={"reason": "Invalid credentials or inactive account"},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")

    _clear_login_failures(client_ip, normalized_email)

    tenant = db.query(TenantRecord).filter(TenantRecord.tenant_id == body.tenant_id).first()
    membership = (
        db.query(TenantMembershipRecord)
        .filter(
            TenantMembershipRecord.tenant_id == body.tenant_id,
            TenantMembershipRecord.user_id == user.user_id,
        )
        .first()
    )
    if not tenant or tenant.status != "ACTIVE" or not membership:
        record_security_event(
            db,
            tenant_id=body.tenant_id,
            actor_user_id=user.user_id,
            event_type="LOGIN_FAILED",
            resource_type="tenant_membership",
            resource_id=body.tenant_id,
            outcome="DENIED",
            metadata={"reason": "No active membership in requested tenant"},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No active membership in tenant")

    return _issue_session_and_tokens(
        db,
        user=user,
        membership=membership,
        tenant_id=body.tenant_id,
        response=response,
        issue_cookie=body.issue_cookie,
        auth_mode=settings.quorum_oidc_mode,
    )


@router.post("/api/v1/auth/register", response_model=OIDCTokenResponse, status_code=201)
def register_customer(
    body: CustomerRegisterRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> OIDCTokenResponse:
    """Register a customer account only. Staff or admin self-registration is forbidden."""
    if settings.quorum_env.lower().strip() == "production" or settings.quorum_oidc_mode != "local_dev":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Self-service registration is disabled; authenticate via your configured OIDC provider.",
        )

    tenant = db.query(TenantRecord).filter(TenantRecord.tenant_id == body.tenant_id).first()
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Requested workspace tenant not found."
        )
    if tenant.status != "ACTIVE":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Workspace tenant is not active.")

    _validate_password_strength(body.password)

    normalized_email = body.email.strip().lower()
    existing_user = (
        db.query(UserAccountRecord).filter(func.lower(UserAccountRecord.email) == normalized_email).first()
    )
    existing_crm = (
        db.query(SandboxCRMCustomer)
        .filter(
            SandboxCRMCustomer.tenant_id == body.tenant_id,
            func.lower(SandboxCRMCustomer.email) == normalized_email,
        )
        .first()
    )
    if existing_user is not None or existing_crm is not None:
        record_security_event(
            db,
            tenant_id=body.tenant_id,
            actor_user_id=existing_user.user_id if existing_user else None,
            event_type="REGISTER_CONFLICT",
            resource_type="user_account",
            outcome="DENIED",
            metadata={"reason": "Email already registered"},
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email address already exists.",
        )

    user_id = f"USR-CUST-{uuid.uuid4().hex[:10].upper()}"
    customer_id = f"CUST-{uuid.uuid4().hex[:10].upper()}"
    subject = f"sub-{user_id.lower()}"
    pw_hash = hash_password(body.password)

    try:
        crm_customer = SandboxCRMCustomer(
            customer_id=customer_id,
            tenant_id=body.tenant_id,
            full_name=body.full_name,
            email=normalized_email,
            phone="",
            account_status="ACTIVE",
            tier="standard",
            verified_contacts={"email_verified": False, "phone_verified": False},
            identity_refs={"registered_via": "customer_portal"},
        )
        user = UserAccountRecord(
            user_id=user_id,
            subject=subject,
            email=normalized_email,
            full_name=body.full_name,
            password_hash=pw_hash,
            linked_customer_id=customer_id,
            is_active=True,
        )
        # Hardcode customer role: public users can never register as Supervisor or Admin.
        membership = TenantMembershipRecord(
            tenant_id=body.tenant_id,
            user_id=user_id,
            role="customer",
        )
        db.add(crm_customer)
        db.add(user)
        db.flush()
        db.add(membership)
        record_security_event(
            db,
            tenant_id=body.tenant_id,
            actor_user_id=user_id,
            actor_role="customer",
            event_type="USER_REGISTERED",
            resource_type="user_account",
            resource_id=user_id,
            outcome="ALLOWED",
            metadata={"customer_id": customer_id, "role": "customer"},
        )
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email address already exists.",
        ) from exc

    return _issue_session_and_tokens(
        db,
        user=user,
        membership=membership,
        tenant_id=body.tenant_id,
        response=response,
        issue_cookie=body.issue_cookie,
        auth_mode="customer_registration",
    )


@router.get("/api/v1/auth/tenants", response_model=list[TenantOptionOut])
def list_auth_tenants(db: Session = Depends(get_db)) -> list[TenantOptionOut]:
    """List active workspace tenants for login selection."""
    rows = (
        db.query(TenantRecord)
        .filter(TenantRecord.status == "ACTIVE")
        .order_by(TenantRecord.created_at.asc())
        .all()
    )
    if not rows:
        return [
            TenantOptionOut(tenant_id=settings.quorum_sandbox_default_tenant, name="Quorum Sandbox Primary")
        ]
    default_tid = settings.quorum_sandbox_default_tenant
    sorted_rows = sorted(rows, key=lambda r: (0 if r.tenant_id == default_tid else 1, r.tenant_id))
    return [TenantOptionOut(tenant_id=r.tenant_id, name=r.name) for r in sorted_rows]


@router.post("/api/v1/auth/forgot-password", response_model=ForgotPasswordResponse)
def request_password_reset(
    body: ForgotPasswordRequest,
    db: Session = Depends(get_db),
) -> ForgotPasswordResponse:
    """Anti-enumeration password reset stub (always returns the same neutral message)."""
    neutral = "If this email exists, we sent a reset link."
    if settings.quorum_env.lower().strip() == "development":
        user = db.query(UserAccountRecord).filter(UserAccountRecord.email == body.email).first()
        _logger.info(
            "dev_password_reset_stub",
            extra={
                "tenant_id": body.tenant_id,
                "email_masked": mask_email(body.email),
                "account_matched": bool(user and user.is_active),
            },
        )
    return ForgotPasswordResponse(message=neutral)


@router.get("/api/v1/auth/demo-options", response_model=DemoOptionsOut)
def get_demo_options() -> DemoOptionsOut:
    """Expose development-only Customer & Supervisor demo options cleanly without credentials."""
    if not _is_dev_demo_enabled():
        return DemoOptionsOut(
            enabled=False,
            forgot_password_configured=False,
            forgot_password_notice=_FORGOT_PASSWORD_NOTICE,
            roles=[],
        )
    tid = settings.quorum_sandbox_default_tenant
    return DemoOptionsOut(
        enabled=True,
        forgot_password_configured=False,
        forgot_password_notice=_FORGOT_PASSWORD_NOTICE,
        roles=[
            DemoRoleOption(
                role="customer",
                label="Customer",
                description="Customer Portal with live order cases and proof receipts",
                tenant_id=tid,
            ),
            DemoRoleOption(
                role="supervisor",
                label="Supervisor",
                description="Supervisor Dashboard with ticket inbox, SLA queue, and approvals",
                tenant_id=tid,
            ),
        ],
    )


@router.post("/api/v1/auth/demo-login", response_model=OIDCTokenResponse)
def demo_login(
    body: DemoLoginRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> OIDCTokenResponse:
    """Authenticate Customer or Supervisor seeded demo role through the backend JWT + RBAC session pipeline."""
    if not _is_dev_demo_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Development demo sign-in is disabled in this environment.",
        )
    if body.role not in ("customer", "supervisor"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login is limited to Customer and Supervisor roles.",
        )

    seed_dev_demo_accounts(db, tenant_id=body.tenant_id)
    spec = DEV_DEMO_ACCOUNT_SPECS.get(body.role)
    if spec is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported demo role.")
    demo_uid = spec[0]

    user = db.query(UserAccountRecord).filter(UserAccountRecord.user_id == demo_uid).first()
    tenant = db.query(TenantRecord).filter(TenantRecord.tenant_id == body.tenant_id).first()
    membership = (
        db.query(TenantMembershipRecord)
        .filter(
            TenantMembershipRecord.tenant_id == body.tenant_id,
            TenantMembershipRecord.user_id == demo_uid,
        )
        .first()
    )
    if not user or not user.is_active or not tenant or tenant.status != "ACTIVE" or not membership:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Development demo account is not initialized for this tenant.",
        )
    if membership.role != body.role:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Demo account role mismatch.")

    return _issue_session_and_tokens(
        db,
        user=user,
        membership=membership,
        tenant_id=body.tenant_id,
        response=response,
        issue_cookie=body.issue_cookie,
        auth_mode="dev_demo",
    )


@router.post("/api/v1/auth/logout")
def logout_session(
    request: Request,
    response: Response,
    principal: Principal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    auth_header = request.headers.get("Authorization", "").strip()
    raw_token = (
        auth_header[7:].strip()
        if auth_header.lower().startswith("bearer ")
        else request.cookies.get(settings.quorum_session_cookie_name, "").strip()
    )
    if raw_token:
        from quorum_api.security.oidc import verify_oidc_jwt

        claims = verify_oidc_jwt(raw_token)
        sid = str(claims.get("sid") or "")
        if sid:
            sess = db.query(UserSessionRecord).filter(UserSessionRecord.session_id == sid).first()
            if sess:
                sess.revoked = True
    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="LOGOUT",
        resource_type="auth_session",
        outcome="ALLOWED",
    )
    db.commit()
    response.delete_cookie(settings.quorum_session_cookie_name, path="/")
    return {"status": "logged_out"}


@router.get("/api/v1/auth/me", response_model=SessionPrincipalOut)
def auth_me(principal: Principal = Depends(get_current_principal)) -> SessionPrincipalOut:
    return SessionPrincipalOut(
        user_id=principal.user_id,
        subject=principal.subject,
        tenant_id=principal.tenant_id,
        role=principal.role,
        email=principal.email,
        customer_id=principal.customer_id,
        permissions=sorted(principal.permissions),
    )


@router.post("/api/v1/identity/otp/challenge", response_model=OTPChallengeOut, status_code=201)
def create_otp_challenge(
    body: OTPChallengeCreateRequest,
    principal: Principal = Depends(require_permission("otp:challenge")),
    db: Session = Depends(get_db),
) -> OTPChallengeOut:
    if principal.role == "customer" and principal.customer_id != body.customer_id:
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="ACCESS_DENIED",
            resource_type="otp_challenge",
            resource_id=body.customer_id,
            outcome="DENIED",
            metadata={"reason": "Customer cannot request OTP for another customer"},
        )
        db.commit()
        raise HTTPException(status_code=403, detail="Cannot request OTP for another customer")

    return issue_otp_challenge(
        db,
        tenant_id=principal.tenant_id,
        customer_id=body.customer_id,
        channel=body.channel,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
    )


@router.post("/api/v1/identity/otp/verify", response_model=OTPVerifyResultOut)
def verify_otp(
    body: OTPVerifyRequest,
    principal: Principal = Depends(require_permission("otp:challenge")),
    db: Session = Depends(get_db),
) -> OTPVerifyResultOut:
    expected_customer = principal.customer_id if principal.role == "customer" else None
    return verify_otp_challenge(
        db,
        tenant_id=principal.tenant_id,
        challenge_id=body.challenge_id,
        otp_code=body.otp_code,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        expected_customer_id=expected_customer,
    )


@router.post("/api/v1/attachments", response_model=AttachmentUploadOut, status_code=201)
async def upload_attachment(
    ticket_id: str = Form(...),
    file: UploadFile = File(...),
    principal: Principal = Depends(require_permission("attachments:upload")),
    db: Session = Depends(get_db),
) -> AttachmentUploadOut:
    from quorum_api.intake_db import IntakeTicketRecord

    ticket = (
        db.query(SandboxTicket)
        .filter(SandboxTicket.tenant_id == principal.tenant_id, SandboxTicket.ticket_id == ticket_id)
        .first()
    )
    intake_ticket = (
        None
        if ticket is not None
        else db.query(IntakeTicketRecord)
        .filter(
            IntakeTicketRecord.tenant_id == principal.tenant_id,
            IntakeTicketRecord.ticket_id == ticket_id,
        )
        .first()
    )
    if not ticket and not intake_ticket:
        raise HTTPException(status_code=404, detail=f"Ticket '{ticket_id}' not found")
    owner_customer_id = ticket.customer_id if ticket is not None else intake_ticket.customer_id  # type: ignore[union-attr]
    if principal.role == "customer" and owner_customer_id != principal.customer_id:
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="ACCESS_DENIED",
            resource_type="ticket_attachment",
            resource_id=ticket_id,
            outcome="DENIED",
            metadata={"reason": "Customer cannot attach files to another customer's ticket"},
        )
        db.commit()
        raise HTTPException(status_code=403, detail="Cannot upload attachments to another customer's ticket")

    raw_bytes = await file.read(settings.quorum_max_attachment_bytes + 1)
    return validate_and_store_attachment(
        db,
        tenant_id=principal.tenant_id,
        ticket_id=ticket_id,
        uploaded_by_user_id=principal.user_id,
        actor_role=principal.role,
        filename=file.filename or "upload.bin",
        content_type=file.content_type or "application/octet-stream",
        data=raw_bytes,
    )


@router.get("/api/v1/audit/security-events", response_model=PaginatedResponse[SecurityAuditEventOut])
def list_security_audit_events(
    event_type: str | None = Query(default=None),
    outcome: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_permission("audit:read")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[SecurityAuditEventOut]:
    q = db.query(SecurityAuditEventRecord).filter(SecurityAuditEventRecord.tenant_id == principal.tenant_id)
    if event_type:
        q = q.filter(SecurityAuditEventRecord.event_type == event_type.strip())
    if outcome:
        q = q.filter(SecurityAuditEventRecord.outcome == outcome.upper().strip())
    total = q.count()
    rows = q.order_by(SecurityAuditEventRecord.created_at.desc()).offset(offset).limit(limit).all()
    return PaginatedResponse[SecurityAuditEventOut](
        items=[
            SecurityAuditEventOut(
                event_id=r.event_id,
                tenant_id=r.tenant_id,
                actor_user_id=r.actor_user_id,
                actor_role=r.actor_role,
                event_type=r.event_type,
                resource_type=r.resource_type,
                resource_id=r.resource_id,
                outcome=r.outcome,  # type: ignore[arg-type]
                correlation_id=r.correlation_id,
                request_id=r.request_id,
                metadata_json=r.metadata_json,
                created_at=r.created_at,
            )
            for r in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("/api/v1/privacy/redact")
def redact_text_endpoint(
    body: RedactTextRequest,
    _principal: Principal = Depends(get_current_principal),
) -> dict[str, str]:
    return {"redacted_text": redact_pii_text(body.text)}
