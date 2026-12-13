from __future__ import annotations

from tests.conftest import login_headers


def test_foundation_api_v1_and_worker_roundtrip_e2e(api_client):
    openapi = api_client.get("/api/v1/openapi.json")
    assert openapi.status_code == 200
    assert "/api/v1/system/worker-jobs" in openapi.json()["paths"]

    info = api_client.get("/api/v1/system/info")
    assert info.status_code == 200
    assert info.json()["api_prefix"] == "/api/v1"

    policies = api_client.get("/api/v1/system/policies")
    assert policies.status_code == 200
    assert policies.json()["policy_pack"] == "quorum-demo"

    # Unauthenticated worker-jobs call must be rejected with 401
    unauth = api_client.post("/api/v1/system/worker-jobs", json={"job_type": "echo", "payload": {}})
    assert unauth.status_code == 401

    headers = login_headers(api_client, username="admin1@quorum.local")

    # Enqueue and verify worker connectivity job (eager Celery execution in test fixture)
    resp = api_client.post(
        "/api/v1/system/worker-jobs",
        headers={**headers, "X-Correlation-ID": "e2e-corr-99"},
        json={"job_type": "echo", "payload": {"ping": "phase01"}},
    )
    assert resp.status_code == 202
    created = resp.json()
    assert created["status"] == "SUCCEEDED"
    assert created["correlation_id"] == "e2e-corr-99"
    assert created["result"]["echo"] == {"ping": "phase01"}

    fetched = api_client.get(f"/api/v1/system/worker-jobs/{created['job_id']}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "SUCCEEDED"
