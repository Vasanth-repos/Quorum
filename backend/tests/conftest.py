from __future__ import annotations

import os
import tempfile
from pathlib import Path

# Point DB & checkpoint paths to temporary isolated files before importing app modules
_TMP_DIR = tempfile.mkdtemp(prefix="quorum_test_")
os.environ["QUORUM_DATABASE_URL"] = f"sqlite:///{Path(_TMP_DIR, 'test_quorum.db').as_posix()}"
os.environ["QUORUM_CHECKPOINT_DB"] = str(Path(_TMP_DIR, "test_checkpoints.db"))
os.environ["QUORUM_LLM_MODE"] = "deterministic"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db.seed import seed_enterprise_data  # noqa: E402
from app.db.session import init_db, session_scope  # noqa: E402
from app.main import app  # noqa: E402
from app.services.chaos import chaos_board  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_chaos_each_test():
    chaos_board.reset()
    yield
    chaos_board.reset()


@pytest.fixture(scope="session")
def client():
    init_db()
    with session_scope() as db:
        seed_enterprise_data(db)
    with TestClient(app) as c:
        yield c
