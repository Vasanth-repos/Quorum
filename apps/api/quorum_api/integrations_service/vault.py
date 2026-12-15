from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, status

from quorum_api.config import settings

FORBIDDEN_OVERBROAD_SCOPES = frozenset(
    {"*", "admin", "read_all_orders", "write_all", "refunds:write", "payments:write"}
)


def _derive_fernet() -> Fernet:
    digest = hashlib.sha256(settings.quorum_connector_encryption_key.encode("utf-8")).digest()
    key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


def encrypt_credentials(credentials: dict[str, Any]) -> str:
    serialized = json.dumps(credentials, sort_keys=True, separators=(",", ":")).encode("utf-8")
    token = _derive_fernet().encrypt(serialized).decode("utf-8")
    return f"enc:v1:{token}"


def decrypt_credentials(encrypted_blob: str | None) -> dict[str, Any]:
    if not encrypted_blob:
        return {}
    if not encrypted_blob.startswith("enc:v1:"):
        raise ValueError("Unsupported encrypted credential envelope version")
    token = encrypted_blob.removeprefix("enc:v1:").encode("utf-8")
    try:
        raw = _derive_fernet().decrypt(token).decode("utf-8")
    except InvalidToken as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to decrypt connector credentials with current vault key",
        ) from exc
    data = json.loads(raw)
    return dict(data) if isinstance(data, dict) else {}


def build_credential_hints(credentials: dict[str, Any]) -> dict[str, str]:
    hints: dict[str, str] = {}
    for k, v in credentials.items():
        if v is None:
            continue
        text = str(v)
        if not text:
            continue
        if len(text) <= 6:
            hints[k] = "***"
        else:
            hints[k] = f"{text[:3]}***{text[-4:]}"
    return hints


def validate_least_privilege_scopes(granted_scopes: list[str]) -> None:
    bad = [s for s in granted_scopes if s.strip().lower() in FORBIDDEN_OVERBROAD_SCOPES]
    if bad:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Over-broad credential scopes rejected ({bad}); Quorum enforces least-privilege "
                "provider scopes and prohibits automatic refund disbursement scopes."
            ),
        )


def validate_environment_isolation(
    *,
    tenant_id: str,
    provider: str,
    environment_mode: str,
    credentials: dict[str, Any],
) -> None:
    if environment_mode == "production" and tenant_id == settings.quorum_sandbox_default_tenant:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sandbox default tenant cannot configure or store production connector credentials.",
        )
    if environment_mode == "production" and settings.quorum_env.lower().strip() != "production":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Production connector credentials cannot be activated inside non-production environments.",
        )

    secret_values = [str(v) for v in credentials.values() if v is not None]
    if environment_mode == "sandbox":
        for val in secret_values:
            if val.startswith(("rk_live_", "sk_live_", "EZAK")):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Sandbox {provider} connector rejected live-mode credential prefix; "
                        "sandbox and production credentials must remain isolated."
                    ),
                )
    else:
        for val in secret_values:
            if val.startswith(("rk_test_", "sk_test_", "EZTK")):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(f"Production {provider} connector rejected test/sandbox credential prefix."),
                )
