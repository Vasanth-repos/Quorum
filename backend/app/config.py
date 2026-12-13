from __future__ import annotations

import os
from pathlib import Path
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
IS_VERCEL = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))


def _default_policy_path() -> str:
    local_in_backend = BACKEND_DIR / "policy_pack" / "quorum_demo.yaml"
    if local_in_backend.exists():
        return local_in_backend.as_posix()
    return (ROOT_DIR / "policy_pack" / "quorum_demo.yaml").as_posix()


def _default_kb_dir() -> str:
    local_in_backend = BACKEND_DIR / "kb"
    if local_in_backend.exists():
        return local_in_backend.as_posix()
    return (ROOT_DIR / "kb").as_posix()


def _default_db_url() -> str:
    for env_key in ("QUORUM_DATABASE_URL", "DATABASE_URL", "POSTGRES_URL"):
        val = os.environ.get(env_key, "").strip()
        if val:
            if val.startswith("postgres://"):
                return val.replace("postgres://", "postgresql+psycopg://", 1)
            if val.startswith("postgresql://") and "+psycopg" not in val:
                return val.replace("postgresql://", "postgresql+psycopg://", 1)
            return val
    if IS_VERCEL:
        return "sqlite:////tmp/quorum.db"
    return f"sqlite:///{(ROOT_DIR / 'quorum.db').as_posix()}"


def _default_checkpoint_db() -> str:
    if IS_VERCEL:
        return "/tmp/quorum_checkpoints.db"
    return (ROOT_DIR / "quorum_checkpoints.db").as_posix()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    quorum_env: str = "development"
    quorum_llm_mode: str = "auto"  # auto | litellm | deterministic

    gemini_api_key: str = ""
    openai_api_key: str = ""
    anthropic_api_key: str = ""

    quorum_planner_model: str = "gemini/gemini-2.5-pro"
    quorum_worker_model: str = "gemini/gemini-2.5-flash"
    quorum_fallback_model: str = "openai/gpt-4o-mini"
    quorum_anthropic_model: str = "claude-3-5-sonnet-latest"

    quorum_database_url: str = Field(default_factory=_default_db_url)
    quorum_checkpoint_db: str = Field(default_factory=_default_checkpoint_db)
    quorum_redis_url: str = ""

    quorum_policy_pack_path: str = Field(default_factory=_default_policy_path)
    quorum_kb_dir: str = Field(default_factory=_default_kb_dir)

    # Auth, RBAC & CORS
    quorum_auth_required: bool = False
    quorum_jwt_secret: str = "quorum-dev-jwt-secret-change-in-production"
    quorum_jwt_ttl_minutes: int = 480
    quorum_cors_origins: str = "*"

    # Pluggable Enterprise Connectors (simulated | rest)
    quorum_enterprise_mode: str = "simulated"
    quorum_connector_base_url: str = ""
    quorum_connector_api_key: str = ""
    quorum_connector_hmac_secret: str = ""
    quorum_connector_timeout_s: float = 10.0
    quorum_connector_fallback_simulated: bool = True

    quorum_auto_replacement_limit_inr: int = 2000
    quorum_dual_approval_limit_inr: int = 10000
    quorum_duplicate_window_hours: int = 48
    quorum_duplicate_similarity_threshold: float = 0.85

    def cors_origins_list(self) -> list[str]:
        raw = (self.quorum_cors_origins or "*").strip()
        if raw == "*":
            return ["*"]
        return [o.strip() for o in raw.split(",") if o.strip()]

    @field_validator("quorum_database_url", mode="before")
    @classmethod
    def _normalize_pg_url(cls, v: str) -> str:
        if isinstance(v, str):
            if v.startswith("postgres://"):
                return v.replace("postgres://", "postgresql+psycopg://", 1)
            if v.startswith("postgresql://") and "+psycopg" not in v:
                return v.replace("postgresql://", "postgresql+psycopg://", 1)
        return v


settings = Settings()
