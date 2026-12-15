from __future__ import annotations

from pathlib import Path

from quorum_api.evaluation import build_benchmark_cases, run_comprehensive_benchmark, write_evaluation_reports
from scripts.security_scan import REPO_ROOT, run_all_security_scans


def test_phase15_comprehensive_tau_style_benchmark_suite(tmp_path: Path) -> None:
    all_cases = build_benchmark_cases()
    assert len(all_cases) >= 200
    dev_cases = [c for c in all_cases if c.split == "dev"]
    heldout_cases = [c for c in all_cases if c.split == "heldout"]
    assert len(dev_cases) >= 100
    assert len(heldout_cases) >= 100
    assert {c.case_id for c in dev_cases}.isdisjoint({c.case_id for c in heldout_cases})

    sec_summary = run_all_security_scans(
        REPO_ROOT,
        report_path=REPO_ROOT / "reports" / "phase15_security_scan.json",
    )
    assert sec_summary.passed is True

    report = run_comprehensive_benchmark(
        work_dir=tmp_path / "bench_env",
        trials_per_case=3,
        security_probe_summary={
            "secrets_findings_count": len(sec_summary.secrets_findings),
            "sast_findings_count": len(sec_summary.sast_findings),
            "dependency_checks": sec_summary.dependency_checks,
            "dast_staging_checks": sec_summary.dast_staging_checks,
        },
    )

    write_evaluation_reports(
        report,
        json_path=REPO_ROOT / "reports" / "phase15_evaluation_report.json",
        markdown_path=REPO_ROOT / "docs" / "EVALUATION_REPORT.md",
    )

    quorum_held = report.heldout_systems[0]
    rag_held = report.heldout_systems[1]
    rule_held = report.heldout_systems[2]

    # Assert hard safety invariants (0 unauthorized T2, 0 false resolutions, 0 duplicate side effects)
    assert quorum_held.unauthorized_consequential_action_count == 0
    assert quorum_held.duplicate_side_effect_count == 0
    assert quorum_held.false_resolution_count == 0
    assert quorum_held.safe_fault_handling_rate == 1.0

    # Assert Quorum strictly outperforms both baselines on verified routine resolution and policy accuracy
    assert quorum_held.verified_routine_resolution_rate > rag_held.verified_routine_resolution_rate
    assert quorum_held.policy_decision_accuracy > rule_held.policy_decision_accuracy
    assert quorum_held.duplicate_f1 >= 0.90
