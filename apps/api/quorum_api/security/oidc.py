from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException, status
from jwt import PyJWKClient

from quorum_api.config import settings


def hash_password(password: str, *, salt: str | None = None) -> str:
    salt_hex = salt or secrets.token_hex(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=bytes.fromhex(salt_hex),
        n=16384,
        r=8,
        p=1,
    )
    return f"scrypt${salt_hex}${dk.hex()}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    if not stored_hash or not stored_hash.startswith("scrypt$"):
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3:
        return False
    _, salt_hex, expected_hex = parts
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=bytes.fromhex(salt_hex),
        n=16384,
        r=8,
        p=1,
    )
    return hmac.compare_digest(dk.hex(), expected_hex)


@dataclass
class _LocalRSAKeypair:
    kid: str
    private_key: rsa.RSAPrivateKey
    public_jwk: dict[str, Any]


def _int_to_b64u(val: int) -> str:
    raw = val.to_bytes((val.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _generate_local_keypair() -> _LocalRSAKeypair:
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_nums = priv.public_key().public_numbers()
    kid = "quorum-local-dev-rs256-1"
    jwk = {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": kid,
        "n": _int_to_b64u(pub_nums.n),
        "e": _int_to_b64u(pub_nums.e),
    }
    return _LocalRSAKeypair(kid=kid, private_key=priv, public_jwk=jwk)


_LOCAL_KEYPAIR = _generate_local_keypair()
_JWK_CLIENTS: dict[str, PyJWKClient] = {}


def get_local_jwks() -> dict[str, Any]:
    return {"keys": [_LOCAL_KEYPAIR.public_jwk]}


def issue_local_oidc_tokens(
    *,
    user_id: str,
    subject: str,
    email: str,
    tenant_id: str,
    role: str,
    session_id: str,
    ttl_seconds: int | None = None,
) -> tuple[str, str, int]:
    if settings.quorum_env.lower().strip() == "production" or settings.quorum_oidc_mode != "local_dev":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Local development OIDC token issuer is disabled outside local_dev mode.",
        )
    ttl = ttl_seconds if ttl_seconds is not None else settings.quorum_jwt_ttl_seconds
    now = int(time.time())
    base_claims = {
        "iss": settings.quorum_oidc_issuer,
        "aud": settings.quorum_oidc_audience,
        "sub": subject,
        "uid": user_id,
        "email": email,
        "tenant_id": tenant_id,
        "role": role,
        "sid": session_id,
        "iat": now,
        "exp": now + ttl,
    }
    access_claims = {**base_claims, "token_use": "access"}
    id_claims = {**base_claims, "token_use": "id"}
    headers = {"kid": _LOCAL_KEYPAIR.kid}

    access_token = jwt.encode(access_claims, _LOCAL_KEYPAIR.private_key, algorithm="RS256", headers=headers)
    id_token = jwt.encode(id_claims, _LOCAL_KEYPAIR.private_key, algorithm="RS256", headers=headers)
    return access_token, id_token, ttl


def verify_oidc_jwt(token: str) -> dict[str, Any]:
    mode = settings.quorum_oidc_mode.lower().strip()
    try:
        if mode == "local_dev":
            if settings.quorum_env.lower().strip() == "production":
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Invalid production OIDC configuration.",
                )
            public_key = _LOCAL_KEYPAIR.private_key.public_key()
            claims = jwt.decode(
                token,
                public_key,
                algorithms=["RS256"],
                audience=settings.quorum_oidc_audience,
                issuer=settings.quorum_oidc_issuer,
            )
            return dict(claims)

        jwks_url = settings.quorum_oidc_jwks_url.strip()
        if not jwks_url:
            raise HTTPException(status_code=500, detail="QUORUM_OIDC_JWKS_URL not configured")
        jwk_client = _JWK_CLIENTS.get(jwks_url)
        if jwk_client is None:
            jwk_client = PyJWKClient(jwks_url)
            _JWK_CLIENTS[jwks_url] = jwk_client
        signing_key = jwk_client.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256", "ES256"],
            audience=settings.quorum_oidc_audience,
            issuer=settings.quorum_oidc_issuer,
        )
        return dict(claims)
    except HTTPException:
        raise
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid OIDC token") from exc
