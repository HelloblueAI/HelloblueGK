"""Markdown rendering for per-benchmark evidence origins, V&V activities, and traceability."""

from __future__ import annotations

from .models import GuardianReport
from .output_safety import markdown_code, markdown_text


def _code(value: object) -> str:
    tick = chr(96)
    return tick + markdown_code(value) + tick


def vv_markdown_lines(report: GuardianReport) -> list[str]:
    lines = [
        "## Verification and Validation Activities",
        "",
        f"- **V&V activity:** {_code(report.vv_activity or 'not declared')}",
        "",
    ]
    if report.benchmarks:
        lines.extend([
            "| Benchmark | Evidence Type | V&V Activity |",
            "| --- | --- | --- |",
        ])
        for bench in report.benchmarks:
            lines.append(
                f"| {_code(bench.name)} | {_code(bench.evidence_type)} | "
                f"{_code(bench.vv_activity or 'not declared')} |"
            )
    else:
        lines.append("_No benchmarks available._")
    if report.traceability is not None:
        lines.extend([
            "",
            "### Specification Traceability",
            "",
            "| Scope | Case ID | Revision | Load Case ID | Specification | SHA-256 | Status |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ])
        for link in report.traceability.get("links", []):
            digest = link.get("spec_sha256")
            values = [
                link.get("subject"),
                link.get("case_id"),
                link.get("revision"),
                link.get("load_case_id"),
                link.get("spec_artifact"),
                digest[:12] + "..." if isinstance(digest, str) else None,
            ]
            cells = [_code(v) if v is not None else "_missing_" for v in values]
            cells.append(markdown_text(str(link.get("status", "failed"))))
            lines.append("| " + " | ".join(cells) + " |")
    lines.append("")
    return lines
