from __future__ import annotations

import os
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

API_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = API_DIR.parents[1]


def _default_policy_path() -> str:
    return (REPO_ROOT / "policies" / "quorum_demo.yaml").as_posix()


def _default_db_url() -> str:
    for key in ("QUORUM_DATABASE_URL", "DATABASE_URL"):
        val = os.environ.get(key, "").strip()
        if val:
            return val
    return f"sqlite:///{(REPO_ROOT / 'quorum_phase01.db').as_posix()}"


class ApiSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    quorum_env: str = "development"
    quorum_service_name: str = "quorum-api"
    quorum_version: str = "0.1.0"
    quorum_log_level: str = "INFO"

    quorum_database_url: str = Field(default_factory=_default_db_url)
    quorum_redis_url: str = "redis://localhost:6379/0"
    quorum_celery_broker_url: str = ""
    quorum_celery_result_backend: str = ""
    quorum_celery_always_eager: bool = False

    quorum_s3_endpoint_url: str = "http://localhost:9000"
    quorum_s3_bucket: str = "quorum-artifacts"
    quorum_s3_access_key_id: str = "minioadmin"
    quorum_s3_secret_access_key: str = "minioadmin"
    quorum_s3_region: str = "us-east-1"

    quorum_cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    quorum_policy_pack_path: str = Field(default_factory=_default_policy_path)
    quorum_sandbox_enabled: bool = True
    quorum_sandbox_default_tenant: str = "sandbox-default"

    # Phase 03: OIDC, RBAC, Session, CSRF, OTP, Privacy & Limits
    quorum_oidc_mode: str = "local_dev"  # local_dev | oidc
    quorum_oidc_issuer: str = "https://auth.quorum.local"
    quorum_oidc_audience: str = "quorum-api"
    quorum_oidc_jwks_url: str = ""
    quorum_jwt_ttl_seconds: int = 3600
    quorum_otp_hmac_secret: str = "dev-otp-hmac-secret-override-in-prod"
    quorum_otp_ttl_seconds: int = 300
    quorum_otp_rate_limit_max: int = 3
    quorum_otp_rate_limit_window_seconds: int = 300
    quorum_max_request_bytes: int = 12 * 1024 * 1024
    quorum_max_attachment_bytes: int = 10 * 1024 * 1024
    quorum_session_cookie_name: str = "quorum_session"
    quorum_cookie_secure: bool = False

    # Phase 04: Omnichannel Intake, Classification, Duplicate Detection & SLA
    quorum_duplicate_window_hours: int = 48
    quorum_duplicate_auto_merge_threshold: float = 0.85
    quorum_duplicate_review_threshold: float = 0.35
    quorum_classifier_confidence_threshold: float = 0.45
    quorum_sla_first_response_minutes: int = 30
    quorum_sla_p1_hours: int = 4
    quorum_sla_p2_hours: int = 8
    quorum_sla_p3_hours: int = 24
    quorum_sla_p4_hours: int = 48

    # Phase 05: Knowledge Base, Embeddings, Hybrid Search & Retrieval Agent
    quorum_embedding_provider: str = "local_deterministic"  # local_deterministic | openai_compatible
    quorum_embedding_dimensions: int = 64
    quorum_embedding_api_url: str = ""
    quorum_embedding_api_key: str = ""
    quorum_embedding_model: str = "text-embedding-3-small"
    quorum_kb_chunk_max_chars: int = 900
    quorum_kb_chunk_overlap_chars: int = 120
    quorum_fact_freshness_max_seconds: int = 86400 * 30
    quorum_material_conflict_amount_minor: int = 10000  # INR 100.00 in minor units

    # Phase 06: Deterministic Policy Engine & Cryptographic Approval Credentials
    quorum_policy_decision_ttl_seconds: int = 3600
    quorum_approval_ttl_seconds: int = 7200
    quorum_approval_hmac_secret: str = "dev-approval-hmac-secret-override-in-prod"
    quorum_synthetic_policy_pack_path: str = Field(
        default_factory=lambda: (REPO_ROOT / "policies" / "quorum_synthetic_v1.yaml").as_posix()
    )

    # Phase 07: Secure MCP Tool Gateway
    quorum_mcp_gateway_hmac_secret: str = "dev-mcp-gateway-secret-override-in-prod"
    quorum_require_mcp_gateway_for_writes: bool = False

    # Phase 08: Multi-Agent LangGraph Orchestrator & LiteLLM Free-Tier Routing
    quorum_llm_mode: str = "litellm"  # litellm | test_double
    gemini_api_key: str = ""
    quorum_planner_model: str = "gemini/gemini-4-hydrogen"
    quorum_worker_model: str = "gemini/gemini-3.5-flash-lite"
    quorum_fallback_model: str = "gemini/gemini-3.1-flash-lite"
    quorum_orchestrator_model: str = "gemini/gemini-4-hydrogen"
    quorum_policy_verifier_model: str = "gemini/gemini-4-hydrogen"
    quorum_retrieval_model: str = "gemini/gemini-3.8-flash"
    quorum_executor_model: str = "gemini/gemini-3.8-flash"
    quorum_verifier_model: str = "gemini/gemini-3.8-flash"
    quorum_communicator_model: str = "gemini/gemini-3.5-flash-lite"
    quorum_intake_model: str = "gemini/gemini-3.5-flash-lite"
    quorum_classifier_model: str = "gemini/gemini-3.5-flash-lite"
    quorum_workflow_max_replans: int = 2
    quorum_workflow_deadline_seconds: int = 120
    quorum_workflow_token_budget: int = 16000
    quorum_workflow_tool_call_budget: int = 12
    quorum_langgraph_checkpoint_path: str = ""

    # Phase 10: Independent Outcome Verification & Proof Ledger
    quorum_verification_poll_max_attempts: int = 3
    quorum_verification_poll_interval_ms: int = 10
    quorum_audit_checkpoint_interval: int = 5
    quorum_audit_anchor_hmac_secret: str = "dev-audit-anchor-hmac-secret-override-in-prod"
    quorum_audit_anchor_path: str = ""

    # Phase 11: Reliability, Recovery & Isolated Chaos Switchboard (disabled in production)
    quorum_retry_max_attempts: int = 3
    quorum_retry_base_delay_ms: int = 10
    quorum_retry_max_delay_ms: int = 80
    quorum_cb_failure_threshold: int = 3
    quorum_cb_recovery_timeout_seconds: int = 30
    quorum_adapter_concurrency_limit: int = 32
    quorum_chaos_switchboard_enabled: bool = False

    # Phase 14: Enterprise Integration Framework (Encrypted Vault, Webhooks & Timeouts)
    quorum_connector_encryption_key: str = "dev-connector-encryption-key-override-in-prod"
    quorum_webhook_replay_window_seconds: int = 300
    quorum_connector_http_timeout_seconds: float = 10.0

    # Phase 16: Production Observability, Langfuse, Prometheus & Performance Tuning
    quorum_metrics_enabled: bool = True
    quorum_langfuse_enabled: bool = False
    quorum_langfuse_host: str = "https://cloud.langfuse.com"
    quorum_langfuse_public_key: str = ""
    quorum_langfuse_secret_key: str = ""
    quorum_langfuse_sample_rate: float = 1.0
    quorum_langfuse_flush_batch_size: int = 20
    quorum_telemetry_retention_days: int = 30
    quorum_tenant_daily_token_budget: int = 500_000
    quorum_tenant_daily_cost_budget_usd: float = 25.0
    quorum_budget_alert_ratio: float = 0.85
    quorum_db_pool_size: int = 20
    quorum_db_max_overflow: int = 40
    quorum_db_pool_timeout_seconds: int = 30
    quorum_db_pool_recycle_seconds: int = 1800
    quorum_max_concurrent_requests: int = 200
    quorum_kb_cache_ttl_seconds: int = 60
    quorum_kb_cache_maxsize: int = 256
    quorum_shutdown_drain_seconds: float = 5.0

    def validate_production_posture(self) -> None:
        if self.quorum_env.lower().strip() == "production":
            if self.quorum_oidc_mode.lower().strip() != "oidc":
                raise RuntimeError("Production environment requires QUORUM_OIDC_MODE=oidc")
            if not self.quorum_oidc_jwks_url.strip():
                raise RuntimeError("Production environment requires QUORUM_OIDC_JWKS_URL")
            if self.quorum_otp_hmac_secret == "dev-otp-hmac-secret-override-in-prod":
                raise RuntimeError("Production environment requires a non-default QUORUM_OTP_HMAC_SECRET")
            if self.quorum_approval_hmac_secret == "dev-approval-hmac-secret-override-in-prod":
                raise RuntimeError(
                    "Production environment requires a non-default QUORUM_APPROVAL_HMAC_SECRET"
                )
            if self.quorum_audit_anchor_hmac_secret == "dev-audit-anchor-hmac-secret-override-in-prod":
                raise RuntimeError(
                    "Production environment requires a non-default QUORUM_AUDIT_ANCHOR_HMAC_SECRET"
                )
            if self.quorum_chaos_switchboard_enabled:
                raise RuntimeError("Chaos fault injection must remain disabled in production")
            if self.quorum_connector_encryption_key == "dev-connector-encryption-key-override-in-prod":
                raise RuntimeError(
                    "Production environment requires a non-default QUORUM_CONNECTOR_ENCRYPTION_KEY"
                )
            if "*" in self.cors_origins_list():
                raise RuntimeError("Wildcard CORS origins are forbidden in production")
            if not self.quorum_cookie_secure:
                raise RuntimeError("Production environment requires QUORUM_COOKIE_SECURE=true")

    @field_validator("quorum_database_url", mode="before")
    @classmethod
    def _normalize_pg_url(cls, value: str) -> str:
        if isinstance(value, str):
            if value.startswith("postgres://"):
                return value.replace("postgres://", "postgresql+psycopg://", 1)
            if value.startswith("postgresql://") and "+psycopg" not in value:
                return value.replace("postgresql://", "postgresql+psycopg://", 1)
        return value

    @field_validator("quorum_policy_pack_path", mode="after")
    @classmethod
    def _resolve_policy_path(cls, value: str) -> str:
        p = Path(value)
        if not p.is_absolute():
            candidate = REPO_ROOT / p
            if candidate.exists():
                return candidate.as_posix()
            fallback = REPO_ROOT / "policies" / "quorum_demo.yaml"
            if fallback.exists():
                return fallback.as_posix()
        return value

    @property
    def effective_celery_broker_url(self) -> str:
        return self.quorum_celery_broker_url.strip() or self.quorum_redis_url

    @property
    def effective_celery_result_backend(self) -> str:
        return self.quorum_celery_result_backend.strip() or self.quorum_redis_url

    def cors_origins_list(self) -> list[str]:
        raw = (self.quorum_cors_origins or "").strip()
        if raw == "*":
            return ["*"]
        return [item.strip() for item in raw.split(",") if item.strip()]


settings = ApiSettings()
