from __future__ import annotations

import secrets
import uuid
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
    OIDCTokenRequest,
    OIDCTokenResponse,
    OTPChallengeCreateRequest,
    OTPChallengeOut,
    OTPVerifyRequest,
    OTPVerifyResultOut,
    PaginatedResponse,
    SecurityAuditEventOut,
    SessionPrincipalOut,
)
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import get_db, utcnow
from quorum_api.sandbox_db import SandboxTicket
from quorum_api.security.attachments import validate_and_store_attachment
from quorum_api.security.audit import record_security_event
from quorum_api.security.oidc import get_local_jwks, issue_local_oidc_tokens, verify_password
from quorum_api.security.otp import issue_otp_challenge, verify_otp_challenge
from quorum_api.security.pii import redact_pii_text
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


class RedactTextRequest(BaseModel):
    text: str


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
    response: Response,
    db: Session = Depends(get_db),
) -> OIDCTokenResponse:
    user = (
        db.query(UserAccountRecord).filter(UserAccountRecord.email == body.username.lower().strip()).first()
    )
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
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
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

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

    now = utcnow()
    session_id = f"SES-{uuid.uuid4().hex[:12].upper()}"
    raw_csrf = secrets.token_urlsafe(24)
    db.add(
        UserSessionRecord(
            session_id=session_id,
            user_id=user.user_id,
            tenant_id=body.tenant_id,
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
        tenant_id=body.tenant_id,
        role=membership.role,
        session_id=session_id,
    )
    record_security_event(
        db,
        tenant_id=body.tenant_id,
        actor_user_id=user.user_id,
        actor_role=membership.role,
        event_type="LOGIN_SUCCESS",
        resource_type="auth_session",
        resource_id=session_id,
        outcome="ALLOWED",
        metadata={"auth_mode": settings.quorum_oidc_mode},
    )
    db.commit()

    csrf_out: str | None = None
    if body.issue_cookie:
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
        tenant_id=body.tenant_id,
        role=membership.role,  # type: ignore[arg-type]
        csrf_token=csrf_out,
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
