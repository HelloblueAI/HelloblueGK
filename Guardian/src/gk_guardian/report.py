"""JSON and Markdown report renderers for GK Guardian Phase 1."""

from __future__ import annotations

import json

from .models import GuardianReport


def _fmt_num(val: float | None) -> str:
    if val is None:
        return "n/a"
    return f"{val:.6g}"


def _fmt_pct(val: float | None) -> str:
    if val is None:
        return "n/a"
    return f"{val * 100.0:.4f}%"


def render_json_report(report: GuardianReport) -> str:
    """Serialize a GuardianReport to pretty-printed JSON."""
    return json.dumps(report.to_dict(), indent=2) + "\n"


def render_markdown_report(report: GuardianReport) -> str:
    """Render a clear, human-readable Markdown audit report."""
    lines: list[str] = [
        "# GK Guardian Verification Report",
        "",
        "## Executive Summary",
        "",
        f"- **Guardian Verdict:** `{report.verdict}`",
        f"- **Input Format:** `{report.input_format}`",
        f"- **Source Path:** `{report.source_path or 'in-memory'}`",
        f"- **Original Claimed `ok`:** `{report.claimed_overall_ok}`",
        f"- **Independent Numerical Verification:** `{'PASS' if report.independent_math_ok else 'FAIL'}`",
        (
            f"- **Findings Summary:** {len(report.passed)} passed, "
            f"{len(report.failed)} failed, {len(report.missing)} missing, "
            f"{len(report.human_review)} human review item(s)"
        ),
        "",
        "## Evidence Classification (Simulated vs Physical Measurement)",
        "",
        f"- **Classification:** `{report.evidence_classification.classification}`",
        f"- **Declared `evidence_type`:** `{report.evidence_classification.declared_type or 'not declared'}`",
        f"- **Inferred from Signals:** `{report.evidence_classification.inferred_type}`",
        f"- **Is Physical Hardware Measurement:** `{report.evidence_classification.is_physical_measurement}`",
        f"- **Assessment:** {report.evidence_classification.summary}",
        "",
        "## Independent Metric Verification",
        "",
    ]

    if report.benchmarks:
        lines.extend(
            [
                "| Benchmark | Metric | Unit | Measured | Analytical | Reported Error | Recomputed Error | Tolerance | Independent Check |",
                "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
            ]
        )
        for bench in report.benchmarks:
            for m in bench.metrics:
                unit_display = m.unit if m.unit else "MISSING"
                status_label = "PASS" if m.passed else "FAIL"
                lines.append(
                    f"| `{bench.name}` | `{m.metric}` | {unit_display} | "
                    f"{_fmt_num(m.measured)} | {_fmt_num(m.analytical)} | "
                    f"{_fmt_pct(m.reported_relative_error)} | "
                    f"{_fmt_pct(m.recomputed_relative_error)} | "
                    f"{_fmt_pct(m.tolerance)} | **{status_label}** |"
                )
    else:
        lines.append("_No benchmarks available to verify._")

    lines.extend(["", "## Provenance Audit", ""])
    if report.provenance:
        lines.extend(
            [
                "| Field | Status | Value | Notes |",
                "| --- | --- | --- | --- |",
            ]
        )
        for p in report.provenance:
            val_display = f"`{p.value}`" if p.value is not None else "_missing_"
            lines.append(f"| `{p.field}` | **{p.status.upper()}** | {val_display} | {p.message} |")
    else:
        lines.append("_No provenance metadata evaluated._")

    lines.extend(["", "## Source Artifacts & Integrity", ""])
    if report.artifacts:
        lines.extend(
            [
                "| Benchmark | Role | Path | Status | SHA-256 | Notes |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for art in report.artifacts:
            sha_display = (
                f"`{art.expected_sha256[:12]}...`"
                if art.expected_sha256
                else "_none_"
            )
            lines.append(
                f"| `{art.benchmark}` | `{art.role}` | `{art.path}` | "
                f"**{art.status.upper()}** | {sha_display} | {art.message} |"
            )
    else:
        lines.append("_No source artifacts declared or referenced._")

    lines.extend(["", "## What Passed", ""])
    if report.passed:
        for item in report.passed:
            lines.append(f"- **[`{item.code}`]** (`{item.subject}`): {item.message}")
    else:
        lines.append("- _None._")

    lines.extend(["", "## What Failed", ""])
    if report.failed:
        for item in report.failed:
            lines.append(f"- **[`{item.code}`]** (`{item.subject}`): {item.message}")
    else:
        lines.append("- _None._")

    lines.extend(["", "## What Is Missing", ""])
    if report.missing:
        for item in report.missing:
            lines.append(f"- **[`{item.code}`]** (`{item.subject}`): {item.message}")
    else:
        lines.append("- _None._")

    lines.extend(["", "## What Requires Human Review", ""])
    if report.human_review:
        for item in report.human_review:
            lines.append(f"- **[`{item.code}`]** (`{item.subject}`): {item.message}")
    else:
        lines.append("- _None._")

    lines.extend(["", "## Documented Limitations", ""])
    for lim in report.limitations:
        lines.append(f"- {lim}")

    lines.append("")
    return "\n".join(lines)
