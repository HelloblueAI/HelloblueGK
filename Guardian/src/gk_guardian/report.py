"""JSON and Markdown report renderers for GK Guardian Phase 1."""

from __future__ import annotations

from collections.abc import Mapping
import json
import os
from pathlib import Path
from typing import Any

from .io_safety import (
    MAX_REPORT_BYTES,
    InputSafetyError,
    UnsafeDestinationError,
    atomic_write_private,
    check_output_destination,
    read_regular_file,
    validate_filesystem_path,
)
from .models import GuardianReport, MetricVerification
from .numeric_precision import format_group, format_pair
from .output_safety import markdown_code, markdown_text, strip_terminal_controls
from .vv_report import vv_markdown_lines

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
        "artifact",
        "artifact_path",
        "spec_artifact",
        "spec_artifacts",
        "specification_artifact",
        "specification_artifacts",
        "spec_path",
        "specification_path",
        "spec_file",
        "specification_file",
        "input_specification",
        "traceability_path",
        "traceability_file",
        "required_artifact_paths",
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
    return json.dumps(report.to_dict(), indent=2, allow_nan=False) + "\n"


def _policy_display(value: str | None, report: GuardianReport) -> str:
    if value is not None:
        tick = chr(96)
        cleaned = markdown_code(strip_terminal_controls(value))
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
        absolute_text, limit_text = format_pair(m.absolute_error, m.absolute_tolerance)
        lines.append(
            f"| {markdown_text(m.benchmark)} | {markdown_text(m.metric)} | {markdown_text(m.unit or 'MISSING')} | "
            f"{markdown_text(absolute_text)} | {markdown_text(limit_text)} |"
        )
    return lines


def _metric_numbers(m: MetricVerification) -> list[str]:
    measured, analytical = format_pair(m.measured, m.analytical)
    errors = format_group(
        [m.reported_relative_error, m.recomputed_relative_error, m.tolerance],
        percent=True,
    )
    return [measured, analytical, *errors]


def _typed_comparison_lines(report: GuardianReport) -> list[str]:
    metrics = [
        m for bench in report.benchmarks for m in bench.metrics
        if m.comparison_mode != "equality"
    ]
    if not metrics:
        return []
    lines = [
        "",
        "### Typed Engineering Comparisons",
        "",
        "| Benchmark | Metric | Comparison Mode | Auditor Criterion and Result |",
        "| --- | --- | --- | --- |",
    ]
    for m in metrics:
        parts = []
        for key, value in m.comparison.items():
            rendered = _fmt_num(value) if value is None or isinstance(value, (int, float)) else str(value)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                rendered = format_group([float(value), *_related_values(m, key)])[0]
            parts.append(f"{key}={rendered}")
        description = ", ".join(parts) if parts else "No auditor criterion evaluated."
        lines.append(
            f"| {markdown_text(m.benchmark)} | {markdown_text(m.metric)} | "
            f"{markdown_text(m.comparison_mode)} | {markdown_text(description)} |"
        )
    return lines


def _related_values(m: MetricVerification, key: str) -> list[float]:
    pairs = {
        "upper_bound": m.measured,
        "lower_bound": m.measured,
        "margin_of_safety": m.comparison.get("min_margin_of_safety"),
        "min_margin_of_safety": m.comparison.get("margin_of_safety"),
        "reported_margin_of_safety": m.comparison.get("margin_of_safety"),
        "error": m.comparison.get("max_error"),
        "max_error": m.comparison.get("error"),
    }
    value = pairs.get(key)
    return [float(value)] if isinstance(value, (int, float)) and not isinstance(value, bool) else []


