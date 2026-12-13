from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.config import settings
from app.services.auth import (
    DEMO_ACCOUNTS,
    AuthUser,
    authenticate_demo_account,
    create_access_token,
    get_current_user,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str
    passcode: str = "demo"


@router.post("/login")
def login(body: LoginRequest) -> dict[str, Any]:
    user = authenticate_demo_account(body.username, body.passcode)
    token = create_access_token(user)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "user_id": user.user_id,
            "role": user.role,
            "name": user.name,
            "email": user.email,
        },
    }


@router.get("/me")
def me(user: AuthUser = Depends(get_current_user)) -> dict[str, Any]:
    return {
        "user_id": user.user_id,
        "role": user.role,
        "name": user.name,
        "email": user.email,
        "authenticated": user.authenticated,
        "auth_required": settings.quorum_auth_required,
    }


@router.get("/accounts")
def list_demo_accounts() -> list[dict[str, Any]]:
    return [
        {
            "username": username,
            "role": acct["role"],
            "name": acct["name"],
            "email": acct["email"],
        }
        for username, acct in DEMO_ACCOUNTS.items()
    ]
