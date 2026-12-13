from __future__ import annotations

import os
import tempfile
from pathlib import Path

_TMP_DIR = Path(tempfile.mkdtemp(prefix="quorum_phase01_test_"))
os.environ["QUORUM_DATABASE_URL"] = f"sqlite:///{(_TMP_DIR / 'phase01.db').as_posix()}"
os.environ["QUORUM_CELERY_ALWAYS_EAGER"] = "true"
os.environ["QUORUM_ENV"] = "test"

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from quorum_api.db import SessionLocal  # noqa: E402
from quorum_api.main import create_app  # noqa: E402
from quorum_api.security.seed import seed_security_directory  # noqa: E402


@pytest.fixture(scope="session")
def migrated_db() -> Path:
    alembic_ini = Path(__file__).resolve().parents[1] / "apps" / "api" / "alembic.ini"
    cfg = Config(str(alembic_ini))
    command.upgrade(cfg, "head")
    with SessionLocal() as db:
        seed_security_directory(db)
    return _TMP_DIR / "phase01.db"


@pytest.fixture(scope="session")
def api_client(migrated_db: Path):
    app = create_app()
    with TestClient(app) as client:
        yield client


def login_headers(
    client: TestClient,
    *,
    username: str = "admin1@quorum.local",
    password: str = "QuorumDev!2026",
    tenant_id: str = "sandbox-default",
) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/token",
        json={"username": username, "password": password, "tenant_id": tenant_id},
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
