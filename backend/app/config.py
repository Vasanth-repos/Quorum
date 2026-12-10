from __future__ import annotations

from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT_DIR = Path(__file__).resolve().parents[2]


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

    quorum_database_url: str = Field(default=f"sqlite:///{(ROOT_DIR / 'quorum.db').as_posix()}")
    quorum_checkpoint_db: str = Field(default=(ROOT_DIR / "quorum_checkpoints.db").as_posix())
    quorum_redis_url: str = ""

    quorum_policy_pack_path: str = Field(default=(ROOT_DIR / "policy_pack" / "quorum_demo.yaml").as_posix())
    quorum_kb_dir: str = Field(default=(ROOT_DIR / "kb").as_posix())

    quorum_auto_replacement_limit_inr: int = 2000
    quorum_dual_approval_limit_inr: int = 10000
    quorum_duplicate_window_hours: int = 48
    quorum_duplicate_similarity_threshold: float = 0.85


settings = Settings()
