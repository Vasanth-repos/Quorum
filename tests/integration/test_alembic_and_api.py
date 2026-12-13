from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from quorum_contracts import DependencyHealth
from sqlalchemy import create_engine, inspect

from quorum_api import routes_health
from quorum_api.config import settings
from tests.conftest import login_headers


def test_alembic_upgrade_and_downgrade_cycle(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "alembic_cycle.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setattr(settings, "quorum_database_url", db_url)

    alembic_ini = Path(__file__).resolve().parents[2] / "apps" / "api" / "alembic.ini"
    cfg = Config(str(alembic_ini))

    command.upgrade(cfg, "head")
    eng = create_engine(db_url)
    tables = set(inspect(eng).get_table_names())
    assert {"worker_jobs", "system_events", "alembic_version"}.issubset(tables)

    command.downgrade(cfg, "base")
    tables_after = set(inspect(eng).get_table_names())
    assert "worker_jobs" not in tables_after
    assert "system_events" not in tables_after
    eng.dispose()


def test_liveness_readiness_and_consistent_error_envelope(api_client, monkeypatch):
    live = api_client.get("/health/live", headers={"X-Correlation-ID": "corr-test-1"})
    assert live.status_code == 200
    assert live.headers["X-Correlation-ID"] == "corr-test-1"
    assert live.headers["X-Request-ID"]
    assert live.json()["status"] == "alive"

    # Simulate real dependency probe failure -> /health/ready must return 503
    monkeypatch.setattr(
        routes_health,
        "check_redis_health",
        lambda: DependencyHealth(name="redis", status="down", latency_ms=1.0, detail="down"),
    )
    monkeypatch.setattr(
        routes_health,
        "check_s3_health",
        lambda: DependencyHealth(name="object_storage", status="up", latency_ms=1.0),
    )
    not_ready = api_client.get("/health/ready")
    assert not_ready.status_code == 503
    assert not_ready.json()["status"] == "not_ready"

    # When all dependencies report up -> /health/ready returns 200
    monkeypatch.setattr(
        routes_health,
        "check_redis_health",
        lambda: DependencyHealth(name="redis", status="up", latency_ms=1.0),
    )
    ready = api_client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"

    headers = login_headers(api_client, username="admin1@quorum.local")

    # Consistent error envelope on 404 & 422
    not_found = api_client.get("/api/v1/system/worker-jobs/JOB-DOES-NOT-EXIST", headers=headers)
    assert not_found.status_code == 404
    err_body = not_found.json()
    assert err_body["error"]["code"] == "HTTP_404"
    assert err_body["error"]["request_id"]
    assert err_body["error"]["correlation_id"]

    bad_req = api_client.post(
        "/api/v1/system/worker-jobs", headers=headers, json={"job_type": "invalid_type"}
    )
    assert bad_req.status_code == 422
    assert bad_req.json()["error"]["code"] == "VALIDATION_ERROR"
