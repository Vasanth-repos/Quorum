from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Callable

from fastapi import Depends, HTTPException, Request, status

from app.config import settings

ROLE_HIERARCHY = {
    "customer": 1,
    "supervisor": 2,
    "admin": 3,
}


@dataclass(frozen=True)
class AuthUser:
    user_id: str
    role: str
    name: str
    email: str | None = None
    authenticated: bool = True


DEMO_ACCOUNTS: dict[str, dict[str, str | None]] = {
    "priya.nair@example.com": {
        "user_id": "priya.nair@example.com",
        "role": "customer",
        "name": "Priya Nair",
        "email": "priya.nair@example.com",
        "passcode": "demo",
    },
    "rohan.mehta@example.com": {
        "user_id": "rohan.mehta@example.com",
        "role": "customer",
        "name": "Rohan Mehta",
        "email": "rohan.mehta@example.com",
        "passcode": "demo",
    },
    "supervisor-1": {
        "user_id": "supervisor-1",
        "role": "supervisor",
        "name": "Supervisor 1",
        "email": "supervisor1@quorum.local",
        "passcode": "demo",
    },
    "supervisor-2": {
        "user_id": "supervisor-2",
        "role": "supervisor",
        "name": "Supervisor 2",
        "email": "supervisor2@quorum.local",
        "passcode": "demo",
    },
    "admin-1": {
        "user_id": "admin-1",
        "role": "admin",
        "name": "Command Centre Admin",
        "email": "admin@quorum.local",
        "passcode": "demo",
    },
}


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_access_token(user: AuthUser, ttl_minutes: int | None = None) -> str:
    now = int(time.time())
    ttl = (ttl_minutes if ttl_minutes is not None else settings.quorum_jwt_ttl_minutes) * 60
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user.user_id,
        "role": user.role,
        "name": user.name,
        "email": user.email,
        "iat": now,
        "exp": now + ttl,
    }
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(settings.quorum_jwt_secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> AuthUser:
    parts = token.split(".")
    if len(parts) != 3:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Malformed bearer token")
    h_b64, p_b64, s_b64 = parts
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    expected_sig = hmac.new(settings.quorum_jwt_secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    try:
        actual_sig = _b64url_decode(s_b64)
        payload = json.loads(_b64url_decode(p_b64).decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token encoding") from exc

    if not hmac.compare_digest(expected_sig, actual_sig):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token signature")

    if int(payload.get("exp", 0)) < int(time.time()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired")

    role = str(payload.get("role", ""))
    if role not in ROLE_HIERARCHY:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unknown token role")

    return AuthUser(
        user_id=str(payload["sub"]),
        role=role,
        name=str(payload.get("name") or payload["sub"]),
        email=payload.get("email"),
        authenticated=True,
    )


def authenticate_demo_account(username: str, passcode: str = "demo") -> AuthUser:
    acct = DEMO_ACCOUNTS.get(username.strip())
    if not acct or passcode != acct["passcode"]:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    return AuthUser(
        user_id=str(acct["user_id"]),
        role=str(acct["role"]),
        name=str(acct["name"]),
        email=acct["email"],
        authenticated=True,
    )


def get_current_user(request: Request) -> AuthUser:
    auth_header = request.headers.get("Authorization", "").strip()
    if auth_header:
        if not auth_header.lower().startswith("bearer "):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Expected Bearer token")
        token = auth_header[7:].strip()
        return decode_access_token(token)

    if settings.quorum_auth_required:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Obtain a token via POST /api/auth/login.",
        )

    # Open demo fallback when auth is not strictly required and no token was supplied
    return AuthUser(
        user_id="demo-operator",
        role="admin",
        name="Demo Operator",
        email=None,
        authenticated=False,
    )


def require_role(min_role: str) -> Callable[[AuthUser], AuthUser]:
    min_level = ROLE_HIERARCHY[min_role]

    def _dependency(user: AuthUser = Depends(get_current_user)) -> AuthUser:
        if ROLE_HIERARCHY.get(user.role, 0) < min_level:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{user.role}' lacks required permission '{min_role}'",
            )
        return user

    return _dependency
