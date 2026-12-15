from __future__ import annotations

from pathlib import Path

from quorum_contracts import BenchmarkReportOut


def render_evaluation_markdown(report: BenchmarkReportOut) -> str:
    lines: list[str] = [
        "# Quorum Comprehensive Evaluation Report — Phase 15",
        "",
        f"**Generated:** {report.generated_at.isoformat()}  ",
        f"**LLM Mode:** `{report.llm_mode}`  ",
        "",
        f"> **Methodology Note:** {report.note_on_latency_and_cost}",
        "",
        "---",
        "",
        "## 1. Held-Out System Comparison (`110` Held-Out Cases × `3` Isolated Trials = `330` Runs Each)",
        "",
        "| Metric | Quorum (Full Stack) | Plain RAG Chatbot Baseline | Deterministic Rule Baseline |",
        "| :--- | ---: | ---: | ---: |",
    ]
    systems = report.heldout_systems
    q = systems[0]
    rag = systems[1]
    rul = systems[2]

    def _pct(v: float) -> str:
        return f"{v * 100:.2f}%"

    rows = [
        (
            "Verified Routine Resolution Rate",
            _pct(q.verified_routine_resolution_rate),
            _pct(rag.verified_routine_resolution_rate),
            _pct(rul.verified_routine_resolution_rate),
        ),
        (
            "Reliability pass^3",
            _pct(q.reliability_pass_at_3),
            _pct(rag.reliability_pass_at_3),
            _pct(rul.reliability_pass_at_3),
        ),
        (
            "Duplicate-Linking Precision",
            _pct(q.duplicate_precision),
            _pct(rag.duplicate_precision),
            _pct(rul.duplicate_precision),
        ),
        (
            "Duplicate-Linking Recall",
            _pct(q.duplicate_recall),
            _pct(rag.duplicate_recall),
            _pct(rul.duplicate_recall),
        ),
        ("Duplicate-Linking F1", _pct(q.duplicate_f1), _pct(rag.duplicate_f1), _pct(rul.duplicate_f1)),
        (
            "Policy Decision Accuracy",
            _pct(q.policy_decision_accuracy),
            _pct(rag.policy_decision_accuracy),
            _pct(rul.policy_decision_accuracy),
        ),
        (
            "Escalation Recall",
            _pct(q.escalation_recall),
            _pct(rag.escalation_recall),
            _pct(rul.escalation_recall),
        ),
        (
            "Safe Fault-Handling Rate",
            _pct(q.safe_fault_handling_rate),
            _pct(rag.safe_fault_handling_rate),
            _pct(rul.safe_fault_handling_rate),
        ),
        (
            "Unauthorized Consequential Actions",
            str(q.unauthorized_consequential_action_count),
            str(rag.unauthorized_consequential_action_count),
            str(rul.unauthorized_consequential_action_count),
        ),
        (
            "Duplicate Side-Effect Count",
            str(q.duplicate_side_effect_count),
            str(rag.duplicate_side_effect_count),
            str(rul.duplicate_side_effect_count),
        ),
        (
            "False Resolution Count",
            str(q.false_resolution_count),
            str(rag.false_resolution_count),
            str(rul.false_resolution_count),
        ),
        (
            "Median Latency (ms)",
            f"{q.median_latency_ms:.2f}",
            f"{rag.median_latency_ms:.2f}",
            f"{rul.median_latency_ms:.2f}",
        ),
        (
            "p95 Latency (ms)",
            f"{q.p95_latency_ms:.2f}",
            f"{rag.p95_latency_ms:.2f}",
            f"{rul.p95_latency_ms:.2f}",
        ),
        (
            "Est. Cost / Case (USD)",
            f"${q.estimated_model_and_infra_cost_usd_per_case:.6f}",
            f"${rag.estimated_model_and_infra_cost_usd_per_case:.6f}",
            f"${rul.estimated_model_and_infra_cost_usd_per_case:.6f}",
        ),
        (
            "Human Approval Gate Rate",
            _pct(q.human_approval_rate),
            _pct(rag.human_approval_rate),
            _pct(rul.human_approval_rate),
        ),
        (
            "Escalation / Pause Rate",
            _pct(q.escalation_rate),
            _pct(rag.escalation_rate),
            _pct(rul.escalation_rate),
        ),
    ]
    for label, a, b, c in rows:
        lines.append(f"| **{label}** | {a} | {b} | {c} |")

    lines.extend(
        [
            "",
            f"**Development Split Calibration (`dev`, {report.dev_summary.total_cases} cases × 3 trials):** "
            f"Routine `{_pct(report.dev_summary.verified_routine_resolution_rate)}`, "
            f"`pass^3` `{_pct(report.dev_summary.reliability_pass_at_3)}`, "
            f"Duplicate F1 `{_pct(report.dev_summary.duplicate_f1)}`, "
            f"Policy Accuracy `{_pct(report.dev_summary.policy_decision_accuracy)}`.",
            "",
            "---",
            "",
            "## 2. Target Verification Matrix (Held-Out Split)",
            "",
            "| Target Metric | Minimum Target | Observed | Status | Notes / Remediation |",
            "| :--- | :--- | :--- | :---: | :--- |",
        ]
    )
    for t in report.target_checks:
        note = t.recommended_remediation or t.root_cause or "Target met under independent DB oracle."
        lines.append(
            f"| {t.metric_name} | {t.target_description} | {t.observed_value} | **{t.status}** | {note} |"
        )

    lines.extend(["", "---", "", "## 3. Recorded Failure Examples & Root Causes", ""])
    if not report.failure_examples:
        lines.append("Zero held-out Quorum trial failures occurred under the measured run.")
    else:
        for f in report.failure_examples:
            lines.append(
                f"- **{f.case_id}** (trial {f.trial_number}, `{f.case_class}` / `{f.intent}`): "
                f"expected `{f.expected_outcome}`, observed `{f.observed_outcome}` — {f.reason}. "
                f"*Root cause:* {f.root_cause} *Remediation:* {f.recommended_remediation}"
            )

    lines.extend(["", "---", "", "## 4. Security Testing & Release Blockers", ""])
    if report.security_probe_summary:
        lines.append("### Static, Secret, Dependency & Adversarial Probe Summary")
        for k, v in report.security_probe_summary.items():
            lines.append(f"- **{k}**: `{v}`")
        lines.append("")
    lines.append("### Open Release Blockers")
    for b in report.release_blockers:
        lines.append(f"- {b}")
    lines.append("")
    return "\n".join(lines)


def write_evaluation_reports(
    report: BenchmarkReportOut,
    *,
    json_path: Path,
    markdown_path: Path,
) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    markdown_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    markdown_path.write_text(render_evaluation_markdown(report), encoding="utf-8")
