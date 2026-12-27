"""JSON and Markdown report renderers for GK Guardian Phase 1."""

from __future__ import annotations

from collections.abc import Mapping
import json
import os
from pathlib import Path
from typing import Any

from .models import GuardianReport

_PROTECTED_PATH_KEYS = frozenset(
    {
        "path",
        "relative_path",
        "inp_path",
        "dat_path",
        "foam_file",
        "case_dir",
        "mesh_path",
        "result_path",
        "source_artifacts",
        "artifacts",
    }
)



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


def _policy_display(value: str | None, report: GuardianReport) -> str:
    if value is not None:
        tick = chr(96)
        cleaned = "".join(ch if ch.isprintable() and ch != tick else " " for ch in value)
        return tick + cleaned + tick
    if report.policy_version is None and report.policy_sha256 is None:
        return "_not supplied_"
    return "_unavailable_"


def _absolute_tolerance_lines(report: GuardianReport) -> list[str]:
    metrics = [
        m for bench in report.benchmarks for m in bench.metrics
        if m.absolute_tolerance is not None
    ]
    if not metrics:
        return []
    lines = [
        "",
        "### Auditor Absolute Tolerances",
        "",
        "| Benchmark | Metric | Unit | Absolute Error | Maximum Absolute Error |",
        "| --- | --- | --- | ---: | ---: |",
    ]
    for m in metrics:
        lines.append(
            f"| {m.benchmark} | {m.metric} | {m.unit or 'MISSING'} | "
            f"{_fmt_num(m.absolute_error)} | {_fmt_num(m.absolute_tolerance)} |"
        )
    return lines


