"""Markdown rendering for per-benchmark evidence origins, V&V activities, and traceability."""

from __future__ import annotations

from .models import GuardianReport
from .output_safety import markdown_code, markdown_text


def _code(value: object) -> str:
    tick = chr(96)
    return tick + markdown_code(value) + tick


def _mesh_lines(report: GuardianReport) -> list[str]:
    lines: list[str] = []
    mesh = [
        f for f in report.passed + report.failed + report.missing + report.human_review
        if f.code in (
            "MESH_METADATA_PRESENT",
            "MESH_CONVERGENCE_RECORDED",
            "MESH_STUDY_FAILED",
            "MESH_CONVERGENCE_REVIEW_REQUIRED",
        )
    ]
    if mesh:
        lines.extend(["### Mesh Metadata and Mesh Convergence", ""])
        for f in mesh:
            lines.append(f"- **{_code(f.code)}** ({_code(f.subject)}): {markdown_text(f.message)}")
        if not any(f.code in ("MESH_CONVERGENCE_RECORDED", "MESH_STUDY_FAILED", "MESH_CONVERGENCE_REVIEW_REQUIRED")
            for f in mesh):
            lines.append(
                "- **Mesh convergence:** not recorded. The presence of mesh metadata "
                "does not demonstrate mesh convergence."
            )
        lines.append("")
    return lines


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
    lines.extend(_mesh_lines(report))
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
        partial = [link for link in report.traceability.get("links", []) if link.get("unchecked_fields")]
        if partial:
            lines.append("")
            for link in partial:
                checked = ", ".join(link.get("checked_fields", [])) or "none"
                unchecked = ", ".join(link["unchecked_fields"])
                lines.append(
                    f"- {_code(link.get('subject'))}: checked and matched: {_code(checked)}; "
                    f"not verified: {_code(unchecked)}."
                )
    lines.append("")
    return lines
