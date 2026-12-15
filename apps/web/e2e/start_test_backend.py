from __future__ import annotations

import os
import tempfile
from pathlib import Path

import uvicorn
from alembic import command
from alembic.config import Config

REPO_ROOT = Path(__file__).resolve().parents[3]
TMP_DIR = Path(__file__).resolve().parent / ".tmp"
TMP_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = TMP_DIR / "phase12_e2e.db"
CKPT_PATH = TMP_DIR / "phase12_e2e_checkpoints.sqlite"
OUTBOX_PATH = TMP_DIR / "otp_outbox.json"
ANCHOR_PATH = TMP_DIR / "phase12_e2e_anchors.ndjson"

for f in (DB_PATH, CKPT_PATH, OUTBOX_PATH, ANCHOR_PATH):
    if f.exists():
        f.unlink()

os.environ["QUORUM_ENV"] = "development"
os.environ["QUORUM_DATABASE_URL"] = f"sqlite:///{DB_PATH.as_posix()}"
os.environ["QUORUM_LANGGRAPH_CHECKPOINT_PATH"] = str(CKPT_PATH)
os.environ["QUORUM_LLM_MODE"] = "test_double"
os.environ["QUORUM_DEV_OTP_OUTBOX_FILE"] = str(OUTBOX_PATH)
os.environ["QUORUM_AUDIT_ANCHOR_PATH"] = str(ANCHOR_PATH)
os.environ["QUORUM_CORS_ORIGINS"] = "http://127.0.0.1:5174,http://localhost:5174"

from quorum_api.db import SessionLocal  # noqa: E402
from quorum_api.knowledge import seed_synthetic_kb_pack  # noqa: E402
from quorum_api.config import settings  # noqa: E402
from quorum_api.sandbox_seed import seed_sandbox_data  # noqa: E402
from quorum_api.security.seed import seed_security_directory  # noqa: E402


def main() -> None:
    alembic_ini = REPO_ROOT / "apps" / "api" / "alembic.ini"
    command.upgrade(Config(str(alembic_ini)), "head")
    with SessionLocal() as db:
        seed_security_directory(db)
        seed_sandbox_data(db)
        seed_synthetic_kb_pack(db, tenant_id=settings.quorum_sandbox_default_tenant)
    uvicorn.run("quorum_api.main:app", host="127.0.0.1", port=8123, log_level="warning")


if __name__ == "__main__":
    main()
