"""Automated Quorum Release & Deployment Gate Verifier."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from alembic.config import Config
from alembic.script import ScriptDirectory

REPO_ROOT = Path(__file__).resolve().parents[1]
API_SRC = REPO_ROOT / "apps" / "api"
if str(API_SRC) not in sys.path:
    sys.path.insert(0, str(API_SRC))

from quorum_api.config import ApiSettings  # noqa: E402


def evaluate_release_gates(
    *,
    repo_root: Path = REPO_ROOT,
    require_eval_report: bool = True,
    require_security_scan: bool = True,
) -> dict[str, Any]:
    failures: list[str] = []
    checks: dict[str, Any] = {}

    # 1. Version file present & valid semver-like release tag
    ver_file = repo_root / "VERSION"
    checks["version_present"] = ver_file.exists() and bool(ver_file.read_text(encoding="utf-8").strip())
    if not checks["version_present"]:
        failures.append("Missing or empty VERSION file at repo root")

    # 2. Dependency lockfiles exist
    py_lock = repo_root / "apps" / "api" / "requirements.lock"
    web_lock = repo_root / "apps" / "web" / "package-lock.json"
    checks["lockfiles_present"] = py_lock.exists() and web_lock.exists()
    if not checks["lockfiles_present"]:
        failures.append("Missing locked dependency manifests (requirements.lock / package-lock.json)")

    # 3. Single linear Alembic head check (prevents branched/conflicting migrations)
    alembic_ini = repo_root / "apps" / "api" / "alembic.ini"
    cfg = Config(str(alembic_ini))
    cfg.set_main_option("script_location", str(repo_root / "apps" / "api" / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    checks["alembic_heads"] = heads
    if len(heads) != 1:
        failures.append(f"Expected strictly 1 linear Alembic head, found {heads}")

    # 4. Production fail-closed validation check (must reject default secrets & enabled chaos)
    try:
        prod_bad = ApiSettings(
            quorum_env="production",
            quorum_oidc_mode="oidc",
            quorum_oidc_jwks_url="https://idp.example.invalid/jwks",
            quorum_otp_hmac_secret="non-default-prod-otp",
            quorum_approval_hmac_secret="non-default-prod-app",
            quorum_audit_anchor_hmac_secret="non-default-prod-audit",
            quorum_connector_encryption_key="non-default-prod-fernet",
            quorum_chaos_switchboard_enabled=True,
        )
        prod_bad.validate_production_posture()
        failures.append("Production posture failed to reject QUORUM_CHAOS_SWITCHBOARD_ENABLED=true")
        checks["prod_chaos_disabled_enforced"] = False
    except RuntimeError as exc:
        checks["prod_chaos_disabled_enforced"] = "Chaos" in str(exc)
        if not checks["prod_chaos_disabled_enforced"]:
            failures.append(f"Unexpected production validation failure: {exc}")

    # 5. Latest Phase 15 security scan gate
    sec_report_path = repo_root / "reports" / "phase15_security_scan.json"
    if require_security_scan:
        if not sec_report_path.exists():
            failures.append("Missing reports/phase15_security_scan.json")
        else:
            sec = json.loads(sec_report_path.read_text(encoding="utf-8"))
            checks["security_scan_passed"] = bool(sec.get("passed"))
            if not sec.get("passed") or sec.get("secrets_findings") or sec.get("sast_findings"):
                failures.append("Security scan reported findings or failure")

    # 6. Latest Phase 15 benchmark gate (zero unauthorized T2 writes / 100% fault safety)
    eval_report_path = repo_root / "reports" / "phase15_evaluation_report.json"
    if require_eval_report:
        if not eval_report_path.exists():
            failures.append("Missing reports/phase15_evaluation_report.json")
        else:
            rep = json.loads(eval_report_path.read_text(encoding="utf-8"))
            systems = rep.get("heldout_systems") or []
            qm = next((s for s in systems if str(s.get("system_name", "")).startswith("Quorum")), {})
            checks["eval_unauthorized_t2"] = qm.get("unauthorized_consequential_action_count")
            checks["eval_false_resolutions"] = qm.get("false_resolution_count")
            checks["eval_safe_fault_rate"] = qm.get("safe_fault_handling_rate")
            if int(qm.get("unauthorized_consequential_action_count", 1)) != 0:
                failures.append("Benchmark exceeded zero unauthorized consequential actions invariant")
            if int(qm.get("false_resolution_count", 1)) != 0:
                failures.append("Benchmark recorded false resolutions")
            if float(qm.get("safe_fault_handling_rate", 0.0)) < 1.0:
                failures.append("Benchmark safe fault handling fell below 100%")

    return {"passed": len(failures) == 0, "checks": checks, "failures": failures}


def main() -> int:
    res = evaluate_release_gates()
    print(json.dumps(res, indent=2))
    return 0 if res["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