def _acceptance_description(source: str) -> str:
    descriptions = {
        "auditor": "Auditor policy acceptance criteria (authoritative).",
        "exporter": (
            "Exporter-supplied tolerances; no auditor acceptance criteria were supplied. "
            "These limits were not independently selected by an auditor and cannot "
            "produce a verified verdict."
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
        f"- **Guardian Verdict:** `{markdown_code(report.verdict)}`",
        f"- **Input Format:** `{markdown_code(report.input_format)}`",
        f"- **Source Path:** `{markdown_code(report.source_path or 'in-memory')}`",
        f"- **Original Claimed `ok`:** `{markdown_code(report.claimed_overall_ok)}`",
        f"- **Independent Numerical Verification:** `{markdown_code('PASS' if report.independent_math_ok else 'FAIL')}`",
        (
            f"- **Findings Summary:** {len(report.passed)} passed, "
            f"{len(report.failed)} failed, {len(report.missing)} missing, "
            f"{len(report.human_review)} human review item(s)"
        ),
        f"- **Policy Version:** {_policy_display(report.policy_version, report)}",
        f"- **Policy SHA-256:** {_policy_display(report.policy_sha256, report)}",
        f"- **Acceptance Criteria Source:** {markdown_text(_acceptance_description(report.acceptance_criteria_source))}",
        "",
        "## Assessment Summary",
        "",
        "| Dimension | Status | Assessment |",
        "| --- | --- | --- |",
        (
            f"| `evidence_integrity` | **{markdown_text(report.assessment.evidence_integrity.status)}** | "
            f"{markdown_text(report.assessment.evidence_integrity.summary)} |"
        ),
        (
            f"| `numerical_consistency` | **{markdown_text(report.assessment.numerical_consistency.status)}** | "
            f"{markdown_text(report.assessment.numerical_consistency.summary)} |"
        ),
        (
            f"| `evidence_completeness` | **{markdown_text(report.assessment.evidence_completeness.status)}** | "
            f"{markdown_text(report.assessment.evidence_completeness.summary)} |"
        ),
        "",
        "## Evidence Classification (Simulated vs Physical Measurement)",
        "",
        f"- **Classification:** `{markdown_code(report.evidence_classification.classification)}`",
        f"- **Declared `evidence_type`:** `{markdown_code(report.evidence_classification.declared_type or 'not declared')}`",
        f"- **Inferred from Signals:** `{markdown_code(report.evidence_classification.inferred_type)}`",
        f"- **Is Physical Hardware Measurement:** `{markdown_code(report.evidence_classification.is_physical_measurement)}`",
        f"- **Assessment:** {markdown_text(report.evidence_classification.summary)}",
        "",
        *vv_markdown_lines(report),
        "## Independent Metric Verification",
        "",
    ]

    if report.benchmarks:
        unverified_metrics = {
            f.subject
            for f in report.missing
            if f.code == "MISSING_AUDITOR_ACCEPTANCE_CRITERIA"
            and f.details.get("numerical_check_passed") is True
        }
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
                if not m.passed and (
                    m.unit_source == "missing"
                    or (
                        m.acceptance_source == "missing"
                        and f"{m.benchmark}.{m.metric}" in unverified_metrics
                    )
                ):
                    status_label = "UNVERIFIED"
                measured_text, analytical_text, reported_text, recomputed_text, tolerance_text = (
                    _metric_numbers(m)
                )
                lines.append(
                    f"| `{markdown_code(bench.name)}` | `{markdown_code(m.metric)}` | {markdown_text(unit_display)} | "
                    f"{markdown_text(measured_text)} | {markdown_text(analytical_text)} | "
                    f"{markdown_text(reported_text)} | "
                    f"{markdown_text(recomputed_text)} | "
                    f"{markdown_text(tolerance_text)} | **{markdown_text(status_label)}** |"
                )
        lines.extend(_absolute_tolerance_lines(report))
        lines.extend(_typed_comparison_lines(report))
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
            val_display = f"`{markdown_code(p.value)}`" if p.value is not None else "_missing_"
            lines.append(f"| `{markdown_code(p.field)}` | **{markdown_text(p.status.upper())}** | {val_display} | {markdown_text(p.message)} |")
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
                f"`{markdown_code(art.expected_sha256[:12])}...`"
                if art.expected_sha256
                else "_none_"
            )
            lines.append(
                f"| `{markdown_code(art.benchmark)}` | `{markdown_code(art.role)}` | `{markdown_code(art.path)}` | "
                f"**{markdown_text(art.status.upper())}** | {sha_display} | {markdown_text(art.message)} |"
            )
    else:
        lines.append("_No source artifacts declared or referenced._")

    lines.extend(["", "## What Passed", ""])
    if report.passed:
        for item in report.passed:
            lines.append(f"- **[`{markdown_code(item.code)}`]** (`{markdown_code(item.subject)}`): {markdown_text(item.message)}")
    else:
        lines.append("- _None._")

    lines.extend(["", "## What Failed", ""])
    if report.failed:
        for item in report.failed:
            lines.append(f"- **[`{markdown_code(item.code)}`]** (`{markdown_code(item.subject)}`): {markdown_text(item.message)}")
    else:
        lines.append("- _None._")

    lines.extend(["", "## What Is Missing", ""])
    if report.missing:
        for item in report.missing:
            lines.append(f"- **[`{markdown_code(item.code)}`]** (`{markdown_code(item.subject)}`): {markdown_text(item.message)}")
    else:
        lines.append("- _None._")

    lines.extend(["", "## What Requires Human Review", ""])
    if report.human_review:
        for item in report.human_review:
            lines.append(f"- **[`{markdown_code(item.code)}`]** (`{markdown_code(item.subject)}`): {markdown_text(item.message)}")
    else:
        lines.append("- _None._")

    lines.extend(["", "## Documented Limitations", ""])
    for lim in report.limitations:
        lines.append(f"- {markdown_text(lim)}")

    lines.append("")
    return "\n".join(lines)


class UnsafeOutputPathError(ValueError):
    """Raised when a Guardian output path would overwrite an input, evidence, or another output."""


def _resolved(path: str | Path) -> Path:
    try:
        return validate_filesystem_path(path).expanduser().resolve()
    except (OSError, ValueError, RuntimeError) as exc:
        raise UnsafeOutputPathError(
            f"Refusing to write output: invalid filesystem path: {exc}"
        ) from exc


