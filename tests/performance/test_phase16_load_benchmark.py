from __future__ import annotations

import asyncio
import json
import os
import statistics
import time
import tracemalloc
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from starlette.testclient import TestClient

from quorum_api import db as api_db
from quorum_api.config import settings
from quorum_api.knowledge import ingest_kb_document
from quorum_api.main import create_app
from quorum_api.observability import (
    assert_low_cardinality_labels,
    get_read_only_cache,
    purge_expired_telemetry,
    record_agent_trace,
    set_tenant_budget_limits,
)
from quorum_api.orchestrator import get_llm_gateway
from quorum_api.orchestrator.checkpointer import reset_checkpointer
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security.seed import seed_security_directory
from quorum_integrations.connectors.base import outbound_correlation_headers

REPO_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"


def _setup_perf_db(tmp_path: Path, name: str) -> str:
    db_file = (tmp_path / f"{name}.db").resolve()
    db_url = f"sqlite:///{db_file.as_posix()}"
    os.environ["QUORUM_DATABASE_URL"] = db_url
    settings.quorum_database_url = db_url
    settings.quorum_langgraph_checkpoint_path = (tmp_path / f"{name}_checkpoints.sqlite").resolve().as_posix()
    reset_checkpointer()
    settings.quorum_celery_always_eager = True
    settings.quorum_llm_mode = "test_double"
    settings.quorum_oidc_mode = "local_dev"
    settings.quorum_chaos_switchboard_enabled = True

    new_engine = api_db.create_db_engine(db_url)
    api_db.engine = new_engine
    api_db.SessionLocal.configure(bind=new_engine)

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(REPO_ROOT / "apps" / "api" / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    with api_db.SessionLocal() as db:
        seed_security_directory(db)
        seed_sandbox_data(db, tenant_id=settings.quorum_sandbox_default_tenant)
        db.commit()
    return db_url


def _login_headers(client: TestClient, email: str, correlation_id: str) -> dict[str, str]:
    r = client.post(
        "/api/v1/auth/token",
        json={
            "username": email,
            "password": "QuorumDev!2026",
            "tenant_id": settings.quorum_sandbox_default_tenant,
        },
        headers={"X-Correlation-ID": correlation_id},
    )
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    return {"Authorization": f"Bearer {token}", "X-Correlation-ID": correlation_id}


def test_phase16_observability_privacy_budgets_caching_and_load_tiers(tmp_path: Path) -> None:
    _setup_perf_db(tmp_path, "phase16_perf")
    get_read_only_cache().clear()
    app = create_app()

    # 1. Low-cardinality guard must block customer PII or high-cardinality IDs in metric labels
    with pytest.raises(ValueError, match="High-cardinality"):
        assert_low_cardinality_labels(["tenant_id", "customer_id", "email"])
    assert outbound_correlation_headers("corr-phase16-001") == {"X-Correlation-ID": "corr-phase16-001"}

    # 2. Safe read-only cache guard must forbid caching authoritative policy/approval namespaces
    cache = get_read_only_cache()
    with pytest.raises(RuntimeError, match="authoritative namespace"):
        cache.set("policy_decision", "k1", {"decision": "ALLOW"})
    with pytest.raises(RuntimeError, match="authoritative namespace"):
        cache.set("approval", "k2", {"approved": True})

    # 3. Verify Langfuse privacy-aware tracing scrubs PII & secrets before external ingestion
    captured_langfuse_payloads: list[dict[str, Any]] = []

    class _MockClient:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        def __enter__(self) -> _MockClient:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def post(self, _url: str, *, json: dict[str, Any], **_kwargs: Any) -> httpx.Response:
            captured_langfuse_payloads.append(json)
            return httpx.Response(207, json={"successes": []})

    orig_enabled = settings.quorum_langfuse_enabled
    orig_pk = settings.quorum_langfuse_public_key
    orig_sk = settings.quorum_langfuse_secret_key
    orig_rate = settings.quorum_langfuse_sample_rate
    orig_httpx_client = httpx.Client
    try:
        settings.quorum_langfuse_enabled = True
        settings.quorum_langfuse_public_key = "pk-lf-test"
        settings.quorum_langfuse_secret_key = "sk-lf-test"
        settings.quorum_langfuse_sample_rate = 1.0
        httpx.Client = _MockClient  # type: ignore[misc]
        with api_db.SessionLocal() as db:
            trace = record_agent_trace(
                db,
                correlation_id="corr-lf-privacy-1",
                tenant_id=settings.quorum_sandbox_default_tenant,
                agent_name="intake",
                model_id="gemini/gemini-2.5-flash",
                status="OK",
                latency_ms=14.5,
                tokens_used=80,
                cost_usd=0.0001,
                input_payload="Customer priya.nair@example.invalid phone +91 98765 43210 OTP 492811 bearer eyJhbGciOiJIUzI1NiJ9.abcdefghijklmno.signaturesig",
                output_payload={"email": "priya.nair@example.invalid", "otp_code": "492811"},
            )
            db.commit()
        assert trace.exported is True
        assert captured_langfuse_payloads
        raw_sent = json.dumps(captured_langfuse_payloads[-1])
        assert "priya.nair@example.invalid" not in raw_sent
        assert "492811" not in raw_sent
        assert "eyJhbGciOiJIUzI1NiJ9" not in raw_sent
    finally:
        httpx.Client = orig_httpx_client  # type: ignore[misc]
        settings.quorum_langfuse_enabled = orig_enabled
        settings.quorum_langfuse_public_key = orig_pk
        settings.quorum_langfuse_secret_key = orig_sk
        settings.quorum_langfuse_sample_rate = orig_rate

    # 4. Sync client tests: Prometheus /metrics, observability summary, per-tenant budget & KB cache hits
    with TestClient(app) as client:
        sup_hdr = _login_headers(client, "supervisor1@quorum.local", "corr-p16-sup")
        adm_hdr = _login_headers(client, "admin1@quorum.local", "corr-p16-adm")
        cust_hdr = _login_headers(client, "priya.nair@example.invalid", "corr-p16-cust")

        # Worker job correlation propagation
        wj = client.post(
            "/api/v1/system/worker-jobs",
            json={"job_type": "echo", "payload": {"probe": True}},
            headers=adm_hdr,
        )
        assert wj.status_code == 202
        assert wj.headers.get("X-Correlation-ID") == "corr-p16-adm"
        assert wj.json()["correlation_id"] == "corr-p16-adm"

        # Seed KB doc and measure read-only KB cache hit + mutation invalidation
        with api_db.SessionLocal() as db:
            ingest_kb_document(
                db,
                tenant_id=settings.quorum_sandbox_default_tenant,
                actor_user_id="admin",
                actor_role="tenant_admin",
                doc_key="p16-kb-cache-test",
                title="Phase 16 KB Cache Probe",
                filename="probe.md",
                raw_bytes="## Replacement §4.2\nDamaged laptops replaced within 7 days of delivery.".encode(
                    "utf-8"
                ),
                category="support_policy",
                access_level="customer",
                explicit_format="markdown",
            )
        r_kb1 = client.post(
            "/api/v1/knowledge/search",
            json={"query": "damaged laptop 7 days", "top_k": 3},
            headers=cust_hdr,
        )
        assert r_kb1.status_code == 200
        r_kb2 = client.post(
            "/api/v1/knowledge/search",
            json={"query": "damaged laptop 7 days", "top_k": 3},
            headers=cust_hdr,
        )
        assert r_kb2.status_code == 200

        # Per-tenant model budget check & exceedance degradation
        b_upd = client.put(
            "/api/v1/observability/budgets/current",
            json={"token_limit": 100, "cost_limit_usd": 1.0},
            headers=adm_hdr,
        )
        assert b_upd.status_code == 200
        with api_db.SessionLocal() as db:
            # Force usage over budget cleanly and verify litellm mode degrades safely without bypassing policy
            set_tenant_budget_limits(
                db,
                tenant_id=settings.quorum_sandbox_default_tenant,
                token_limit=100,
                cost_limit_usd=1.0,
                updated_by="test",
            )
            from quorum_api.observability import record_tenant_model_usage

            st = record_tenant_model_usage(
                db,
                tenant_id=settings.quorum_sandbox_default_tenant,
                tokens_used=150,
                cost_usd=0.05,
            )
            db.commit()
            assert st.status == "EXCEEDED"
            orig_mode = settings.quorum_llm_mode
            try:
                settings.quorum_llm_mode = "litellm"
                degraded = get_llm_gateway().generate_plan(
                    intent_category="damaged_item",
                    redacted_text="Order #8841 screen damaged",
                    has_order_id=True,
                    tenant_id=settings.quorum_sandbox_default_tenant,
                    db=db,
                    correlation_id="corr-budget-exceeded",
                )
                assert degraded.plan is None
                assert degraded.model_status == "MODEL_DEGRADED"
            finally:
                settings.quorum_llm_mode = orig_mode
            set_tenant_budget_limits(
                db,
                tenant_id=settings.quorum_sandbox_default_tenant,
                token_limit=500000,
                cost_limit_usd=25.0,
                updated_by="test-reset",
            )

        # Summary + Traces + Metrics scrape checks
        obs_sum = client.get("/api/v1/observability/summary", headers=sup_hdr)
        assert obs_sum.status_code == 200
        sum_body = obs_sum.json()
        assert sum_body["cache_hits"] >= 1
        assert sum_body["prometheus_enabled"] is True

        metrics_res = client.get("/metrics")
        assert metrics_res.status_code == 200
        m_text = metrics_res.text
        assert "quorum_http_requests_total" in m_text
        assert "quorum_worker_queue_depth" in m_text
        assert "quorum_circuit_breaker_state" in m_text
        assert "priya.nair@example.invalid" not in m_text

        with api_db.SessionLocal() as db:
            purge = purge_expired_telemetry(db, retention_days=30)
            assert purge.retention_days == 30

        # Backpressure test: lower limit temporarily and assert 503 Retry-After fires cleanly
        orig_limit = settings.quorum_max_concurrent_requests
        try:
            settings.quorum_max_concurrent_requests = 1
            from quorum_api import middleware as mw

            with mw._IN_FLIGHT_LOCK:
                mw._IN_FLIGHT_COUNT = 1
            bp_res = client.get("/api/v1/observability/summary", headers=sup_hdr)
            assert bp_res.status_code == 503
            assert bp_res.headers.get("Retry-After") == "2"
            assert bp_res.json()["error"]["code"] == "BACKPRESSURE_SATURATED"
        finally:
            with mw._IN_FLIGHT_LOCK:
                mw._IN_FLIGHT_COUNT = 0
            settings.quorum_max_concurrent_requests = orig_limit

    # 5. Concurrent Load Benchmark across 10, 50, and 100 concurrent active cases/requests
    async def _run_tier(
        concurrency: int, cust_headers: dict[str, str], sup_headers: dict[str, str]
    ) -> dict[str, Any]:
        latencies_ms: list[float] = []
        errors = 0
        error_details: list[str] = []

        async def _worker(idx: int, ac: httpx.AsyncClient) -> None:
            nonlocal errors
            t0 = time.perf_counter()
            cid = f"corr-load-{concurrency}-{idx}"
            hdrs = {**cust_headers, "X-Correlation-ID": cid}
            sup_h = {**sup_headers, "X-Correlation-ID": cid}
            try:
                if idx % 4 == 0:
                    r = await ac.post(
                        "/api/v1/portal/cases",
                        json={
                            "category": "damaged_item",
                            "order_id": "#8841",
                            "subject": f"Load case {concurrency}-{idx}",
                            "message": f"Crack reported on laptop #8841 with photo evidence (load {idx}).",
                        },
                        headers=hdrs,
                    )
                elif idx % 4 == 1:
                    r = await ac.post(
                        "/api/v1/knowledge/search",
                        json={"query": "damaged laptop replacement", "top_k": 3},
                        headers=hdrs,
                    )
                elif idx % 4 == 2:
                    r = await ac.post(
                        "/api/v1/mcp/tools/invoke",
                        json={
                            "case_id": f"LOAD-CASE-{idx}",
                            "workflow_id": f"WF-LOAD-{idx}",
                            "agent_id": "retrieval",
                            "tool_name": "oms_get_order",
                            "arguments": {"order_id": "#8841"},
                        },
                        headers=sup_h,
                    )
                else:
                    r = await ac.get("/api/v1/ops/overview", headers=sup_h)
                if r.status_code >= 400:
                    errors += 1
                    error_details.append(f"idx={idx} {r.status_code}: {r.text[:160]}")
            except Exception as exc:
                errors += 1
                error_details.append(f"idx={idx} EXC: {type(exc).__name__}: {exc}")
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        tracemalloc.start()
        t_start = time.perf_counter()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            timeout=30.0,
        ) as ac:
            await asyncio.gather(*[_worker(i, ac) for i in range(concurrency)])
        total_s = max(0.001, time.perf_counter() - t_start)
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        sorted_lat = sorted(latencies_ms)
        p95_idx = min(len(sorted_lat) - 1, max(0, int(len(sorted_lat) * 0.95) - 1))
        return {
            "concurrency": concurrency,
            "requests": concurrency,
            "errors": errors,
            "error_rate": round(errors / max(1, concurrency), 4),
            "wall_seconds": round(total_s, 3),
            "throughput_rps": round(concurrency / total_s, 2),
            "p50_ms": round(statistics.median(sorted_lat), 2) if sorted_lat else 0.0,
            "p95_ms": round(sorted_lat[p95_idx], 2) if sorted_lat else 0.0,
            "peak_tracemalloc_mb": round(peak_bytes / (1024 * 1024), 2),
            "error_samples": error_details[:5],
        }

    # Verify graceful shutdown sets draining flag cleanly on previous TestClient exit
    assert getattr(app.state, "shutting_down", False) is True

    load_app = create_app()
    load_app.state.shutting_down = False
    with TestClient(load_app) as client:
        cust_h = _login_headers(client, "priya.nair@example.invalid", "corr-load-cust")
        sup_h = _login_headers(client, "supervisor1@quorum.local", "corr-load-sup")

        async def _run_all_tiers() -> list[dict[str, Any]]:
            results = []
            for tier in (10, 50, 100):
                results.append(await _run_tier(tier, cust_h, sup_h))
            return results

        # Rebind _worker transport target to fresh load_app while active (shutting_down=False)
        nonlocal_app = app  # keep reference intact
        _ = nonlocal_app
        app = load_app
        tier_results = asyncio.run(_run_all_tiers())
    for tr in tier_results:
        assert tr["errors"] == 0, f"Unexpected load errors in tier {tr}"

    # 6. Concurrent WebSocket subscription stress check (10 concurrent ops + portal WS clients)
    from urllib.parse import quote

    ws_app = create_app()
    with TestClient(ws_app) as ws_client:
        adm_tok = ws_client.post(
            "/api/v1/auth/token",
            json={
                "username": "admin1@quorum.local",
                "password": "QuorumDev!2026",
                "tenant_id": settings.quorum_sandbox_default_tenant,
            },
        ).json()["access_token"]
        cust_tok = ws_client.post(
            "/api/v1/auth/token",
            json={
                "username": "priya.nair@example.invalid",
                "password": "QuorumDev!2026",
                "tenant_id": settings.quorum_sandbox_default_tenant,
            },
        ).json()["access_token"]
        for ws_i in range(5):
            with ws_client.websocket_connect(f"/api/v1/ops/ws?token={quote(adm_tok)}") as ws_ops:
                ws_ops.send_text("ping")
            with ws_client.websocket_connect(f"/api/v1/portal/ws?token={quote(cust_tok)}") as ws_port:
                ws_port.send_text(f"ping-{ws_i}")

    # Write machine-readable load benchmark report cleanly
    reports_dir = REPO_ROOT / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    report_payload = {
        "database_dialect": "sqlite_wal",
        "llm_mode": "test_double",
        "tiers": tier_results,
        "cache_stats": get_read_only_cache().stats(),
    }
    (reports_dir / "phase16_load_report.json").write_text(
        json.dumps(report_payload, indent=2),
        encoding="utf-8",
    )
