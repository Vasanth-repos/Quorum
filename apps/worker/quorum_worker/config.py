from __future__ import annotations

import os
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

WORKER_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = WORKER_DIR.parents[1]


def _default_db_url() -> str:
    for key in ("QUORUM_DATABASE_URL", "DATABASE_URL"):
        val = os.environ.get(key, "").strip()
        if val:
            return val
    return f"sqlite:///{(REPO_ROOT / 'quorum_phase01.db').as_posix()}"


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    quorum_service_name: str = "quorum-worker"
    quorum_log_level: str = "INFO"
    quorum_database_url: str = Field(default_factory=_default_db_url)
    quorum_redis_url: str = "redis://localhost:6379/0"
    quorum_celery_broker_url: str = ""
    quorum_celery_result_backend: str = ""
    quorum_celery_always_eager: bool = False

    @field_validator("quorum_database_url", mode="before")
    @classmethod
    def _normalize_pg_url(cls, value: str) -> str:
        if isinstance(value, str):
            if value.startswith("postgres://"):
                return value.replace("postgres://", "postgresql+psycopg://", 1)
            if value.startswith("postgresql://") and "+psycopg" not in value:
                return value.replace("postgresql://", "postgresql+psycopg://", 1)
        return value

    @property
    def effective_broker_url(self) -> str:
        return self.quorum_celery_broker_url.strip() or self.quorum_redis_url

    @property
    def effective_result_backend(self) -> str:
        return self.quorum_celery_result_backend.strip() or self.quorum_redis_url


worker_settings = WorkerSettings()