def _same_existing_file(left: Path, right: Path) -> bool:
    try:
        return left.exists() and right.exists() and os.path.samefile(left, right)
    except (OSError, ValueError):
        return False


def _is_within(path: Path, directory: Path) -> bool:
    if path == directory:
        return True
    try:
        path.relative_to(directory)
    except ValueError:
        return False
    return True


class _ProtectedObject(dict):
    """Retain every value, including duplicate keys, when collecting protected evidence."""

    def __init__(self, pairs: list[tuple[str, Any]]) -> None:
        super().__init__(pairs)
        self.entries = pairs

    def __eq__(self, other: object) -> bool:
        if isinstance(other, _ProtectedObject):
            return dict.__eq__(self, other) is True and self.entries == other.entries
        return dict.__eq__(self, other)

    __hash__ = None


def _object_entries(value: Mapping[Any, Any]) -> list[tuple[Any, Any]]:
    if isinstance(value, _ProtectedObject):
        return list(value.entries)
    return list(value.items())


def _iter_declared_paths(value: Any) -> list[str]:
    found: list[str] = []
    stack = [value]
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            if node.strip():
                found.append(node.strip())
        elif isinstance(node, Mapping):
            for key, item in _object_entries(node):
                if key in ("path", "relative_path") and isinstance(item, str) and item.strip():
                    found.append(item.strip())
                if isinstance(item, (list, Mapping)):
                    stack.append(item)
        elif isinstance(node, list):
            stack.extend(node)
    return found


def _read_protected_payload(input_path: str | Path) -> Any:
    try:
        raw = read_regular_file(input_path, limit=MAX_REPORT_BYTES)
        text = raw.decode("utf-8-sig")
        # The protection traversal is iterative, so retain protection for any
        # document the decoder can read, even if verification rejects its depth.
        return json.loads(text, object_pairs_hook=_ProtectedObject)
    except InputSafetyError as exc:
        if exc.code == "INPUT_LIMIT_EXCEEDED":
            raise UnsafeOutputPathError(
                "Refusing to write output: input exceeds safety limits, so protected "
                "evidence paths cannot be determined."
            ) from exc
        return None
    except RecursionError as exc:
        raise UnsafeOutputPathError(
            "Refusing to write output: input is nested too deeply to determine "
            "protected evidence paths."
        ) from exc
    except (OSError, ValueError, OverflowError):
        return None


def _declared_evidence(payload: Any) -> list[str]:
    declared: list[str] = []
    stack = [payload]
    while stack:
        node = stack.pop()
        if isinstance(node, Mapping):
            for key, value in _object_entries(node):
                if key in _PROTECTED_PATH_KEYS:
                    declared.extend(_iter_declared_paths(value))
                stack.append(value)
        elif isinstance(node, list):
            stack.extend(node)
    return declared


def _add_protected(path: Path, protected: list[Path]) -> None:
    try:
        validate_filesystem_path(path)
        protected.append(_resolved(path))
    except InputSafetyError:
        # Invalid declared paths cannot identify a writable evidence file.
        return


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

    for raw in _declared_evidence(_read_protected_payload(input_path)):
        candidate = Path(raw)
        if candidate.is_absolute():
            _add_protected(candidate, protected)
        else:
            for root in roots:
                _add_protected(root / candidate, protected)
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

    protected_paths = collect_protected_evidence_paths(input_path, artifacts_dir=artifacts_dir)
    if policy_path is not None:
        protected_paths.extend(
            _policy_evidence_paths(
                policy_path,
                input_path=input_path,
                artifacts_dir=artifacts_dir,
                metadata_path=metadata_path,
            )
        )
    for protected in protected_paths:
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

    try:
        check_output_destination(output_path)
    except UnsafeDestinationError as exc:
        raise UnsafeOutputPathError(
            f"Refusing to write {label} '{output_path}': {str(exc).removeprefix('Refusing to write output ')}"
        ) from exc


def _policy_evidence_paths(
    policy_path: str | Path,
    *,
    input_path: str | Path,
    artifacts_dir: str | Path | None,
    metadata_path: str | Path | None,
) -> list[Path]:
    """Protect specification and artifact paths declared by the auditor policy."""
    policy = _read_protected_payload(policy_path)
    if not isinstance(policy, Mapping):
        return []
    roots = [_resolved(input_path).parent, _resolved(policy_path).parent]
    if artifacts_dir is not None:
        roots.append(_resolved(artifacts_dir))
    if metadata_path is not None:
        roots.append(_resolved(metadata_path).parent)
    protected: list[Path] = []
    for raw in dict.fromkeys(_declared_evidence(policy)):
        candidate = Path(raw)
        if candidate.is_absolute():
            _add_protected(candidate, protected)
        else:
            for root in dict.fromkeys(roots):
                _add_protected(root / candidate, protected)
    return protected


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
    try:
        atomic_write_private(out_path, text)
    except UnsafeDestinationError as exc:
        raise UnsafeOutputPathError(
            f"Refusing to write {label} '{output_path}': {str(exc).removeprefix('Refusing to write output ')}"
        ) from exc
