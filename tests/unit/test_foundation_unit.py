from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from pydantic import ValidationError

from policies.loader import load_policy_pack
from quorum_api.config import ApiSettings
from quorum_api.logging import JsonLogFormatter, correlation_id_var, request_id_var
from quorum_contracts import ErrorDetail, ErrorResponse
from quorum_integrations import S3StorageClient, S3StorageConfig


def test_typed_settings_normalizes_postgres_url():
    s = ApiSettings(
        quorum_database_url="postgres://user:pass@localhost:5432/quorum",
        quorum_cors_origins="http://localhost:5173, http://127.0.0.1:5173",
    )
    assert s.quorum_database_url.startswith("postgresql+psycopg://")
    assert s.cors_origins_list() == ["http://localhost:5173", "http://127.0.0.1:5173"]


def test_json_log_formatter_includes_correlation_and_request_ids():
    c_tok = correlation_id_var.set("corr-123")
    r_tok = request_id_var.set("req-456")
    try:
        formatter = JsonLogFormatter(service_name="quorum-api")
        record = logging.LogRecord(
            name="quorum.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="hello",
            args=(),
            exc_info=None,
        )
        parsed = json.loads(formatter.format(record))
        assert parsed["service"] == "quorum-api"
        assert parsed["correlation_id"] == "corr-123"
        assert parsed["request_id"] == "req-456"
        assert parsed["message"] == "hello"
    finally:
        correlation_id_var.reset(c_tok)
        request_id_var.reset(r_tok)


def test_shared_error_contract_validation():
    err = ErrorResponse(
        error=ErrorDetail(
            code="HTTP_404",
            message="Not found",
            request_id="req-1",
            correlation_id="corr-1",
        )
    )
    assert err.error.code == "HTTP_404"
    with pytest.raises(ValidationError):
        ErrorDetail(code="X")  # type: ignore[call-arg]


def test_policies_loader_validates_quorum_demo_yaml():
    repo_root = Path(__file__).resolve().parents[2]
    pack = load_policy_pack(repo_root / "policies" / "quorum_demo.yaml")
    assert pack.policy_pack == "quorum-demo"
    assert len(pack.rules) >= 6


def test_s3_storage_client_handles_unreachable_endpoint():
    client = S3StorageClient(
        S3StorageConfig(
            endpoint_url="http://127.0.0.1:19999",
            bucket="quorum-test",
            access_key_id="test",
            secret_access_key="test",
        )
    )
    health = client.health_check()
    assert health.healthy is False
    assert health.name == "s3_storage"