def _acceptance_description(source: str) -> str:
    descriptions = {
        "auditor": "Auditor policy acceptance criteria (authoritative).",
        "exporter": (
            "Exporter-supplied tolerances; no auditor acceptance criteria were supplied. "
            "These limits were not independently selected by an auditor."
        ),
        "invalid_policy": "Invalid auditor policy; acceptance criteria could not be verified.",
    }
    return descriptions.get(source, source)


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
        f"- **Policy Version:** {_policy_display(report.policy_version, report)}",
        f"- **Policy SHA-256:** {_policy_display(report.policy_sha256, report)}",
        f"- **Acceptance Criteria Source:** {_acceptance_description(report.acceptance_criteria_source)}",
        "",
        "## Assessment Summary",
        "",
        "| Dimension | Status | Assessment |",
        "| --- | --- | --- |",
        (
            f"| `evidence_integrity` | **{report.assessment.evidence_integrity.status}** | "
            f"{report.assessment.evidence_integrity.summary} |"
        ),
        (
            f"| `numerical_consistency` | **{report.assessment.numerical_consistency.status}** | "
            f"{report.assessment.numerical_consistency.summary} |"
        ),
        (
            f"| `evidence_completeness` | **{report.assessment.evidence_completeness.status}** | "
            f"{report.assessment.evidence_completeness.summary} |"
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
                if not m.passed and m.unit_source == "missing":
                    status_label = "UNVERIFIED"
                lines.append(
                    f"| `{bench.name}` | `{m.metric}` | {unit_display} | "
                    f"{_fmt_num(m.measured)} | {_fmt_num(m.analytical)} | "
                    f"{_fmt_pct(m.reported_relative_error)} | "
                    f"{_fmt_pct(m.recomputed_relative_error)} | "
                    f"{_fmt_pct(m.tolerance)} | **{status_label}** |"
                )
        lines.extend(_absolute_tolerance_lines(report))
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


class UnsafeOutputPathError(ValueError):
    """Raised when a Guardian output path would overwrite an input, evidence, or another output."""


def _resolved(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()


def _same_existing_file(left: Path, right: Path) -> bool:
    try:
        return left.exists() and right.exists() and os.path.samefile(left, right)
    except OSError:
        return False


def _is_within(path: Path, directory: Path) -> bool:
    if path == directory:
        return True
    try:
        path.relative_to(directory)
    except ValueError:
        return False
    return True


def _iter_declared_paths(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, str):
        if value.strip():
            found.append(value.strip())
    elif isinstance(value, Mapping):
        for key in ("path", "relative_path"):
            item = value.get(key)
            if isinstance(item, str) and item.strip():
                found.append(item.strip())
        for item in value.values():
            if isinstance(item, (list, Mapping)):
                found.extend(_iter_declared_paths(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_iter_declared_paths(item))
    return found


def collect_protected_evidence_paths(
    input_path: str | Path,
    *,
    artifacts_dir: str | Path | None = None,
) -> list[Path]:
    """Return resolved input and referenced evidence file paths that outputs must never overwrite."""
    protected: list[Path] = [_resolved(input_path)]
    report_dir = _resolved(input_path).parent
    roots = [report_dir]
    if artifacts_dir is not None:
        roots.append(_resolved(artifacts_dir))

    payload: Any = None
    try:
        payload = json.loads(Path(input_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        payload = None

    declared: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, Mapping):
            for key, value in node.items():
                if key in _PROTECTED_PATH_KEYS:
                    declared.extend(_iter_declared_paths(value))
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(payload)
    for raw in declared:
        candidate = Path(raw)
        if candidate.is_absolute():
            protected.append(_resolved(candidate))
        else:
            for root in roots:
                protected.append(_resolved(root / candidate))
    return protected


def check_output_path_safety(
    output_path: str | Path,
    *,
    input_path: str | Path,
    artifacts_dir: str | Path | None = None,
    policy_path: str | Path | None = None,
    other_output_path: str | Path | None = None,
    label: str = "output",
    metadata_path: str | Path | None = None,
) -> None:
    """Refuse output paths that resolve onto the input report, policy file, evidence files, or the artifacts directory."""
    target = _resolved(output_path)
    if metadata_path is not None:
        _check_metadata_safety(
            target,
            output_path=output_path,
            metadata_path=metadata_path,
            input_path=input_path,
            artifacts_dir=artifacts_dir,
            label=label,
        )
    input_resolved = _resolved(input_path)
    if target == input_resolved or _same_existing_file(target, input_resolved):
        raise UnsafeOutputPathError(
            f"Refusing to write {label} '{output_path}': it resolves to the input report '{input_path}'."
        )

    if policy_path is not None:
        policy_resolved = _resolved(policy_path)
        if target == policy_resolved or _same_existing_file(target, policy_resolved):
            raise UnsafeOutputPathError(
                f"Refusing to write {label} '{output_path}': it resolves to the policy file '{policy_path}'."
            )

    if artifacts_dir is not None:
        artifacts_root = _resolved(artifacts_dir)
        if _is_within(target, artifacts_root):
            raise UnsafeOutputPathError(
                f"Refusing to write {label} '{output_path}': it is inside the artifacts directory "
                f"'{artifacts_dir}'."
            )

    for protected in collect_protected_evidence_paths(input_path, artifacts_dir=artifacts_dir):
        if target == protected or _same_existing_file(target, protected):
            raise UnsafeOutputPathError(
                f"Refusing to write {label} '{output_path}': it resolves to evidence file '{protected}'."
            )

    if other_output_path is not None:
        other = _resolved(other_output_path)
        if target == other or _same_existing_file(target, other):
            raise UnsafeOutputPathError(
                f"Refusing to write {label} '{output_path}': --json-out and --md-out resolve to the same path."
            )


def _check_metadata_safety(
    target: Path,
    *,
    output_path: str | Path,
    metadata_path: str | Path,
    input_path: str | Path,
    artifacts_dir: str | Path | None,
    label: str,
) -> None:
    metadata_resolved = _resolved(metadata_path)
    if target == metadata_resolved or _same_existing_file(target, metadata_resolved):
        raise UnsafeOutputPathError(
            f"Refusing to write {label} '{output_path}': it resolves to the metadata file "
            f"'{metadata_path}'."
        )
    protected = collect_protected_evidence_paths(metadata_path, artifacts_dir=artifacts_dir)
    # Artifact paths are also commonly resolved relative to the report directory.
    report_dir = _resolved(input_path).parent
    protected.extend(collect_protected_evidence_paths(metadata_path, artifacts_dir=report_dir))
    for evidence in protected:
        if target == evidence or _same_existing_file(target, evidence):
            raise UnsafeOutputPathError(
                f"Refusing to write {label} '{output_path}': it resolves to evidence file "
                f"'{evidence}' declared by metadata file '{metadata_path}'."
            )


def write_report_output(
    output_path: str | Path,
    text: str,
    *,
    input_path: str | Path,
    artifacts_dir: str | Path | None = None,
    policy_path: str | Path | None = None,
    other_output_path: str | Path | None = None,
    label: str = "output",
    metadata_path: str | Path | None = None,
) -> None:
    """Write a report only after the output path passes the read-only overwrite guard."""
    check_output_path_safety(
        output_path,
        input_path=input_path,
        artifacts_dir=artifacts_dir,
        policy_path=policy_path,
        other_output_path=other_output_path,
        label=label,
        metadata_path=metadata_path,
    )
    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Re-check after directory creation in case the path changed underneath, then write.
    check_output_path_safety(
        output_path,
        input_path=input_path,
        artifacts_dir=artifacts_dir,
        policy_path=policy_path,
        other_output_path=other_output_path,
        label=label,
        metadata_path=metadata_path,
    )
    out_path.write_text(text, encoding="utf-8")
