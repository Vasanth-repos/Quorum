"""Quorum database backup & restore verification tool (PostgreSQL & local SQLite)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def backup_sqlite(source_db: Path, backup_dir: Path) -> dict[str, Any]:
    if not source_db.exists():
        raise FileNotFoundError(f"Source SQLite database not found: {source_db}")
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_file = backup_dir / f"quorum_backup_{ts}.sqlite"
    with sqlite3.connect(str(source_db)) as src, sqlite3.connect(str(backup_file)) as dst:
        src.backup(dst)
    digest = sha256_file(backup_file)
    manifest = {
        "dialect": "sqlite",
        "source": str(source_db),
        "backup_file": str(backup_file),
        "sha256": digest,
        "size_bytes": backup_file.stat().st_size,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    manifest_file = backup_dir / f"quorum_backup_{ts}.manifest.json"
    manifest_file.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def restore_and_verify_sqlite(
    backup_file: Path,
    restore_target: Path,
    *,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    if not backup_file.exists():
        raise FileNotFoundError(f"Backup file not found: {backup_file}")
    actual_sha = sha256_file(backup_file)
    if expected_sha256 and actual_sha != expected_sha256:
        raise RuntimeError(f"Backup checksum mismatch: expected {expected_sha256}, got {actual_sha}")

    restore_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(backup_file, restore_target)

    # Verify restored SQLite integrity and table readability
    table_counts: dict[str, int] = {}
    with sqlite3.connect(str(restore_target)) as conn:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise RuntimeError(f"SQLite integrity check failed: {integrity}")
        for tbl in ("tenants", "intake_tickets", "workflow_runs", "audit_chain", "alembic_version"):
            exists = conn.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
            ).fetchone()
            if exists and exists[0] > 0:
                cnt = conn.execute(f"SELECT count(*) FROM {tbl}").fetchone()
                table_counts[tbl] = int(cnt[0]) if cnt else 0

    return {
        "verified": True,
        "dialect": "sqlite",
        "restore_target": str(restore_target),
        "sha256": actual_sha,
        "integrity_check": "ok",
        "table_counts": table_counts,
        "verified_at": datetime.now(timezone.utc).isoformat(),
    }


def backup_postgres(database_url: str, backup_dir: Path) -> dict[str, Any]:
    pg_dump_bin = shutil.which("pg_dump")
    if not pg_dump_bin:
        raise RuntimeError("pg_dump binary not found on PATH for live PostgreSQL backup.")
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_file = backup_dir / f"quorum_pg_{ts}.dump"
    clean_url = database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    subprocess.run([pg_dump_bin, "--format=custom", "--file", str(out_file), clean_url], check=True)
    return {
        "dialect": "postgresql",
        "backup_file": str(out_file),
        "sha256": sha256_file(out_file),
        "size_bytes": out_file.stat().st_size,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Quorum backup & restore verification tool")
    sub = parser.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("backup")
    b.add_argument("--source", default=os.environ.get("QUORUM_DATABASE_URL", "sqlite:///quorum_phase01.db"))
    b.add_argument("--out-dir", default="backups")

    r = sub.add_parser("restore-verify")
    r.add_argument("--backup-file", required=True)
    r.add_argument("--target", required=True)
    r.add_argument("--expected-sha256", default=None)

    args = parser.parse_args()
    if args.cmd == "backup":
        src = str(args.source)
        if src.startswith("sqlite:///"):
            res = backup_sqlite(Path(src.removeprefix("sqlite:///")), Path(args.out_dir))
        elif src.startswith("postgresql"):
            res = backup_postgres(src, Path(args.out_dir))
        else:
            res = backup_sqlite(Path(src), Path(args.out_dir))
        print(json.dumps(res, indent=2))
        return 0

    res = restore_and_verify_sqlite(
        Path(args.backup_file),
        Path(args.target),
        expected_sha256=args.expected_sha256,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
