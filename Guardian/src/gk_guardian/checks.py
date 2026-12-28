"""Independent, read-only verification checks for GK Guardian Phase 1."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import math
import os
from pathlib import Path
import re
import stat
from typing import Any
from urllib.parse import urlparse

from .artifact_safety import ManifestGuard, failure as artifact_failure
from .io_safety import (
    MAX_DIRECTORY_ENTRIES,
    InputSafetyError,
    canonical_relative_path,
    validate_filesystem_path,
)
from .acceptance import (
    AcceptanceCriterion,
    benchmark_criteria,
    benchmark_structure_findings,
    compare_values,
    resolve_units,
    select_tolerance,
)
from . import typed_comparisons
from .numeric_precision import errors_disagree, format_pair
from .models import (
    EVIDENCE_HYBRID,
    EVIDENCE_PHYSICAL,
    EVIDENCE_SIMULATED,
    EVIDENCE_UNKNOWN,
    STATUS_FAIL,
    STATUS_MISSING,
    STATUS_PASS,
    STATUS_UNVERIFIED,
    ArtifactAuditEntry,
    BenchmarkVerification,
    EvidenceClassification,
    Finding,
    MetricVerification,
    NormalizedBenchmark,
    NormalizedEvidenceInput,
    ProvenanceCheck,
)

_HEX_40_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_HEX_SHORT_RE = re.compile(r"^[0-9a-fA-F]{7,39}$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")

_REL_ERROR_EPSILON = 1e-6

_KNOWN_SIMULATION_SOLVERS = frozenset(
    {
        "calculix",
        "openfoam",
        "ansys",
        "abaqus",
        "comsol",
        "nastran",
        "fenics",
        "su2",
        "fluent",
        "starccm",
        "paraview",
        "gmsh",
        "elmer",
        "code_aster",
    }
)

_PHYSICAL_DETAIL_KEYS = frozenset(
    {
        "sensor",
        "sensor_id",
        "instrument",
        "instrument_id",
        "calibration_id",
        "calibration_date",
        "test_stand",
        "hardware_serial",
        "specimen_id",
        "lab",
        "daq",
    }
)

_SOURCE_PATH_KEYS = (
    "inp_path",
    "dat_path",
    "foam_file",
    "case_dir",
    "mesh_path",
    "result_path",
)

_EPHEMERAL_PATH_MARKERS = (
    "/home/runner/work/_temp/",
    "/tmp/",
    "/var/tmp/",
    "/private/var/folders/",
    "/appdata/local/temp/",
)


def is_finite_number(value: Any) -> bool:
    """Return True if value is an int or float (excluding bool) and finite."""
    if isinstance(value, bool):
        return False
    if not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def is_ephemeral_path(raw_path: str) -> bool:
    """Return True when a path points to an ephemeral CI runner or OS temp directory."""
    lowered = raw_path.replace("\\", "/").lower()
    return any(marker in lowered for marker in _EPHEMERAL_PATH_MARKERS)


def _direct_error_metric_pairs(benchmark: NormalizedBenchmark) -> dict[str, str]:
    """Map direct error metric '<name>' to its measured key '<name>_error'.

    Phase 5 reports a dimensionless profile error (e.g. 'velocity_profile_l2') in
    'relative_error' and 'tolerance', while the measured value is stored as
    'velocity_profile_l2_error' and there is no separate analytical reference because the
    analytical error is identically zero. Only this exact shape is treated as a direct
    error metric; anything else keeps the standard measured-vs-analytical checks.
    """
    pairs: dict[str, str] = {}
    stems = set(benchmark.relative_error) | set(benchmark.tolerance)
    for stem in stems:
        if not isinstance(stem, str) or not stem:
            continue
        error_key = f"{stem}_error"
        if stem in benchmark.measured or stem in benchmark.analytical:
            continue
        if error_key not in benchmark.measured:
            continue
        if (
            error_key in benchmark.analytical
            or error_key in benchmark.relative_error
            or error_key in benchmark.tolerance
        ):
            continue
        pairs[stem] = error_key
    return pairs


def _verify_direct_error_metric(
    benchmark: NormalizedBenchmark,
    stem: str,
    error_key: str,
    criterion: AcceptanceCriterion | None = None,
) -> tuple[MetricVerification, list[Finding], bool]:
    """Verify a direct dimensionless error/residual metric without inventing an analytical value."""
    findings: list[Finding] = []
    issues: list[str] = []
    subject = f"{benchmark.name}.{stem}"
    metric_passed = True

    unit, unit_source, unit_findings = resolve_units(
        benchmark, stem, criterion=criterion, error_key=error_key
    )
    if unit_findings:
        metric_passed = False
        findings.extend(unit_findings)
        issues.extend(f.message for f in unit_findings)

    measured_err: float | None = None
    raw_measured = benchmark.measured.get(error_key)
    if not is_finite_number(raw_measured) or float(raw_measured) < 0.0:
        metric_passed = False
        issues.append(f"Corrupted measured error value: {raw_measured!r}.")
        findings.append(
            Finding(
                code="CORRUPTED_MEASURED_VALUE",
                category="failed",
                subject=f"{benchmark.name}.{error_key}",
                message=(
                    f"Measured direct error '{error_key}' must be a finite non-negative "
                    f"number, got {raw_measured!r}."
                ),
            )
        )
    else:
        measured_err = float(raw_measured)

    reported_err: float | None = None
    if stem in benchmark.relative_error:
        raw_reported = benchmark.relative_error.get(stem)
        if not is_finite_number(raw_reported) or float(raw_reported) < 0.0:
            metric_passed = False
            issues.append(f"Corrupted reported relative_error: {raw_reported!r}.")
            findings.append(
                Finding(
                    code="CORRUPTED_REPORTED_ERROR",
                    category="failed",
                    subject=subject,
                    message=(
                        f"Reported relative_error for '{stem}' must be a finite "
                        f"non-negative number, got {raw_reported!r}."
                    ),
                )
            )
        else:
            reported_err = float(raw_reported)
    else:
        metric_passed = False
        issues.append("Missing reported relative_error.")
        findings.append(
            Finding(
                code="MISSING_REPORTED_ERROR",
                category="missing",
                subject=subject,
                message=f"Direct error metric '{stem}' is missing from 'relative_error'.",
            )
        )

    tol_val, tolerance_findings = select_tolerance(benchmark, stem, criterion)
    if tolerance_findings:
        metric_passed = False
        findings.extend(tolerance_findings)
        issues.extend(f.message for f in tolerance_findings)

    consistency_limit = _direct_limit(tol_val, criterion)
    if measured_err is not None and reported_err is not None:
        diff = abs(reported_err - measured_err)
        if errors_disagree(reported_err, measured_err, tolerance=consistency_limit):
            metric_passed = False
            short_reported, short_measured = format_pair(reported_err, measured_err)
            long_reported, long_measured = format_pair(reported_err, measured_err, digits=8)
            issues.append(
                f"Reported relative_error ({short_reported}) disagrees with measured "
                f"'{error_key}' ({short_measured})."
            )
            findings.append(
                Finding(
                    code="REPORTED_ERROR_MISMATCH",
                    category="failed",
                    subject=subject,
                    message=(
                        f"Reported relative_error ({long_reported}) for '{stem}' contradicts "
                        f"measured '{error_key}' ({long_measured})."
                    ),
                    details={
                        "reported": reported_err,
                        "measured_error": measured_err,
                        "difference": diff,
                    },
                )
            )

    direct_limit = _direct_limit(tol_val, criterion)
    if direct_limit is not None:
        for label, value in ((f"measured '{error_key}'", measured_err), ("reported relative_error", reported_err)):
            if value is not None and value > direct_limit:
                metric_passed = False
                value_text, limit_text = format_pair(value, direct_limit, percent=True)
                issues.append(
                    f"{label} ({value_text}) exceeds tolerance ({limit_text})."
                )
                findings.append(
                    Finding(
                        code="TOLERANCE_EXCEEDED",
                        category="failed",
                        subject=subject,
                        message=(
                            f"Metric '{stem}' failed tolerance check: {label} "
                            f"{value_text} > tolerance {limit_text}."
                        ),
                        details={"error": value, "tolerance": direct_limit},
                    )
                )

    if metric_passed and measured_err is not None and reported_err is not None and direct_limit is not None:
        measured_text, reported_text = format_pair(measured_err, reported_err)
        percent_text, limit_text = format_pair(reported_err, direct_limit, percent=True)
        findings.append(
            Finding(
                code="DIRECT_ERROR_METRIC_VERIFIED",
                category="passed",
                subject=subject,
                message=(
                    f"Independently verified direct error metric '{stem}' [dimensionless]: "
                    f"measured '{error_key}'={measured_text} agrees with reported "
                    f"relative_error={reported_text} ({percent_text}) <= "
                    f"tolerance {limit_text}."
                ),
            )
        )

    metric = MetricVerification(
        benchmark=benchmark.name,
        metric=stem,
        measured=measured_err,
        analytical=None,
        reported_relative_error=reported_err,
        recomputed_relative_error=measured_err,
        tolerance=tol_val,
        unit=unit,
        unit_source=unit_source,
        passed=metric_passed,
        issues=issues,
        acceptance_source="auditor" if criterion is not None else "exporter",
        absolute_tolerance=criterion.max_absolute_error if criterion is not None else None,
        absolute_error=measured_err if criterion is not None else None,
    )
    return metric, findings, metric_passed


def _direct_limit(
    tolerance: float | None,
    criterion: AcceptanceCriterion | None,
) -> float | None:
    if criterion is None:
        return tolerance
    limits = [
        value
        for value in (criterion.max_relative_error, criterion.max_absolute_error)
        if value is not None
    ]
    return max(limits) if limits else None


def _verify_direct_error_metrics(
    benchmark: NormalizedBenchmark,
    findings: list[Finding],
    metric_results: list[MetricVerification],
    criteria: dict[str, AcceptanceCriterion] | None = None,
) -> tuple[set[str], bool]:
    """Verify every direct error metric; return the keys it consumed and whether all passed."""
    pairs = typed_comparisons.legacy_direct_pairs(
        _direct_error_metric_pairs(benchmark), benchmark, criteria or {}
    )
    consumed = set(pairs) | set(pairs.values())
    all_passed = True
    for stem, error_key in sorted(pairs.items()):
        metric, direct_findings, direct_passed = _verify_direct_error_metric(
            benchmark, stem, error_key,
            typed_comparisons.legacy_criterion((criteria or {}).get(stem)),
        )
        findings.extend(direct_findings)
        metric_results.append(metric)
        if not direct_passed:
            all_passed = False
    return consumed, all_passed


def _relative_error(measured: float, analytical: float) -> float | None:
    if analytical == 0.0:
        return 0.0 if measured == 0.0 else None
    return abs(measured - analytical) / abs(analytical)


def _verified_message(
    key: str,
    unit: str | None,
    measured: float | None,
    analytical: float | None,
    relative_error: float | None,
    tolerance: float | None,
    criterion: AcceptanceCriterion | None,
) -> str:
    measured_text, analytical_text = format_pair(measured, analytical)
    prefix = (
        f"Independently verified '{key}' [{unit}]: measured={measured_text}, "
        f"analytical={analytical_text}, "
    )
    use_absolute = (
        criterion is not None
        and criterion.max_absolute_error is not None
        and measured is not None
        and analytical is not None
        and abs(measured - analytical) <= criterion.max_absolute_error
    )
    if use_absolute:
        difference_text, absolute_text = format_pair(
            abs(measured - analytical), criterion.max_absolute_error
        )
        return (
            prefix
            + f"absolute error={difference_text} {unit} <= "
            + f"auditor absolute tolerance {absolute_text} {unit}."
        )
    source = "auditor tolerance" if criterion is not None else "tolerance"
    error_text, tolerance_text = format_pair(relative_error, tolerance, percent=True)
    return (
        prefix
        + f"recomputed error={error_text} <= "
        + f"{source} {tolerance_text}."
    )


def _missing_auditor_criterion(
    benchmark: NormalizedBenchmark,
    metric: MetricVerification,
) -> Finding:
    return Finding(
        code="MISSING_AUDITOR_ACCEPTANCE_CRITERIA",
        category="missing",
        subject=f"{benchmark.name}.{metric.metric}",
        message=(
            f"Metric '{benchmark.name}.{metric.metric}' has no independent auditor-controlled "
            "acceptance criterion. Supply 'acceptance_criteria' for this metric in an "
            "auditor policy; exporter tolerances cannot produce a verified verdict."
        ),
        details={"numerical_check_passed": metric.passed},
    )


def _criterion_problem(
    benchmark: NormalizedBenchmark,
    metric: MetricVerification,
    policy: Any,
    criteria: dict[str, AcceptanceCriterion],
    structural: list[Finding],
) -> tuple[Finding | None, str]:
    source = metric.acceptance_source
    if policy is not None and policy.parse_errors:
        return Finding(
            code="ACCEPTANCE_POLICY_INVALID",
            category="failed",
            subject=f"{benchmark.name}.{metric.metric}",
            message=(
                f"Metric '{metric.metric}' cannot be verified because the supplied "
                "auditor policy is invalid."
            ),
        ), "invalid_policy"
    if metric.metric not in criteria:
        return _missing_auditor_criterion(benchmark, metric), "missing"
    if structural:
        return Finding(
            code="INVALID_BENCHMARK_ACCEPTANCE_DATA",
            category="failed",
            subject=f"{benchmark.name}.{metric.metric}",
            message=(
                f"Metric '{metric.metric}' cannot be verified because the benchmark "
                "contains malformed or untrusted unit or acceptance declarations."
            ),
        ), source
    return None, source


def _enforce_benchmark_criteria(
    benchmark: NormalizedBenchmark,
    policy: Any,
    criteria: dict[str, AcceptanceCriterion],
    metrics: list[MetricVerification],
    findings: list[Finding],
    independent_ok: bool,
) -> bool:
    """Prevent metric success when auditor criteria are missing, invalid, or malformed."""
    structural = benchmark_structure_findings(benchmark)
    findings.extend(structural)

    for index, metric in enumerate(metrics):
        problem, source = _criterion_problem(benchmark, metric, policy, criteria, structural)
        if problem is not None:
            findings.append(problem)
            metrics[index] = replace(
                metric,
                passed=False,
                issues=[*metric.issues, problem.message],
                acceptance_source=source,
            )
            # Missing auditor criteria leave the exporter's numerical claim check intact;
            # the missing finding itself prevents a verified overall verdict.
            if problem.category != "missing":
                independent_ok = False

    failed_subjects = {
        f"{m.benchmark}.{m.metric}" for m in metrics if not m.passed
    }
    findings[:] = [
        f for f in findings
        if not (
            f.code in ("METRIC_VERIFIED", "DIRECT_ERROR_METRIC_VERIFIED")
            and f.subject in failed_subjects
        )
    ]
    if structural:
        independent_ok = False
    return independent_ok


def _read_comparison_value(
    benchmark: NormalizedBenchmark,
    key: str,
    values: dict[str, Any],
    kind: str,
) -> tuple[float | None, list[Finding]]:
    subject = f"{benchmark.name}.{key}"
    if key not in values:
        return None, [Finding(
            code=f"MISSING_{kind.upper()}_VALUE",
            category="missing",
            subject=subject,
            message=f"Metric '{key}' is missing from '{kind}'.",
        )]
    raw = values.get(key)
    if not is_finite_number(raw):
        return None, [Finding(
            code=f"CORRUPTED_{kind.upper()}_VALUE",
            category="failed",
            subject=subject,
            message=f"{kind.capitalize()} value for '{key}' is not a finite number: {raw!r}.",
        )]
    return float(raw), []


def _compare_benchmark_values(
    benchmark: NormalizedBenchmark,
    key: str,
    measured: float,
    analytical: float,
    relative_error: float | None,
    tolerance: float | None,
    criterion: AcceptanceCriterion | None,
    unit: str | None,
) -> tuple[bool, list[Finding]]:
    absolute = criterion.max_absolute_error if criterion is not None else None
    limits = [value for value in (tolerance, absolute) if value is not None]
    if limits and all(value == 0 for value in limits):
        from .acceptance import exact_match_result

        result = exact_match_result(
            subject=f"{benchmark.name}.{key}",
            key=key,
            measured=benchmark.measured[key],
            analytical=benchmark.analytical[key],
            relative_error=relative_error,
            tolerance=tolerance,
            absolute_limit=absolute,
        )
        if result is not None:
            return result
    return compare_values(
        subject=f"{benchmark.name}.{key}",
        key=key,
        measured=measured,
        analytical=analytical,
        relative_error=relative_error,
        tolerance=tolerance,
        criterion=criterion,
        unit=unit,
    )


def _comparison_value_issues(benchmark: NormalizedBenchmark, key: str) -> list[str]:
    issues: list[str] = []
    for kind, values, missing in (
        ("measured", benchmark.measured, "Missing measured value."),
        ("analytical", benchmark.analytical, "Missing analytical reference value."),
    ):
        if key not in values:
            issues.append(missing)
        elif not is_finite_number(values.get(key)):
            issues.append(f"Corrupted {kind} value: {values.get(key)!r}.")
    return issues


def _reported_error_threshold(
    measured: float | None,
    analytical: float | None,
    tolerance: float | None,
    criterion: AcceptanceCriterion | None,
) -> float | None:
    """Relative threshold for consistency checks; absolute acceptance may supersede it."""
    if (
        criterion is not None
        and criterion.max_absolute_error is not None
        and measured is not None
        and analytical is not None
        and abs(measured - analytical) <= criterion.max_absolute_error
        and criterion.max_absolute_error > 0.0
    ):
        return None
    return tolerance


def _check_reported_errors(
    benchmark: NormalizedBenchmark,
    key: str,
    measured_val: float | None,
    analytical_val: float | None,
    *,
    tolerance: float | None = None,
    criterion: AcceptanceCriterion | None = None,
) -> tuple[float | None, float | None, list[Finding], list[str]]:
    raw_reported_err = benchmark.relative_error.get(key)
    reported_err_val: float | None = None
    recomputed_err_val: float | None = None
    findings: list[Finding] = []
    issues: list[str] = []

    if key in benchmark.relative_error:
        if not is_finite_number(raw_reported_err) or float(raw_reported_err) < 0.0:
            issues.append(f"Corrupted reported relative_error: {raw_reported_err!r}.")
            findings.append(
                Finding(
                    code="CORRUPTED_REPORTED_ERROR",
                    category="failed",
                    subject=f"{benchmark.name}.{key}",
                    message=(
                        f"Reported relative_error for '{key}' must be a finite "
                        f"non-negative number, got {raw_reported_err!r}."
                    ),
                )
            )
        else:
            reported_err_val = float(raw_reported_err)

    if measured_val is not None and analytical_val is not None:
        recomputed_err_val = _relative_error(measured_val, analytical_val)

    if recomputed_err_val is not None and reported_err_val is not None:
        diff = abs(reported_err_val - recomputed_err_val)
        threshold = _reported_error_threshold(measured_val, analytical_val, tolerance, criterion)
        if errors_disagree(
            reported_err_val, recomputed_err_val,
            measured=measured_val, analytical=analytical_val, tolerance=threshold,
        ):
            short_reported, short_recomputed = format_pair(reported_err_val, recomputed_err_val)
            long_reported, long_recomputed = format_pair(
                reported_err_val, recomputed_err_val, digits=8
            )
            issues.append(
                f"Reported relative_error ({short_reported}) disagrees with "
                f"recomputed error ({short_recomputed})."
            )
            findings.append(
                Finding(
                    code="REPORTED_ERROR_MISMATCH",
                    category="failed",
                    subject=f"{benchmark.name}.{key}",
                    message=(
                        f"Reported relative_error ({long_reported}) contradicts "
                        f"independently recomputed error ({long_recomputed})."
                    ),
                    details={
                        "reported": reported_err_val,
                            "recomputed": recomputed_err_val,
                            "difference": diff,
                        },
                    )
                )

    return reported_err_val, recomputed_err_val, findings, issues


def _check_decomposition(
    benchmark: NormalizedBenchmark,
    findings: list[Finding],
    consistency_notes: list[str],
    independent_ok: bool,
) -> bool:
    # Internal mathematical decomposition check (e.g., Timoshenko = Euler-Bernoulli + shear)
    eb_raw = benchmark.details.get("euler_bernoulli_deflection_mm")
    shear_raw = benchmark.details.get("shear_deflection_mm")
    tip_analytical_raw = benchmark.analytical.get("tip_deflection_mm")
    if eb_raw is not None or shear_raw is not None:
        if (
            is_finite_number(eb_raw)
            and is_finite_number(shear_raw)
            and is_finite_number(tip_analytical_raw)
        ):
            eb_plus_shear = float(eb_raw) + float(shear_raw)
            tip_analytical = float(tip_analytical_raw)
            diff = abs(eb_plus_shear - tip_analytical)
            if diff <= _REL_ERROR_EPSILON * max(
                abs(tip_analytical), abs(float(eb_raw)), abs(float(shear_raw))
            ):
                note = (
                    f"Analytical decomposition consistent: euler_bernoulli ({float(eb_raw):.6g} mm) "
                    f"+ shear ({float(shear_raw):.6g} mm) = {eb_plus_shear:.6g} mm == "
                    f"analytical tip_deflection_mm ({tip_analytical:.6g} mm)."
                )
                consistency_notes.append(note)
                findings.append(
                    Finding(
                        code="DECOMPOSITION_CONSISTENT",
                        category="passed",
                        subject=benchmark.name,
                        message=note,
                    )
                )
            else:
                independent_ok = False
                note = (
                    f"Analytical decomposition mismatch: euler_bernoulli ({float(eb_raw):.6g} mm) "
                    f"+ shear ({float(shear_raw):.6g} mm) = {eb_plus_shear:.6g} mm != "
                    f"analytical tip_deflection_mm ({tip_analytical:.6g} mm)."
                )
                consistency_notes.append(note)
                findings.append(
                    Finding(
                        code="DECOMPOSITION_MISMATCH",
                        category="failed",
                        subject=benchmark.name,
                        message=note,
                    )
                )
        else:
            independent_ok = False
            findings.append(
                Finding(
                    code="CORRUPTED_DECOMPOSITION",
                    category="failed",
                    subject=benchmark.name,
                    message=(
                        "Deflection decomposition fields (euler_bernoulli_deflection_mm / "
                        "shear_deflection_mm) are incomplete or non-numeric."
                    ),
                )
            )

    return independent_ok


def _verify_special_metrics(
    benchmark: NormalizedBenchmark,
    findings: list[Finding],
    metric_results: list[MetricVerification],
    criteria: dict[str, AcceptanceCriterion],
) -> tuple[set[str], bool]:
    consumed, direct_ok = _verify_direct_error_metrics(
        benchmark, findings, metric_results, criteria
    )
    typed, typed_ok = typed_comparisons.dispatch_typed(
        benchmark, criteria, consumed, findings, metric_results
    )
    return consumed | typed, direct_ok and typed_ok


def _check_all_reported_errors(
    benchmark: NormalizedBenchmark,
    key: str,
    measured_val: float | None,
    analytical_val: float | None,
    *,
    tolerance: float | None,
    criterion: AcceptanceCriterion | None,
) -> tuple[float | None, float | None, list[Finding], list[str]]:
    reported, recomputed, findings, issues = _check_reported_errors(
        benchmark, key, measured_val, analytical_val,
        tolerance=tolerance, criterion=criterion,
    )
    extra = typed_comparisons.equality_extra_findings(benchmark, key, criterion)
    if extra:
        findings = [*findings, *extra]
        issues = [*issues, *(f.message for f in extra)]
    return reported, recomputed, findings, issues


def verify_benchmark(
    benchmark: NormalizedBenchmark,
    *,
    policy: Any = None,
) -> tuple[BenchmarkVerification, list[Finding]]:
    """Independently verify metrics, error math, units, consistency, and claimed ok flag."""
    findings: list[Finding] = []
    metric_results: list[MetricVerification] = []
    consistency_notes: list[str] = []

    all_keys = sorted(
        set(benchmark.measured.keys())
        | set(benchmark.analytical.keys())
        | set(benchmark.relative_error.keys())
        | set(benchmark.tolerance.keys())
        | typed_comparisons.extra_keys(benchmark)
    )

    independent_ok = True
    criteria = benchmark_criteria(benchmark, policy)

    if not all_keys:
        independent_ok = False
        findings.append(
            Finding(
                code="NO_METRICS",
                category="failed",
                subject=benchmark.name,
                message="Benchmark contains no measurable metrics to verify.",
            )
        )

    direct_error_keys, direct_ok = _verify_special_metrics(
        benchmark, findings, metric_results, criteria
    )
    if not direct_ok:
        independent_ok = False

    for key in all_keys:
        if key in direct_error_keys:
            continue
        issues: list[str] = []
        raw_measured = benchmark.measured.get(key)
        raw_analytical = benchmark.analytical.get(key)
        criterion = criteria.get(key)

        unit, unit_source, unit_findings = resolve_units(
            benchmark, key, criterion=criterion
        )
        findings.extend(unit_findings)
        issues.extend(f.message for f in unit_findings)

        measured_val: float | None = None
        analytical_val: float | None = None
        tol_val: float | None = None
        metric_passed = True

        measured_val, measured_findings = _read_comparison_value(
            benchmark, key, benchmark.measured, "measured"
        )
        analytical_val, analytical_findings = _read_comparison_value(
            benchmark, key, benchmark.analytical, "analytical"
        )
        value_findings = measured_findings + analytical_findings
        if value_findings:
            metric_passed = False
            findings.extend(value_findings)
            issues.extend(_comparison_value_issues(benchmark, key))

        tol_val, tolerance_findings = select_tolerance(benchmark, key, criterion)
        if tolerance_findings:
            metric_passed = False
            findings.extend(tolerance_findings)
            issues.extend(f.message for f in tolerance_findings)

        reported_err_val, recomputed_err_val, error_findings, error_issues = (
            _check_all_reported_errors(
                benchmark, key, measured_val, analytical_val,
                tolerance=tol_val, criterion=criterion,
            )
        )
        if error_findings:
            metric_passed = False
            findings.extend(error_findings)
            issues.extend(error_issues)

        comparison_ok = False
        if measured_val is not None and analytical_val is not None:
            comparison_ok, comparison_findings = _compare_benchmark_values(
                benchmark, key, measured_val, analytical_val,
                recomputed_err_val, tol_val, criterion, unit,
            )
            if comparison_findings:
                findings.extend(comparison_findings)
                issues.extend(f.message for f in comparison_findings)
            if not comparison_ok:
                metric_passed = False
        missing_unit_only = (
            metric_passed
            and comparison_ok
            and bool(unit_findings)
            and all(f.category == "missing" for f in unit_findings)
        )
        if unit_findings:
            metric_passed = False

        if metric_passed and comparison_ok:
            findings.append(
                Finding(
                    code="METRIC_VERIFIED",
                    category="passed",
                    subject=f"{benchmark.name}.{key}",
                    message=_verified_message(
                        key, unit, measured_val, analytical_val,
                        recomputed_err_val, tol_val, criterion,
                    ),
                )
            )
        elif not missing_unit_only:
            independent_ok = False

        metric_results.append(
            MetricVerification(
                benchmark=benchmark.name,
                metric=key,
                measured=measured_val,
                analytical=analytical_val,
                reported_relative_error=reported_err_val,
                recomputed_relative_error=recomputed_err_val,
                tolerance=tol_val,
                unit=unit,
                unit_source=unit_source,
                passed=metric_passed,
                issues=issues,
                acceptance_source="auditor" if criterion is not None else "exporter",
                absolute_tolerance=(
                    criterion.max_absolute_error if criterion is not None else None
                ),
                absolute_error=(
                    abs(measured_val - analytical_val)
                    if criterion is not None
                    and measured_val is not None
                    and analytical_val is not None
                    else None
                ),
            )
        )

    independent_ok = _enforce_benchmark_criteria(
        benchmark, policy, criteria, metric_results, findings, independent_ok
    )

    independent_ok = _check_decomposition(
        benchmark, findings, consistency_notes, independent_ok
    )

    # Sanity-check mesh counts and runtime if present
    for count_key in ("node_count", "element_count"):
        if count_key in benchmark.details:
            val = benchmark.details[count_key]
            if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
                independent_ok = False
                findings.append(
                    Finding(
                        code="CORRUPTED_MESH_COUNT",
                        category="failed",
                        subject=f"{benchmark.name}.{count_key}",
                        message=f"Detail '{count_key}' must be a positive integer, got {val!r}.",
                    )
                )

    if "runtime_seconds" in benchmark.details:
        rt = benchmark.details["runtime_seconds"]
        if not is_finite_number(rt) or float(rt) < 0.0:
            independent_ok = False
            findings.append(
                Finding(
                    code="CORRUPTED_RUNTIME",
                    category="failed",
                    subject=f"{benchmark.name}.runtime_seconds",
                    message=f"Detail 'runtime_seconds' must be a finite non-negative number, got {rt!r}.",
                )
            )

    # Check violations list
    raw_violations = benchmark.details.get("violations")
    violations_reported: list[str] = []
    if raw_violations is not None:
        if not isinstance(raw_violations, list):
            independent_ok = False
            findings.append(
                Finding(
                    code="CORRUPTED_VIOLATIONS",
                    category="failed",
                    subject=benchmark.name,
                    message=f"Field 'details.violations' must be a list, got {type(raw_violations).__name__}.",
                )
            )
        else:
            violations_reported = [str(v) for v in raw_violations]
            if violations_reported:
                independent_ok = False
                findings.append(
                    Finding(
                        code="REPORTED_VIOLATIONS_PRESENT",
                        category="failed",
                        subject=benchmark.name,
                        message=(
                            f"Benchmark reports {len(violations_reported)} violation(s): "
                            f"{'; '.join(violations_reported)}."
                        ),
                    )
                )

    # Check claimed ok flag against independent result
    claimed_ok: bool | None = None
    contradicts_claimed_ok = False
    if benchmark.claimed_ok is None:
        findings.append(
            Finding(
                code="MISSING_OK_FLAG",
                category="missing",
                subject=benchmark.name,
                message="Benchmark report does not include a boolean 'ok' flag.",
            )
        )
    elif not isinstance(benchmark.claimed_ok, bool):
        independent_ok = False
        contradicts_claimed_ok = True
        findings.append(
            Finding(
                code="CORRUPTED_OK_FLAG",
                category="failed",
                subject=benchmark.name,
                message=f"Field 'ok' must be a boolean, got {benchmark.claimed_ok!r}.",
            )
        )
    else:
        claimed_ok = benchmark.claimed_ok
        if claimed_ok is True and not independent_ok:
            contradicts_claimed_ok = True
            findings.append(
                Finding(
                    code="CONTRADICTORY_OK_TRUE",
                    category="failed",
                    subject=benchmark.name,
                    message=(
                        "CONTRADICTION: Report claimed ok=true, but independent Guardian "
                        "verification failed."
                    ),
                )
            )
        elif claimed_ok is False and independent_ok:
            contradicts_claimed_ok = True
            findings.append(
                Finding(
                    code="CONTRADICTORY_OK_FALSE",
                    category="failed",
                    subject=benchmark.name,
                    message=(
                        "CONTRADICTION: Report claimed ok=false, but all independently "
                        "checked metrics passed with no reported violations."
                    ),
                )
            )
        elif claimed_ok is True and independent_ok:
            findings.append(
                Finding(
                    code="PASS_FAIL_CONSISTENT",
                    category="passed",
                    subject=benchmark.name,
                    message=(
                        "Independent numerical verification agrees with claimed ok=true "
                        "(note: does not waive missing provenance or human review)."
                    ),
                )
            )

    verification = BenchmarkVerification(
        name=benchmark.name,
        solver=benchmark.solver,
        solver_version=benchmark.solver_version,
        claimed_ok=claimed_ok,
        independent_ok=independent_ok,
        contradicts_claimed_ok=contradicts_claimed_ok,
        violations_reported=violations_reported,
        metrics=metric_results,
        consistency_notes=consistency_notes,
    )
    return verification, findings


def classify_evidence(
    data: NormalizedEvidenceInput,
) -> tuple[EvidenceClassification, list[Finding]]:
    """Distinguish simulated numerical results from physical hardware measurements."""
    findings: list[Finding] = []
    sim_signals: list[str] = []
    phys_signals: list[str] = []

    for bench in data.benchmarks:
        if bench.solver:
            lowered_solver = bench.solver.lower()
            if lowered_solver in _KNOWN_SIMULATION_SOLVERS:
                sim_signals.append(f"known simulation solver '{bench.solver}' in {bench.name}")
            else:
                sim_signals.append(f"solver field '{bench.solver}' in {bench.name}")
        for mesh_key in ("element_type", "node_count", "element_count"):
            if mesh_key in bench.details:
                sim_signals.append(f"numerical mesh metadata '{mesh_key}' in {bench.name}")
        for pkey in sorted(_PHYSICAL_DETAIL_KEYS):
            if pkey in bench.details or pkey in bench.raw:
                phys_signals.append(f"physical test metadata '{pkey}' in {bench.name}")

    if sim_signals and phys_signals:
        inferred = EVIDENCE_HYBRID
    elif sim_signals:
        inferred = EVIDENCE_SIMULATED
    elif phys_signals:
        inferred = EVIDENCE_PHYSICAL
    else:
        inferred = EVIDENCE_UNKNOWN

    declared_raw = data.evidence_type
    if declared_raw is None:
        bench_types = {b.evidence_type for b in data.benchmarks if b.evidence_type}
        if len(bench_types) == 1:
            declared_raw = next(iter(bench_types))

    declared_norm: str | None = None
    if declared_raw is not None:
        low = declared_raw.strip().lower()
        if low in ("simulated", "simulation", "numerical", "fea", "cfd"):
            declared_norm = EVIDENCE_SIMULATED
        elif low in ("physical", "physical_measurement", "experimental", "hardware", "test_stand"):
            declared_norm = EVIDENCE_PHYSICAL
        elif low == "hybrid":
            declared_norm = EVIDENCE_HYBRID
        else:
            declared_norm = low

    contradiction = False
    if declared_norm is None:
        classification = inferred
        findings.append(
            Finding(
                code="MISSING_EVIDENCE_TYPE",
                category="missing",
                subject="evidence_classification",
                message=(
                    "Report does not explicitly declare 'evidence_type' "
                    f"(inferred '{inferred}' from payload signals)."
                ),
            )
        )
    elif declared_norm not in (EVIDENCE_SIMULATED, EVIDENCE_PHYSICAL, EVIDENCE_HYBRID):
        classification = EVIDENCE_UNKNOWN
        contradiction = True
        findings.append(
            Finding(
                code="UNKNOWN_EVIDENCE_TYPE",
                category="failed",
                subject="evidence_classification",
                message=f"Unrecognized declared evidence_type: {declared_raw!r}.",
            )
        )
    elif declared_norm == EVIDENCE_PHYSICAL and inferred == EVIDENCE_SIMULATED:
        classification = EVIDENCE_UNKNOWN
        contradiction = True
        findings.append(
            Finding(
                code="CONTRADICTORY_EVIDENCE_TYPE",
                category="failed",
                subject="evidence_classification",
                message=(
                    "CONTRADICTION: Report declares 'physical_measurement', but payload "
                    "contains numerical solver/mesh simulation signals."
                ),
            )
        )
    elif declared_norm == EVIDENCE_SIMULATED and inferred == EVIDENCE_PHYSICAL:
        classification = EVIDENCE_UNKNOWN
        contradiction = True
        findings.append(
            Finding(
                code="CONTRADICTORY_EVIDENCE_TYPE",
                category="failed",
                subject="evidence_classification",
                message=(
                    "CONTRADICTION: Report declares 'simulated', but payload only "
                    "contains physical hardware/sensor signals."
                ),
            )
        )
    else:
        classification = declared_norm
        findings.append(
            Finding(
                code="EVIDENCE_TYPE_VERIFIED",
                category="passed",
                subject="evidence_classification",
                message=f"Declared evidence_type '{classification}' is consistent with payload signals.",
            )
        )

    is_physical = classification == EVIDENCE_PHYSICAL
    if classification == EVIDENCE_SIMULATED:
        summary = (
            "Simulated numerical result (NOT a physical hardware measurement). "
            "Must not be presented as empirical test-stand or flight-hardware data."
        )
        findings.append(
            Finding(
                code="SIMULATION_NOT_PHYSICAL",
                category="human_review",
                subject="evidence_classification",
                message=summary,
            )
        )
    elif classification == EVIDENCE_PHYSICAL:
        summary = (
            "Physical measurement record. Human review should verify instrument "
            "calibration, uncertainty bounds, and test setup."
        )
        findings.append(
            Finding(
                code="PHYSICAL_CALIBRATION_REVIEW",
                category="human_review",
                subject="evidence_classification",
                message=summary,
            )
        )
    elif classification == EVIDENCE_HYBRID:
        summary = "Hybrid simulated + physical record. Human review should separate model vs hardware claims."
        findings.append(
            Finding(
                code="HYBRID_EVIDENCE_REVIEW",
                category="human_review",
                subject="evidence_classification",
                message=summary,
            )
        )
    else:
        summary = "Unable to reliably classify as simulated vs physical measurement."
        findings.append(
            Finding(
                code="UNCLASSIFIED_EVIDENCE_REVIEW",
                category="human_review",
                subject="evidence_classification",
                message=summary,
            )
        )

    return (
        EvidenceClassification(
            classification=classification,
            declared_type=declared_raw,
            inferred_type=inferred,
            is_physical_measurement=is_physical,
            contradiction=contradiction,
            signals=sim_signals + phys_signals,
            summary=summary,
        ),
        findings,
    )


def verify_provenance(
    data: NormalizedEvidenceInput,
) -> tuple[list[ProvenanceCheck], list[Finding]]:
    """Verify commit SHA, CI run link, timestamp, and execution environment metadata."""
    checks: list[ProvenanceCheck] = []
    findings: list[Finding] = []

    # 1. Commit SHA
    commit_sha = data.git.get("commit_sha")
    if commit_sha is None or (isinstance(commit_sha, str) and not commit_sha.strip()):
        checks.append(
            ProvenanceCheck(
                field="git.commit_sha",
                status=STATUS_MISSING,
                value=None,
                message="Missing git commit SHA; result cannot be tied to an exact code revision.",
            )
        )
        findings.append(
            Finding(
                code="MISSING_COMMIT_SHA",
                category="missing",
                subject="provenance.git.commit_sha",
                message="Missing 40-character git commit SHA.",
            )
        )
    elif isinstance(commit_sha, str) and _HEX_40_RE.match(commit_sha.strip()):
        sha_clean = commit_sha.strip()
        checks.append(
            ProvenanceCheck(
                field="git.commit_sha",
                status=STATUS_PASS,
                value=sha_clean,
                message=f"Valid 40-character git commit SHA ({sha_clean[:12]}).",
            )
        )
        findings.append(
            Finding(
                code="PROVENANCE_COMMIT_SHA",
                category="passed",
                subject="provenance.git.commit_sha",
                message=f"Valid 40-character commit SHA recorded: {sha_clean}.",
            )
        )
    elif isinstance(commit_sha, str) and _HEX_SHORT_RE.match(commit_sha.strip()):
        checks.append(
            ProvenanceCheck(
                field="git.commit_sha",
                status=STATUS_MISSING,
                value=commit_sha.strip(),
                message="Commit SHA is abbreviated; a full 40-character SHA is required for unambiguous provenance.",
            )
        )
        findings.append(
            Finding(
                code="SHORT_COMMIT_SHA",
                category="missing",
                subject="provenance.git.commit_sha",
                message=f"Abbreviated commit SHA '{commit_sha.strip()}' is ambiguous; need full 40-char SHA.",
            )
        )
    else:
        checks.append(
            ProvenanceCheck(
                field="git.commit_sha",
                status=STATUS_FAIL,
                value=commit_sha,
                message=f"Invalid git commit SHA format: {commit_sha!r}.",
            )
        )
        findings.append(
            Finding(
                code="CORRUPTED_COMMIT_SHA",
                category="failed",
                subject="provenance.git.commit_sha",
                message=f"Invalid git commit SHA format: {commit_sha!r}.",
            )
        )

    if data.git.get("dirty") is True:
        findings.append(
            Finding(
                code="DIRTY_WORKING_TREE",
                category="human_review",
                subject="provenance.git.dirty",
                message="Git working tree was marked dirty; results may include uncommitted local changes.",
            )
        )

    # 2. CI run URL
    run_url = data.ci.get("run_url")
    if run_url is None or (isinstance(run_url, str) and not run_url.strip()):
        checks.append(
            ProvenanceCheck(
                field="ci.run_url",
                status=STATUS_MISSING,
                value=None,
                message="Missing CI run URL; execution cannot be traced to an auditable CI job.",
            )
        )
        findings.append(
            Finding(
                code="MISSING_CI_RUN_URL",
                category="missing",
                subject="provenance.ci.run_url",
                message="Missing CI run URL / execution link.",
            )
        )
    elif isinstance(run_url, str):
        parsed = urlparse(run_url.strip())
        if parsed.scheme in ("http", "https") and bool(parsed.netloc):
            checks.append(
                ProvenanceCheck(
                    field="ci.run_url",
                    status=STATUS_PASS,
                    value=run_url.strip(),
                    message=f"CI run URL recorded: {run_url.strip()}",
                )
            )
            findings.append(
                Finding(
                    code="PROVENANCE_CI_RUN_URL",
                    category="passed",
                    subject="provenance.ci.run_url",
                    message=f"CI run URL recorded: {run_url.strip()}.",
                )
            )
        else:
            checks.append(
                ProvenanceCheck(
                    field="ci.run_url",
                    status=STATUS_FAIL,
                    value=run_url,
                    message=f"Malformed CI run URL: {run_url!r}.",
                )
            )
            findings.append(
                Finding(
                    code="CORRUPTED_CI_RUN_URL",
                    category="failed",
                    subject="provenance.ci.run_url",
                    message=f"Malformed CI run URL: {run_url!r}.",
                )
            )
    else:
        checks.append(
            ProvenanceCheck(
                field="ci.run_url",
                status=STATUS_FAIL,
                value=run_url,
                message=f"CI run URL must be a string, got {type(run_url).__name__}.",
            )
        )
        findings.append(
            Finding(
                code="CORRUPTED_CI_RUN_URL",
                category="failed",
                subject="provenance.ci.run_url",
                message=f"CI run URL must be a string, got {type(run_url).__name__}.",
            )
        )

    # 3. Timestamp (ISO-8601 with explicit timezone / UTC)
    raw_ts = data.generated_at_utc
    if raw_ts is None or (isinstance(raw_ts, str) and not raw_ts.strip()):
        checks.append(
            ProvenanceCheck(
                field="timestamp",
                status=STATUS_MISSING,
                value=None,
                message="Missing execution timestamp (ISO-8601 UTC).",
            )
        )
        findings.append(
            Finding(
                code="MISSING_TIMESTAMP",
                category="missing",
                subject="provenance.timestamp",
                message="Missing ISO-8601 UTC execution timestamp.",
            )
        )
    elif isinstance(raw_ts, str):
        ts_clean = raw_ts.strip()
        try:
            parsed_dt = datetime.fromisoformat(ts_clean.replace("Z", "+00:00"))
        except ValueError:
            parsed_dt = None
        if parsed_dt is None:
            checks.append(
                ProvenanceCheck(
                    field="timestamp",
                    status=STATUS_FAIL,
                    value=raw_ts,
                    message=f"Unparseable ISO-8601 timestamp: {raw_ts!r}.",
                )
            )
            findings.append(
                Finding(
                    code="CORRUPTED_TIMESTAMP",
                    category="failed",
                    subject="provenance.timestamp",
                    message=f"Unparseable ISO-8601 timestamp: {raw_ts!r}.",
                )
            )
        elif parsed_dt.tzinfo is None:
            checks.append(
                ProvenanceCheck(
                    field="timestamp",
                    status=STATUS_FAIL,
                    value=raw_ts,
                    message=f"Timestamp '{raw_ts}' is missing timezone / UTC offset.",
                )
            )
            findings.append(
                Finding(
                    code="AMBIGUOUS_TIMESTAMP_TIMEZONE",
                    category="failed",
                    subject="provenance.timestamp",
                    message=f"Timestamp '{raw_ts}' lacks timezone/UTC offset.",
                )
            )
        else:
            checks.append(
                ProvenanceCheck(
                    field="timestamp",
                    status=STATUS_PASS,
                    value=ts_clean,
                    message=f"Valid timezone-aware timestamp recorded: {ts_clean}.",
                )
            )
            findings.append(
                Finding(
                    code="PROVENANCE_TIMESTAMP",
                    category="passed",
                    subject="provenance.timestamp",
                    message=f"Valid UTC/timezone-aware timestamp recorded: {ts_clean}.",
                )
            )
    else:
        checks.append(
            ProvenanceCheck(
                field="timestamp",
                status=STATUS_FAIL,
                value=raw_ts,
                message=f"Timestamp must be an ISO-8601 string, got {type(raw_ts).__name__}.",
            )
        )
        findings.append(
            Finding(
                code="CORRUPTED_TIMESTAMP",
                category="failed",
                subject="provenance.timestamp",
                message=f"Timestamp must be a string, got {type(raw_ts).__name__}.",
            )
        )

    # 4. Execution environment (host OS/runtime + solver version)
    host_missing: list[str] = []
    for env_key in ("os", "machine", "python_version"):
        val = data.environment.get(env_key)
        if not isinstance(val, str) or not val.strip():
            host_missing.append(env_key)

    if not host_missing:
        env_summary = (
            f"{data.environment['os']} ({data.environment['machine']}), "
            f"Python {data.environment['python_version']}"
        )
        checks.append(
            ProvenanceCheck(
                field="environment.host",
                status=STATUS_PASS,
                value=env_summary,
                message=f"Host execution environment recorded: {env_summary}.",
            )
        )
        findings.append(
            Finding(
                code="PROVENANCE_HOST_ENVIRONMENT",
                category="passed",
                subject="provenance.environment.host",
                message=f"Host execution environment recorded: {env_summary}.",
            )
        )
    else:
        checks.append(
            ProvenanceCheck(
                field="environment.host",
                status=STATUS_MISSING,
                value=None,
                message=f"Missing host execution environment fields: {', '.join(host_missing)}.",
            )
        )
        findings.append(
            Finding(
                code="MISSING_HOST_ENVIRONMENT",
                category="missing",
                subject="provenance.environment.host",
                message=f"Missing host execution environment metadata: {', '.join(host_missing)}.",
            )
        )

    solvers_recorded = [
        f"{b.solver} {b.solver_version}"
        for b in data.benchmarks
        if b.solver and b.solver_version
    ]
    if solvers_recorded:
        summary_str = ", ".join(sorted(set(solvers_recorded)))
        checks.append(
            ProvenanceCheck(
                field="environment.solver",
                status=STATUS_PASS,
                value=summary_str,
                message=f"Solver and version recorded: {summary_str}.",
            )
        )
        findings.append(
            Finding(
                code="PROVENANCE_SOLVER_VERSION",
                category="passed",
                subject="provenance.environment.solver",
                message=f"Solver and version recorded: {summary_str}.",
            )
        )
    else:
        checks.append(
            ProvenanceCheck(
                field="environment.solver",
                status=STATUS_MISSING,
                value=None,
                message="Missing solver name and/or solver version.",
            )
        )
        findings.append(
            Finding(
                code="MISSING_SOLVER_VERSION",
                category="missing",
                subject="provenance.environment.solver",
                message="Missing solver name and/or solver version metadata.",
            )
        )

    return checks, findings


def _manifest_entry_path(item: dict[str, Any]) -> tuple[Any, str | None]:
    """Return the manifest path from 'path' or Phase 5.1 'relative_path'.

    Returns (path_value, conflict_message). conflict_message is set when both keys are
    present and name different files, so a contradictory manifest entry is never trusted.
    """
    has_path = "path" in item and item.get("path") is not None
    has_relative = "relative_path" in item and item.get("relative_path") is not None
    path_val = item.get("path")
    rel_val = item.get("relative_path")
    if has_path and has_relative:
        if (
            isinstance(path_val, str)
            and isinstance(rel_val, str)
            and path_val.strip()
            and rel_val.strip()
        ):
            left_norm = path_val
            right_norm = rel_val
            if left_norm != right_norm:
                return (
                    path_val,
                    (
                        "CONTRADICTION: Artifact manifest entry declares conflicting paths: "
                        f"path={path_val!r} vs relative_path={rel_val!r}."
                    ),
                )
            return path_val, None
        # One of the two declarations is unusable; do not silently prefer the other.
        bad = path_val if not (isinstance(path_val, str) and path_val.strip()) else rel_val
        return (
            bad,
            (
                "Artifact manifest entry declares both 'path' and 'relative_path', but one is "
                f"not a non-empty string path (path={path_val!r}, relative_path={rel_val!r})."
            ),
        )
    if has_path:
        return path_val, None
    if has_relative:
        return rel_val, None
    return None, None


def verify_artifacts(
    data: NormalizedEvidenceInput,
    *,
    artifacts_dir: str | Path | None = None,
    require_complete_directory_coverage: bool = True,
    require_full_artifacts_scan: bool = False,
) -> tuple[list[ArtifactAuditEntry], list[Finding]]:
    """Audit artifact manifests, SHA-256 integrity, and unavailable/ephemeral source paths."""
    entries: list[ArtifactAuditEntry] = []
    findings: list[Finding] = []
    base_dir = (
        validate_filesystem_path(artifacts_dir).resolve()
        if artifacts_dir is not None
        else None
    )
    guard = ManifestGuard(base_dir)

    manifest_declared = bool(data.artifacts)
    if manifest_declared:
        for item in data.artifacts:
            bench = str(item.get("benchmark") or "unknown")
            role = str(item.get("role") or "artifact")
            rel_path_raw, path_conflict = _manifest_entry_path(item)
            sha_raw = item.get("sha256")

            if path_conflict is not None:
                entries.append(
                    ArtifactAuditEntry(
                        benchmark=bench,
                        role=role,
                        path=str(rel_path_raw),
                        status=STATUS_FAIL,
                        message=path_conflict,
                    )
                )
                findings.append(
                    Finding(
                        code="CONTRADICTORY_ARTIFACT_PATH",
                        category="failed",
                        subject=f"artifacts.{bench}.{role}",
                        message=path_conflict,
                    )
                )
                continue
            size_raw = item.get("size_bytes")

            if not isinstance(rel_path_raw, str) or not rel_path_raw.strip():
                entries.append(
                    ArtifactAuditEntry(
                        benchmark=bench,
                        role=role,
                        path=str(rel_path_raw),
                        status=STATUS_FAIL,
                        message="Artifact entry is missing a valid path.",
                    )
                )
                findings.append(
                    Finding(
                        code="CORRUPTED_ARTIFACT_ENTRY",
                        category="failed",
                        subject=f"artifacts.{bench}.{role}",
                        message="Artifact manifest entry has a missing or non-string path.",
                    )
                )
                continue

            rel_path = rel_path_raw
            if guard.reject(item, rel_path, entries, findings):
                continue
            if not isinstance(sha_raw, str) or not _SHA256_RE.match(sha_raw.strip()):
                entries.append(
                    ArtifactAuditEntry(
                        benchmark=bench,
                        role=role,
                        path=rel_path,
                        status=STATUS_FAIL,
                        expected_sha256=str(sha_raw) if sha_raw is not None else None,
                        message=f"Invalid SHA-256 digest format for '{rel_path}'.",
                    )
                )
                findings.append(
                    Finding(
                        code="CORRUPTED_ARTIFACT_SHA256",
                        category="failed",
                        subject=f"artifacts.{bench}.{role}",
                        message=f"Artifact '{rel_path}' has an invalid SHA-256 digest: {sha_raw!r}.",
                    )
                )
                continue

            expected_sha = sha_raw.strip().lower()

            if base_dir is None:
                entries.append(
                    ArtifactAuditEntry(
                        benchmark=bench,
                        role=role,
                        path=rel_path,
                        status=STATUS_UNVERIFIED,
                        expected_sha256=expected_sha,
                        message="SHA-256 recorded in manifest, but local artifact directory was not supplied for byte-level verification.",
                    )
                )
                findings.append(
                    Finding(
                        code="ARTIFACT_NOT_LOCALLY_VERIFIED",
                        category="missing",
                        subject=f"artifacts.{bench}.{role}",
                        message=(
                            f"Artifact '{rel_path}' declares SHA-256 {expected_sha[:12]}..., "
                            "but --artifacts-dir was not provided to verify file bytes on disk."
                        ),
                    )
                )
                continue

            # Guard against absolute paths or path traversal escaping base_dir
            candidate_rel = Path(rel_path)
            if candidate_rel.is_absolute():
                entries.append(
                    ArtifactAuditEntry(
                        benchmark=bench,
                        role=role,
                        path=rel_path,
                        status=STATUS_FAIL,
                        expected_sha256=expected_sha,
                        message="Absolute artifact paths are rejected during local verification.",
                    )
                )
                findings.append(
                    Finding(
                        code="UNSAFE_ARTIFACT_PATH",
                        category="failed",
                        subject=f"artifacts.{bench}.{role}",
                        message=f"Rejected absolute artifact path '{rel_path}'.",
                    )
                )
                continue

            resolved = (base_dir / candidate_rel).resolve()
            try:
                resolved.relative_to(base_dir)
            except ValueError:
                entries.append(
                    ArtifactAuditEntry(
                        benchmark=bench,
                        role=role,
                        path=rel_path,
                        status=STATUS_FAIL,
                        expected_sha256=expected_sha,
                        message="Path traversal outside artifacts directory is rejected.",
                    )
                )
                findings.append(
                    Finding(
                        code="UNSAFE_ARTIFACT_PATH",
                        category="failed",
                        subject=f"artifacts.{bench}.{role}",
                        message=f"Rejected path traversal in artifact path '{rel_path}'.",
                    )
                )
                continue

            if not resolved.is_file():
                entries.append(
                    ArtifactAuditEntry(
                        benchmark=bench,
                        role=role,
                        path=rel_path,
                        status=STATUS_MISSING,
                        expected_sha256=expected_sha,
                        message=f"Artifact file not found at '{resolved}'.",
                    )
                )
                findings.append(
                    Finding(
                        code="UNAVAILABLE_ARTIFACT_FILE",
                        category="missing",
                        subject=f"artifacts.{bench}.{role}",
                        message=f"Declared artifact '{rel_path}' is missing from artifacts directory.",
                    )
                )
                continue

            try:
                actual_sha, actual_size = guard.read(resolved)
            except InputSafetyError as exc:
                artifact_failure(
                    item, rel_path, exc.code, f"Artifact '{rel_path}': {exc}", entries, findings
                )
                continue
            except OSError as exc:
                artifact_failure(
                    item, rel_path, "ARTIFACT_READ_ERROR",
                    f"Artifact '{rel_path}' could not be read: {exc.strerror or type(exc).__name__}.",
                    entries, findings,
                )
                continue

            if size_raw is not None:
                if isinstance(size_raw, bool) or not isinstance(size_raw, int) or actual_size != size_raw:
                    entries.append(
                        ArtifactAuditEntry(
                            benchmark=bench,
                            role=role,
                            path=rel_path,
                            status=STATUS_FAIL,
                            expected_sha256=expected_sha,
                            message=f"Size mismatch: expected {size_raw} bytes, found {actual_size} bytes.",
                        )
                    )
                    findings.append(
                        Finding(
                            code="ARTIFACT_SIZE_MISMATCH",
                            category="failed",
                            subject=f"artifacts.{bench}.{role}",
                            message=(
                                f"Artifact '{rel_path}' size mismatch: expected {size_raw} bytes, "
                                f"found {actual_size} bytes."
                            ),
                        )
                    )
                    continue

            if actual_sha != expected_sha:
                entries.append(
                    ArtifactAuditEntry(
                        benchmark=bench,
                        role=role,
                        path=rel_path,
                        status=STATUS_FAIL,
                        expected_sha256=expected_sha,
                        actual_sha256=actual_sha,
                        message=f"SHA-256 mismatch: expected {expected_sha[:12]}..., got {actual_sha[:12]}...",
                    )
                )
                findings.append(
                    Finding(
                        code="ARTIFACT_SHA256_MISMATCH",
                        category="failed",
                        subject=f"artifacts.{bench}.{role}",
                        message=(
                            f"Artifact '{rel_path}' failed SHA-256 integrity check "
                            f"(expected {expected_sha[:12]}..., actual {actual_sha[:12]}...)."
                        ),
                    )
                )
            else:
                entries.append(
                    ArtifactAuditEntry(
                        benchmark=bench,
                        role=role,
                        path=rel_path,
                        status=STATUS_PASS,
                        expected_sha256=expected_sha,
                        actual_sha256=actual_sha,
                        message=f"SHA-256 verified ({actual_sha[:12]}...).",
                    )
                )
                findings.append(
                    Finding(
                        code="ARTIFACT_SHA256_VERIFIED",
                        category="passed",
                        subject=f"artifacts.{bench}.{role}",
                        message=f"Verified artifact '{rel_path}' SHA-256 ({actual_sha[:12]}...).",
                    )
                )
    if not manifest_declared:
        findings.append(
            Finding(
                code="MISSING_ARTIFACT_MANIFEST",
                category="missing",
                subject="artifacts",
                message="Report contains no artifact manifest or SHA-256 file integrity hashes.",
            )
        )
        # Inspect raw source file references inside benchmark details
        for bench in data.benchmarks:
            for key in _SOURCE_PATH_KEYS:
                raw_ref = bench.details.get(key)
                if not isinstance(raw_ref, str) or not raw_ref.strip():
                    continue
                ref_path = raw_ref.strip()
                if is_ephemeral_path(ref_path):
                    entries.append(
                        ArtifactAuditEntry(
                            benchmark=bench.name,
                            role=key,
                            path=ref_path,
                            status=STATUS_MISSING,
                            message="Points to an ephemeral CI/temp path with no SHA-256 hash or persisted artifact.",
                        )
                    )
                    findings.append(
                        Finding(
                            code="EPHEMERAL_SOURCE_ARTIFACT",
                            category="missing",
                            subject=f"{bench.name}.{key}",
                            message=(
                                f"Source artifact '{key}' points to unavailable ephemeral path "
                                f"'{ref_path}' with no SHA-256 integrity hash."
                            ),
                        )
                    )
                else:
                    entries.append(
                        ArtifactAuditEntry(
                            benchmark=bench.name,
                            role=key,
                            path=ref_path,
                            status=STATUS_MISSING,
                            message="Referenced without SHA-256 hash or persisted artifact manifest.",
                        )
                    )
                    findings.append(
                        Finding(
                            code="UNHASHED_SOURCE_ARTIFACT",
                            category="missing",
                            subject=f"{bench.name}.{key}",
                            message=(
                                f"Source artifact '{key}' ('{ref_path}') is referenced without "
                                "a SHA-256 hash or verified local file."
                            ),
                        )
                    )

    if manifest_declared:
        _audit_referenced_sources(
            data,
            entries,
            findings,
            base_dir=base_dir,
            source_path=data.source_path,
            require_complete_directory_coverage=require_complete_directory_coverage,
        )

    if require_full_artifacts_scan:
        _audit_full_artifacts_directory(entries, findings, base_dir)

    return entries, findings


def _audit_full_artifacts_directory(
    entries: list[ArtifactAuditEntry],
    findings: list[Finding],
    base_dir: Path | None,
) -> None:
    """Scan the entire artifacts directory because the auditor policy requires it."""
    if base_dir is None or not base_dir.is_dir():
        findings.append(
            Finding(
                code="UNVERIFIED_DIRECTORY_CONTENTS",
                category="missing",
                subject="policy.artifacts_dir",
                message=(
                    "Auditor policy requires a full scan of --artifacts-dir, but that "
                    "directory was not supplied or is not an accessible directory."
                ),
            )
        )
        return
    _audit_directory_reference(
        "policy",
        "artifacts_dir",
        str(base_dir),
        manifest=list(entries),
        entries=entries,
        findings=findings,
        base_dir=base_dir,
        require_complete_directory_coverage=True,
        full_scan=True,
    )


def _normalize_rel_path(raw: str) -> str | None:
    """Return a canonical POSIX relative path, or None for unsafe or aliased paths."""
    return canonical_relative_path(raw)


def _is_absolute_ref(raw: str) -> bool:
    text = raw.strip().replace("\\", "/")
    return text.startswith("/") or (len(text) > 1 and text[1] == ":")


def _safe_resolve_under(base: Path, rel: str) -> Path | None:
    normalized = _normalize_rel_path(rel)
    if normalized is None:
        return None
    try:
        resolved = (base / normalized).resolve()
        resolved.relative_to(base)
    except (OSError, ValueError, RuntimeError):
        return None
    return resolved


def _collect_source_references(
    benchmark: NormalizedBenchmark,
) -> tuple[list[tuple[str, str]], list[Finding]]:
    """Return (role, path) source references declared by a benchmark, plus malformed-reference findings."""
    refs: list[tuple[str, str]] = []
    problems: list[Finding] = []
    containers: list[tuple[str, dict[str, Any]]] = [("details", benchmark.details)]
    if benchmark.raw is not benchmark.details:
        containers.append(("benchmark", benchmark.raw))

    seen: set[tuple[str, str]] = set()
    for where, container in containers:
        for key in _SOURCE_PATH_KEYS:
            if key not in container:
                continue
            value = container.get(key)
            if isinstance(value, str) and value.strip():
                item = (key, value.strip())
                if item not in seen:
                    seen.add(item)
                    refs.append(item)
            else:
                problems.append(
                    Finding(
                        code="MALFORMED_SOURCE_ARTIFACT_REFERENCE",
                        category="failed",
                        subject=f"{benchmark.name}.{key}",
                        message=(
                            f"Source artifact reference '{where}.{key}' must be a non-empty "
                            f"string path, got {value!r}."
                        ),
                    )
                )

        if "source_artifacts" not in container:
            continue
        raw_sources = container.get("source_artifacts")
        extracted: list[Any]
        if isinstance(raw_sources, str):
            extracted = [raw_sources]
        elif isinstance(raw_sources, list):
            extracted = list(raw_sources)
        elif isinstance(raw_sources, dict):
            extracted = list(raw_sources.values())
        else:
            extracted = []
            problems.append(
                Finding(
                    code="MALFORMED_SOURCE_ARTIFACT_REFERENCE",
                    category="failed",
                    subject=f"{benchmark.name}.source_artifacts",
                    message=(
                        "Field 'source_artifacts' must be a path string, list, or object, "
                        f"got {type(raw_sources).__name__}."
                    ),
                )
            )
        for idx, item_value in enumerate(extracted):
            path_value: Any = item_value
            if isinstance(item_value, dict):
                path_value = item_value.get("path", item_value.get("relative_path"))
            if isinstance(path_value, str) and path_value.strip():
                item = ("source_artifacts", path_value.strip())
                if item not in seen:
                    seen.add(item)
                    refs.append(item)
            else:
                problems.append(
                    Finding(
                        code="MALFORMED_SOURCE_ARTIFACT_REFERENCE",
                        category="failed",
                        subject=f"{benchmark.name}.source_artifacts[{idx}]",
                        message=(
                            f"Source artifact reference 'source_artifacts[{idx}]' must be a "
                            f"non-empty string path, got {item_value!r}."
                        ),
                    )
                )
    return refs, problems


def _is_directory_reference(
    ref_path: str,
    *,
    role: str,
    base_dir: Path | None,
    report_dir: Path | None,
) -> bool:
    """Return True when a referenced source path names a directory rather than a single file."""
    if role == "case_dir" or role.endswith("_dir"):
        return True
    stripped = ref_path.strip().replace("\\", "/")
    if stripped.endswith("/"):
        return True
    if _is_absolute_ref(ref_path):
        if base_dir is None:
            return False
        try:
            candidate = Path(ref_path).resolve()
            candidate.relative_to(base_dir)
        except (OSError, ValueError):
            return False
        return candidate.is_dir()
    for root in (base_dir, report_dir):
        if root is None:
            continue
        located = _safe_resolve_under(root, ref_path)
        if located is not None and located.is_dir():
            return True
    return False


def _relative_display(path: str | Path | None, root: Path) -> str:
    if path is None:
        return "."
    try:
        return Path(path).relative_to(root).as_posix()
    except ValueError:
        return Path(path).name or "."


def _walk_directory_files(
    dir_resolved: Path,
    *,
    base_dir: Path,
    errors: list[str] | None = None,
    aliases: list[str] | None = None,
) -> tuple[list[Path], list[str]]:
    """Collect directory files and flag unsafe symlinks; traversal errors are never ignored."""
    files: list[Path] = []
    unsafe_symlinks: list[str] = []
    collected = errors if errors is not None else []
    count = 0

    def on_error(exc: OSError) -> None:
        location = _relative_display(exc.filename, dir_resolved)
        reason = exc.strerror or type(exc).__name__
        collected.append(f"{location}: {reason}")

    for dirpath, dirnames, filenames in os.walk(
        dir_resolved, onerror=on_error, followlinks=False
    ):
        current = Path(dirpath)
        count += len(dirnames) + len(filenames)
        if count > MAX_DIRECTORY_ENTRIES:
            collected.append(
                f"Directory scan exceeds the limit of {MAX_DIRECTORY_ENTRIES} entries."
            )
            break
        dirnames.sort()
        filenames.sort()
        for name in list(dirnames):
            full = current / name
            if full.is_symlink():
                dirnames.remove(name)
                _record_alias(full, dir_resolved, aliases)
                _check_walk_link(full, dir_resolved, base_dir, unsafe_symlinks, directory=True)
        for name in filenames:
            full = current / name
            if full.is_symlink():
                _record_alias(full, dir_resolved, aliases)
                target = _check_walk_link(
                    full, dir_resolved, base_dir, unsafe_symlinks, directory=False
                )
                if target is not None:
                    files.append(target)
            else:
                files.append(full.resolve())
    if errors is None and collected:
        raise InputSafetyError(
            "Directory traversal failed: " + "; ".join(collected[:10]),
            "DIRECTORY_TRAVERSAL_ERROR",
        )
    return sorted(set(files)), sorted(set(unsafe_symlinks))


def _record_alias(full: Path, dir_resolved: Path, aliases: list[str] | None) -> None:
    if aliases is not None:
        aliases.append(full.relative_to(dir_resolved).as_posix())


def _full_scan_alias_findings(aliases: list[str]) -> list[Finding]:
    if not aliases:
        return []
    return [
        Finding(
            code="INCOMPLETE_DIRECTORY_COVERAGE",
            category="missing",
            subject="policy.artifacts_dir",
            message=(
                "Full artifacts scan found symbolic-link entries that are not themselves "
                "listed and SHA-256 verified in the manifest: "
                + ", ".join(sorted(aliases)[:10]) + "."
            ),
        )
    ]


def _check_walk_link(
    full: Path,
    dir_resolved: Path,
    base_dir: Path,
    unsafe_symlinks: list[str],
    *,
    directory: bool,
) -> Path | None:
    try:
        target = full.resolve()
        target.relative_to(dir_resolved)
        target.relative_to(base_dir)
        safe = target.exists() if directory else target.is_file()
    except (OSError, ValueError, RuntimeError):
        safe = False
    if not safe:
        unsafe_symlinks.append(full.relative_to(dir_resolved).as_posix())
        return None
    return target


def _directory_special_findings(
    disk_files: list[Path],
    *,
    base_dir: Path,
    subject: str,
) -> list[Finding]:
    findings: list[Finding] = []
    for path in disk_files:
        try:
            info = os.lstat(path)
        except OSError as exc:
            findings.append(
                Finding(
                    code="DIRECTORY_TRAVERSAL_ERROR",
                    category="missing",
                    subject=subject,
                    message=(
                        f"Could not inspect directory entry '{_relative_display(path, base_dir)}': "
                        f"{exc.strerror or type(exc).__name__}."
                    ),
                )
            )
            continue
        if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            findings.append(
                Finding(
                    code="ARTIFACT_HARDLINK_REJECTED",
                    category="failed",
                    subject=subject,
                    message=(
                        f"Directory entry '{_relative_display(path, base_dir)}' is a hard-linked "
                        "file and was rejected."
                    ),
                )
            )
    return findings


def _record_traversal_errors(
    bench_name: str,
    role: str,
    ref_path: str,
    errors: list[str],
    entries: list[ArtifactAuditEntry],
    findings: list[Finding],
) -> None:
    subject = f"{bench_name}.{role}"
    message = (
        f"Source directory '{role}' ('{ref_path}') could not be fully scanned: "
        + "; ".join(errors[:10])
        + "."
    )
    entries.append(
        ArtifactAuditEntry(
            benchmark=bench_name,
            role=role,
            path=ref_path,
            status=STATUS_MISSING,
            message=message,
        )
    )
    findings.append(
        Finding(
            code="DIRECTORY_TRAVERSAL_ERROR",
            category="missing",
            subject=subject,
            message=message,
        )
    )
    findings.append(
        Finding(
            code="INCOMPLETE_DIRECTORY_COVERAGE",
            category="missing",
            subject=subject,
            message="Directory coverage is incomplete because traversal did not finish.",
        )
    )


def _resolve_referenced_directory(
    ref_path: str,
    *,
    base_dir: Path,
) -> tuple[Path | None, str | None]:
    """Resolve a directory reference under base_dir. Returns (dir_path, error_kind)."""
    if _is_absolute_ref(ref_path):
        try:
            candidate = Path(ref_path).resolve()
            candidate.relative_to(base_dir)
        except (OSError, ValueError):
            return None, "ephemeral" if is_ephemeral_path(ref_path) else "unaccounted"
        if not candidate.is_dir():
            return None, "ephemeral" if is_ephemeral_path(ref_path) else "unaccounted"
        return candidate, None

    candidate = _safe_resolve_under(base_dir, ref_path)
    if candidate is None:
        return None, "unsafe"
    if not candidate.is_dir():
        return None, "unaccounted"
    return candidate, None


def _build_manifest_index(
    manifest: list[ArtifactAuditEntry],
    *,
    base_dir: Path,
) -> dict[Path, list[ArtifactAuditEntry]]:
    index: dict[Path, list[ArtifactAuditEntry]] = {}
    for entry in manifest:
        if not entry.path or entry.path == "None":
            continue
        resolved = _safe_resolve_under(base_dir, entry.path)
        if resolved is not None:
            index.setdefault(resolved, []).append(entry)
    return index


def _audit_directory_reference(
    bench_name: str,
    role: str,
    ref_path: str,
    *,
    manifest: list[ArtifactAuditEntry],
    entries: list[ArtifactAuditEntry],
    findings: list[Finding],
    base_dir: Path | None,
    require_complete_directory_coverage: bool,
    full_scan: bool = False,
) -> None:
    """Verify whole-directory completeness: every file inside the directory must be manifest-verified."""
    subject = f"{bench_name}.{role}"

    if not _is_absolute_ref(ref_path) and _normalize_rel_path(ref_path) is None:
        entries.append(
            ArtifactAuditEntry(
                benchmark=bench_name,
                role=role,
                path=ref_path,
                status=STATUS_FAIL,
                message="Referenced source directory path is unsafe (path traversal) and was rejected.",
            )
        )
        findings.append(
            Finding(
                code="UNSAFE_SOURCE_ARTIFACT_PATH",
                category="failed",
                subject=subject,
                message=f"Rejected unsafe source directory reference '{role}' ('{ref_path}').",
            )
        )
        return

    if base_dir is None:
        if is_ephemeral_path(ref_path):
            entries.append(
                ArtifactAuditEntry(
                    benchmark=bench_name,
                    role=role,
                    path=ref_path,
                    status=STATUS_MISSING,
                    message="Referenced source directory points to an ephemeral CI/temp path; persisted artifacts cannot substitute for it.",
                )
            )
            findings.append(
                Finding(
                    code="EPHEMERAL_SOURCE_ARTIFACT",
                    category="missing",
                    subject=subject,
                    message=(
                        f"Source directory '{role}' points to unavailable ephemeral path "
                        f"'{ref_path}'; other verified artifacts do not cover it."
                    ),
                )
            )
            return
        entries.append(
            ArtifactAuditEntry(
                benchmark=bench_name,
                role=role,
                path=ref_path,
                status=STATUS_MISSING,
                message="Directory contents cannot be verified for completeness without --artifacts-dir.",
            )
        )
        findings.append(
            Finding(
                code="UNVERIFIED_DIRECTORY_CONTENTS",
                category="missing",
                subject=subject,
                message=(
                    f"Source directory '{role}' ('{ref_path}') cannot be verified as complete "
                    "without inspecting its full contents under --artifacts-dir; individual "
                    "manifest entries inside the directory do not establish directory completeness."
                ),
            )
        )
        return

    dir_resolved, err_kind = _resolve_referenced_directory(ref_path, base_dir=base_dir)
    if dir_resolved is None:
        if err_kind == "unsafe":
            entries.append(
                ArtifactAuditEntry(
                    benchmark=bench_name,
                    role=role,
                    path=ref_path,
                    status=STATUS_FAIL,
                    message="Referenced source directory path is unsafe (path traversal) and was rejected.",
                )
            )
            findings.append(
                Finding(
                    code="UNSAFE_SOURCE_ARTIFACT_PATH",
                    category="failed",
                    subject=subject,
                    message=f"Rejected unsafe source directory reference '{role}' ('{ref_path}').",
                )
            )
        elif err_kind == "ephemeral":
            entries.append(
                ArtifactAuditEntry(
                    benchmark=bench_name,
                    role=role,
                    path=ref_path,
                    status=STATUS_MISSING,
                    message="Referenced source directory points to an ephemeral CI/temp path; persisted artifacts cannot substitute for it.",
                )
            )
            findings.append(
                Finding(
                    code="EPHEMERAL_SOURCE_ARTIFACT",
                    category="missing",
                    subject=subject,
                    message=(
                        f"Source directory '{role}' points to unavailable ephemeral path "
                        f"'{ref_path}'; other verified artifacts do not cover it."
                    ),
                )
            )
        else:
            entries.append(
                ArtifactAuditEntry(
                    benchmark=bench_name,
                    role=role,
                    path=ref_path,
                    status=STATUS_MISSING,
                    message="Referenced source directory does not exist under --artifacts-dir.",
                )
            )
            findings.append(
                Finding(
                    code="UNACCOUNTED_SOURCE_ARTIFACT",
                    category="missing",
                    subject=subject,
                    message=(
                        f"Source directory '{role}' ('{ref_path}') referenced by benchmark "
                        f"'{bench_name}' does not exist under --artifacts-dir."
                    ),
                )
            )
        return

    traversal_errors: list[str] = []
    aliases: list[str] = []
    disk_files, unsafe_symlinks = _walk_directory_files(
        dir_resolved,
        base_dir=base_dir,
        errors=traversal_errors,
        aliases=aliases if full_scan else None,
    )
    findings.extend(_full_scan_alias_findings(aliases))
    if traversal_errors:
        _record_traversal_errors(
            bench_name, role, ref_path, traversal_errors, entries, findings
        )
        return
    findings.extend(
        _directory_special_findings(disk_files, base_dir=base_dir, subject=subject)
    )
    if unsafe_symlinks:
        sample = ", ".join(unsafe_symlinks[:10])
        entries.append(
            ArtifactAuditEntry(
                benchmark=bench_name,
                role=role,
                path=ref_path,
                status=STATUS_FAIL,
                message=f"Directory contains unsafe or escaping symlink(s): {sample}",
            )
        )
        findings.append(
            Finding(
                code="UNSAFE_SOURCE_ARTIFACT_PATH",
                category="failed",
                subject=subject,
                message=(
                    f"Source directory '{role}' ('{ref_path}') contains unsafe symlink(s) "
                    f"escaping the directory: {sample}."
                ),
            )
        )
        return

    if not disk_files:
        entries.append(
            ArtifactAuditEntry(
                benchmark=bench_name,
                role=role,
                path=ref_path,
                status=STATUS_MISSING,
                message="Referenced source directory contains zero files.",
            )
        )
        findings.append(
            Finding(
                code="EMPTY_SOURCE_DIRECTORY",
                category="missing",
                subject=subject,
                message=(
                    f"Source directory '{role}' ('{ref_path}') is empty and contains no "
                    "verifiable evidence files."
                ),
            )
        )
        return

    manifest_index = _build_manifest_index(manifest, base_dir=base_dir)
    dir_rel = dir_resolved.relative_to(base_dir).as_posix()
    dir_prefix = "" if dir_rel == "." else f"{dir_rel}/"

    verified_files: list[str] = []
    uncovered_files: list[str] = []
    failed_files: list[str] = []
    unverified_files: list[str] = []

    for file_path in disk_files:
        rel_str = file_path.relative_to(base_dir).as_posix()
        matched = manifest_index.get(file_path, [])
        if not matched:
            uncovered_files.append(rel_str)
        elif any(e.status == STATUS_FAIL for e in matched):
            failed_files.append(rel_str)
        elif any(e.status == STATUS_PASS for e in matched):
            verified_files.append(rel_str)
        else:
            unverified_files.append(rel_str)

    for entry in manifest:
        norm = _normalize_rel_path(entry.path) if entry.path else None
        if norm is None:
            continue
        if dir_prefix and not norm.startswith(dir_prefix):
            continue
        if entry.status == STATUS_FAIL and norm not in failed_files:
            failed_files.append(norm)
        elif entry.status not in (STATUS_PASS, STATUS_FAIL) and norm not in unverified_files:
            unverified_files.append(norm)

    if failed_files:
        sample = ", ".join(sorted(failed_files)[:10])
        findings.append(
            Finding(
                code="SOURCE_ARTIFACT_INTEGRITY_FAILED",
                category="failed",
                subject=subject,
                message=(
                    f"Source directory '{role}' ('{ref_path}') contains {len(failed_files)} file(s) "
                    f"that failed integrity verification: {sample}."
                ),
            )
        )

    if uncovered_files:
        sample = ", ".join(sorted(uncovered_files)[:10])
        if require_complete_directory_coverage:
            entries.append(
                ArtifactAuditEntry(
                    benchmark=bench_name,
                    role=role,
                    path=ref_path,
                    status=STATUS_MISSING,
                    message=(
                        f"{len(uncovered_files)} of {len(disk_files)} file(s) in directory are not "
                        f"listed and SHA-256 verified in the manifest: {sample}"
                    ),
                )
            )
            findings.append(
                Finding(
                    code="INCOMPLETE_DIRECTORY_COVERAGE",
                    category="missing",
                    subject=subject,
                    message=(
                        f"Source directory '{role}' ('{ref_path}') has incomplete manifest coverage: "
                        f"{len(verified_files)}/{len(disk_files)} file(s) verified, "
                        f"{len(uncovered_files)} unlisted/unhashed file(s) ({sample}). "
                        "Verified files inside a directory do not establish that the entire directory is complete."
                    ),
                )
            )
        else:
            findings.append(
                Finding(
                    code="DIRECTORY_COMPLETENESS_RELAXED",
                    category="human_review",
                    subject=subject,
                    message=(
                        f"Policy disabled require_complete_directory_coverage; source directory "
                        f"'{role}' ('{ref_path}') has {len(uncovered_files)} unlisted file(s) ({sample})."
                    ),
                )
            )

    if unverified_files:
        sample = ", ".join(sorted(unverified_files)[:10])
        findings.append(
            Finding(
                code="SOURCE_ARTIFACT_NOT_VERIFIED",
                category="missing",
                subject=subject,
                message=(
                    f"Source directory '{role}' ('{ref_path}') has {len(unverified_files)} manifest "
                    f"file(s) missing or unverified on disk: {sample}."
                ),
            )
        )

    if not failed_files and not unverified_files and (
        not uncovered_files or not require_complete_directory_coverage
    ):
        if verified_files:
            findings.append(
                Finding(
                    code="SOURCE_ARTIFACT_ACCOUNTED",
                    category="passed",
                    subject=subject,
                    message=(
                        f"Source directory '{role}' ('{ref_path}') is completely covered: "
                        f"all {len(verified_files)}/{len(disk_files)} file(s) are present and SHA-256 verified."
                    ),
                )
            )
        else:
            entries.append(
                ArtifactAuditEntry(
                    benchmark=bench_name,
                    role=role,
                    path=ref_path,
                    status=STATUS_MISSING,
                    message="Referenced source directory has zero manifest-verified files.",
                )
            )
            findings.append(
                Finding(
                    code="UNACCOUNTED_SOURCE_ARTIFACT",
                    category="missing",
                    subject=subject,
                    message=(
                        f"Source directory '{role}' ('{ref_path}') has no manifest-verified files."
                    ),
                )
            )


def _manifest_match(
    ref_path: str,
    *,
    manifest: list[ArtifactAuditEntry],
    base_dir: Path | None,
    report_dir: Path | None,
) -> ArtifactAuditEntry | None:
    """Find the manifest entry that is the same file as ref_path. Basename-only similarity never matches."""
    candidates = [entry for entry in manifest if entry.path and entry.path != "None"]

    if not _is_absolute_ref(ref_path):
        ref_norm = _normalize_rel_path(ref_path)
        if ref_norm is None:
            return None
        for entry in candidates:
            if _normalize_rel_path(entry.path) == ref_norm:
                return entry
        ref_locations: list[Path] = []
        for root in (base_dir, report_dir):
            if root is None:
                continue
            located = _safe_resolve_under(root, ref_path)
            if located is not None and located.is_file():
                ref_locations.append(located)
        if base_dir is not None:
            for entry in candidates:
                entry_resolved = _safe_resolve_under(base_dir, entry.path)
                if entry_resolved is None or not entry_resolved.is_file():
                    continue
                for located in ref_locations:
                    if located == entry_resolved or os.path.samefile(located, entry_resolved):
                        return entry
        return None

    if base_dir is None:
        return None
    ref_resolved = Path(ref_path).resolve()
    if not ref_resolved.is_file():
        return None
    try:
        ref_resolved.relative_to(base_dir)
    except ValueError:
        return None
    for entry in candidates:
        entry_resolved = _safe_resolve_under(base_dir, entry.path)
        if entry_resolved is None or not entry_resolved.is_file():
            continue
        if entry_resolved == ref_resolved or os.path.samefile(entry_resolved, ref_resolved):
            return entry
    return None


def _record_file_match_finding(
    findings: list[Finding],
    *,
    subject: str,
    role: str,
    ref_path: str,
    match: ArtifactAuditEntry,
) -> None:
    if match.status == STATUS_PASS:
        findings.append(
            Finding(
                code="SOURCE_ARTIFACT_ACCOUNTED",
                category="passed",
                subject=subject,
                message=(
                    f"Source artifact '{role}' ('{ref_path}') is covered by verified "
                    f"manifest artifact '{match.path}'."
                ),
            )
        )
    elif match.status == STATUS_FAIL:
        findings.append(
            Finding(
                code="SOURCE_ARTIFACT_INTEGRITY_FAILED",
                category="failed",
                subject=subject,
                message=(
                    f"Source artifact '{role}' ('{ref_path}') maps to manifest artifact "
                    f"'{match.path}', which failed integrity verification."
                ),
            )
        )
    else:
        findings.append(
            Finding(
                code="SOURCE_ARTIFACT_NOT_VERIFIED",
                category="missing",
                subject=subject,
                message=(
                    f"Source artifact '{role}' ('{ref_path}') maps to manifest artifact "
                    f"'{match.path}', which is missing or not verified on disk."
                ),
            )
        )


def _audit_referenced_sources(
    data: NormalizedEvidenceInput,
    entries: list[ArtifactAuditEntry],
    findings: list[Finding],
    *,
    base_dir: Path | None,
    source_path: str | None,
    require_complete_directory_coverage: bool = True,
) -> None:
    """Cross-check every source file or directory referenced by every benchmark against the manifest.

    Runs even when the manifest is non-empty, so valid verified artifacts can never hide a
    referenced source file or incomplete directory.
    """
    manifest = list(entries)
    report_dir: Path | None = None
    if source_path:
        candidate_report = Path(source_path)
        if candidate_report.is_file():
            report_dir = candidate_report.resolve().parent

    for bench in data.benchmarks:
        refs, problems = _collect_source_references(bench)
        findings.extend(problems)
        for role, ref_path in refs:
            if _is_directory_reference(
                ref_path,
                role=role,
                base_dir=base_dir,
                report_dir=report_dir,
            ):
                _audit_directory_reference(
                    bench.name,
                    role,
                    ref_path,
                    manifest=manifest,
                    entries=entries,
                    findings=findings,
                    base_dir=base_dir,
                    require_complete_directory_coverage=require_complete_directory_coverage,
                )
                continue

            subject = f"{bench.name}.{role}"
            if is_ephemeral_path(ref_path):
                local_match = None
                if base_dir is not None and _is_absolute_ref(ref_path):
                    local_match = _manifest_match(
                        ref_path,
                        manifest=manifest,
                        base_dir=base_dir,
                        report_dir=report_dir,
                    )
                if local_match is not None:
                    _record_file_match_finding(
                        findings,
                        subject=subject,
                        role=role,
                        ref_path=ref_path,
                        match=local_match,
                    )
                    continue
                entries.append(
                    ArtifactAuditEntry(
                        benchmark=bench.name,
                        role=role,
                        path=ref_path,
                        status=STATUS_MISSING,
                        message="Referenced source points to an ephemeral CI/temp path; persisted artifacts cannot substitute for it.",
                    )
                )
                findings.append(
                    Finding(
                        code="EPHEMERAL_SOURCE_ARTIFACT",
                        category="missing",
                        subject=subject,
                        message=(
                            f"Source artifact '{role}' points to unavailable ephemeral path "
                            f"'{ref_path}'; other verified artifacts do not cover it."
                        ),
                    )
                )
                continue

            if not _is_absolute_ref(ref_path) and _normalize_rel_path(ref_path) is None:
                entries.append(
                    ArtifactAuditEntry(
                        benchmark=bench.name,
                        role=role,
                        path=ref_path,
                        status=STATUS_FAIL,
                        message="Referenced source path is unsafe (path traversal) and was rejected.",
                    )
                )
                findings.append(
                    Finding(
                        code="UNSAFE_SOURCE_ARTIFACT_PATH",
                        category="failed",
                        subject=subject,
                        message=f"Rejected unsafe source artifact reference '{role}' ('{ref_path}').",
                    )
                )
                continue

            match = _manifest_match(
                ref_path,
                manifest=manifest,
                base_dir=base_dir,
                report_dir=report_dir,
            )
            if match is None:
                entries.append(
                    ArtifactAuditEntry(
                        benchmark=bench.name,
                        role=role,
                        path=ref_path,
                        status=STATUS_MISSING,
                        message="Referenced source file is not accounted for by any artifact manifest entry.",
                    )
                )
                findings.append(
                    Finding(
                        code="UNACCOUNTED_SOURCE_ARTIFACT",
                        category="missing",
                        subject=subject,
                        message=(
                            f"Source artifact '{role}' ('{ref_path}') referenced by benchmark "
                            f"'{bench.name}' is not covered by any artifact manifest entry with a "
                            "verified SHA-256 hash."
                        ),
                    )
                )
                continue

            _record_file_match_finding(
                findings,
                subject=subject,
                role=role,
                ref_path=ref_path,
                match=match,
            )
