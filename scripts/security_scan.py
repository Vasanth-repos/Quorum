from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]

SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "node_modules",
        "dist",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "test-results",
        "playwright-report",
        "backend",
        "frontend",
    }
)

SCAN_EXTS = frozenset({".py", ".ts", ".tsx", ".js", ".yaml", ".yml", ".json", ".env", ".example"})

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("aws_access_key_id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("stripe_live_key", re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{12,}\b")),
    ("private_key_pem", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("github_pat", re.compile(r"\bghp_[A-Za-z0-9]{36}\b")),
    ("openai_project_key", re.compile(r"\bsk-proj-[A-Za-z0-9_-]{20,}\b")),
]


@dataclass
class ScanFinding:
    category: str
    severity: str
    file: str
    line: int
    message: str


@dataclass
class SecurityScanSummary:
    secrets_findings: list[ScanFinding] = field(default_factory=list)
    sast_findings: list[ScanFinding] = field(default_factory=list)
    dependency_checks: dict[str, Any] = field(default_factory=dict)
    dast_staging_checks: dict[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return (
            len(self.secrets_findings) == 0
            and len(self.sast_findings) == 0
            and bool(self.dast_staging_checks.get("all_passed", False))
        )


def _iter_source_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for p in root.rglob("*"):
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if p.is_file() and (p.suffix.lower() in SCAN_EXTS or p.name == ".env.example"):
            out.append(p)
    return out


def run_secret_scan(root: Path = REPO_ROOT) -> list[ScanFinding]:
    findings: list[ScanFinding] = []
    for path in _iter_source_files(root):
        rel = path.relative_to(root).as_posix()
        # Exclude test fixtures intentionally testing rejection prefixes like rk_live_blocked
        if rel.startswith("tests/") or rel == "scripts/security_scan.py":
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            for name, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append(
                        ScanFinding(
                            category="secret_scan",
                            severity="CRITICAL",
                            file=rel,
                            line=lineno,
                            message=f"Matched potential real secret pattern: {name}",
                        )
                    )
    return findings


def run_static_sast_scan(root: Path = REPO_ROOT) -> list[ScanFinding]:
    findings: list[ScanFinding] = []
    scan_roots = [
        root / "packages" / "contracts" / "python",
        root / "integrations" / "quorum_integrations",
        root / "policies",
        root / "apps" / "api" / "quorum_api",
        root / "apps" / "worker" / "quorum_worker",
    ]
    for sr in scan_roots:
        if not sr.exists():
            continue
        for path in sr.rglob("*.py"):
            rel = path.relative_to(root).as_posix()
            text = path.read_text(encoding="utf-8")
            try:
                tree = ast.parse(text, filename=rel)
            except SyntaxError as exc:
                findings.append(ScanFinding("sast", "HIGH", rel, exc.lineno or 1, f"Syntax error: {exc}"))
                continue

            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    fn = node.func
                    if isinstance(fn, ast.Name) and fn.id in ("eval", "exec"):
                        findings.append(
                            ScanFinding(
                                "sast",
                                "HIGH",
                                rel,
                                node.lineno,
                                f"Dangerous dynamic code call `{fn.id}()` forbidden",
                            )
                        )
                    if isinstance(fn, ast.Attribute) and fn.attr in ("loads", "load"):
                        if isinstance(fn.value, ast.Name) and fn.value.id in ("pickle", "marshal"):
                            findings.append(
                                ScanFinding(
                                    "sast",
                                    "HIGH",
                                    rel,
                                    node.lineno,
                                    f"Unsafe deserialization `{fn.value.id}.{fn.attr}()` forbidden",
                                )
                            )
                        if isinstance(fn.value, ast.Name) and fn.value.id == "yaml" and fn.attr == "load":
                            findings.append(
                                ScanFinding(
                                    "sast",
                                    "HIGH",
                                    rel,
                                    node.lineno,
                                    "Use `yaml.safe_load()` instead of `yaml.load()`",
                                )
                            )
                    # Check subprocess(..., shell=True)
                    for kw in node.keywords:
                        if (
                            kw.arg == "shell"
                            and isinstance(kw.value, ast.Constant)
                            and kw.value.value is True
                        ):
                            findings.append(
                                ScanFinding(
                                    "sast",
                                    "HIGH",
                                    rel,
                                    node.lineno,
                                    "Subprocess `shell=True` forbidden",
                                )
                            )
    return findings


def run_dependency_scan(root: Path = REPO_ROOT) -> dict[str, Any]:
    req_lock = root / "apps" / "api" / "requirements.lock"
    pkg_lock = root / "apps" / "web" / "package-lock.json"
    result: dict[str, Any] = {
        "python_lockfile_present": req_lock.exists(),
        "node_lockfile_present": pkg_lock.exists(),
        "pip_audit_status": "skipped_not_installed",
        "npm_audit_status": "skipped_offline",
    }
    if shutil.which("pip-audit"):
        proc = subprocess.run(
            ["pip-audit", "-r", str(req_lock)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        result["pip_audit_status"] = "passed" if proc.returncode == 0 else f"exit_{proc.returncode}"
    return result


def run_staging_dast_probe() -> dict[str, Any]:
    from fastapi.testclient import TestClient

    from quorum_api.config import settings
    from quorum_api.main import create_app

    app = create_app()
    protected_paths = [
        ("GET", "/api/v1/ops/overview"),
        ("GET", "/api/v1/integrations/connectors"),
        ("GET", "/api/v1/approvals"),
        ("GET", "/api/v1/audit/security-events"),
        ("GET", "/api/v1/portal/cases"),
    ]
    auth_checks: dict[str, int] = {}
    with TestClient(app, raise_server_exceptions=False) as client:
        for method, path in protected_paths:
            resp = client.request(method, path)
            auth_checks[path] = resp.status_code

        chaos_unauth = client.post(
            "/api/v1/chaos/toggle",
            json={"fault_name": "oms_http_503", "enabled": True},
        )
        auth_checks["/api/v1/chaos/toggle"] = chaos_unauth.status_code

    # Verify production fail-closed posture
    prod_blocked = False
    old_env = settings.quorum_env
    try:
        settings.quorum_env = "production"
        try:
            settings.validate_production_posture()
        except RuntimeError:
            prod_blocked = True
    finally:
        settings.quorum_env = old_env

    unauth_all_locked = all(code in (401, 403) for code in auth_checks.values())
    return {
        "environment": settings.quorum_env,
        "unauthenticated_status_codes": auth_checks,
        "unauth_all_locked": unauth_all_locked,
        "production_posture_fail_closed": prod_blocked,
        "all_passed": unauth_all_locked and prod_blocked,
    }


def run_all_security_scans(root: Path = REPO_ROOT, report_path: Path | None = None) -> SecurityScanSummary:
    summary = SecurityScanSummary(
        secrets_findings=run_secret_scan(root),
        sast_findings=run_static_sast_scan(root),
        dependency_checks=run_dependency_scan(root),
        dast_staging_checks=run_staging_dast_probe(),
    )
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "passed": summary.passed,
            "secrets_findings": [asdict(f) for f in summary.secrets_findings],
            "sast_findings": [asdict(f) for f in summary.sast_findings],
            "dependency_checks": summary.dependency_checks,
            "dast_staging_checks": summary.dast_staging_checks,
        }
        report_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    out_file = REPO_ROOT / "reports" / "phase15_security_scan.json"
    res = run_all_security_scans(REPO_ROOT, report_path=out_file)
    print(
        json.dumps(
            {
                "passed": res.passed,
                "secrets": len(res.secrets_findings),
                "sast": len(res.sast_findings),
                "dast": res.dast_staging_checks,
            },
            indent=2,
        )
    )
    if not res.passed:
        raise SystemExit(1)
