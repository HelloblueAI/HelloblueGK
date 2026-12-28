"""Auditor-controlled acceptance criteria and policy identity for GK Guardian."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any

from .models import Finding, NormalizedBenchmark
from .numeric_precision import ExactFloat, decimal_text, exact_decimal, exact_pair, format_pair
from .units import (
    canonical_unit,
    infer_unit_from_key,
    is_offset_temperature,
    suffix_problem,
    units_equivalent,
)

# Exporter-supplied relative tolerances are fractions and must be below 100%.
EXPORTER_RELATIVE_TOLERANCE_CEILING = 1.0
UNVERSIONED_POLICY = "unversioned"

_CRITERION_FIELDS = frozenset(
    {"max_relative_error", "max_absolute_error", "expected_unit", "allow_sign_flip", "comparison_mode"}
)
_SEPARATE_UNIT_FIELDS = (
    "measured_units",
    "analytical_units",
    "reference_units",
    "measured_unit",
    "analytical_unit",
    "reference_unit",
)
_REPORT_CRITERIA_FIELDS = (
    "acceptance_criteria",
    "max_relative_error",
    "max_absolute_error",
    "absolute_tolerance",
    "tolerance_pct",
    "min_margin_of_safety",
    "max_error",
)


@dataclass(frozen=True)
class AcceptanceCriterion:
    """Auditor-defined limits and unit for one benchmark metric."""

    benchmark: str
    metric: str
    expected_unit: str
    max_relative_error: float | None = None
    max_absolute_error: float | None = None
    allow_sign_flip: bool = False
    comparison_mode: str = "equality"
    upper_bound: float | None = None
    lower_bound: float | None = None
    allowable: float | None = None
    safety_factor: float | None = None
    min_margin_of_safety: float | None = None
    max_error: float | None = None


def finite_number(value: Any) -> bool:
    """Return True for finite real numbers, excluding booleans."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def canonical_policy_sha256(data: Any) -> str:
    """Hash canonical UTF-8 JSON; raise ValueError or TypeError if not serializable."""
    if isinstance(data, Mapping):
        data = _plain(data)
    text = json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        if any(not isinstance(k, str) for k in value):
            raise TypeError("Policy JSON object keys must be strings.")
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _valid_name(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def _parse_limit(
    raw: Mapping[str, Any],
    key: str,
    label: str,
    errors: list[str],
) -> float | None:
    if key not in raw:
        return None
    value = raw[key]
    if not finite_number(value) or float(value) < 0.0:
        errors.append(
            f"Policy field '{label}.{key}' must be a finite non-negative number, got {value!r}."
        )
        return None
    return float(value)


def _parse_criterion(
    benchmark: str,
    metric: str,
    raw: Any,
    errors: list[str],
) -> AcceptanceCriterion | None:
    label = f"acceptance_criteria.{benchmark}.{metric}"
    if not isinstance(raw, Mapping) or not raw:
        errors.append(f"Policy field '{label}' must be a non-empty object.")
        return None
    if "comparison_mode" in raw and raw["comparison_mode"] != "equality":
        from .comparison_policy import parse_typed_criterion

        return parse_typed_criterion(benchmark, metric, raw, errors)
    before = len(errors)
    unknown = sorted(str(k) for k in raw if k not in _CRITERION_FIELDS)
    if unknown:
        errors.append(
            f"Policy field '{label}' contains unsupported field(s): {', '.join(unknown)}."
        )
    relative = _parse_limit(raw, "max_relative_error", label, errors)
    absolute = _parse_limit(raw, "max_absolute_error", label, errors)
    if "max_relative_error" not in raw and "max_absolute_error" not in raw:
        errors.append(
            f"Policy field '{label}' must declare 'max_relative_error' or "
            "'max_absolute_error' (or both)."
        )
    unit = raw.get("expected_unit")
    if canonical_unit(unit) is None:
        errors.append(
            f"Policy field '{label}.expected_unit' must be a registered, "
            f"case-sensitive unit, got {unit!r}."
        )
    else:
        _check_criterion_unit(metric, str(unit), raw, label, errors)
    sign_flip = raw.get("allow_sign_flip", False)
    if not isinstance(sign_flip, bool):
        errors.append(f"Policy field '{label}.allow_sign_flip' must be a boolean.")
    elif sign_flip:
        errors.append(
            f"Policy field '{label}.allow_sign_flip' cannot be true; opposite signs "
            "are accepted only within an auditor-defined 'max_absolute_error'."
        )
    if len(errors) != before:
        return None
    return AcceptanceCriterion(
        benchmark=benchmark,
        metric=metric,
        expected_unit=str(unit),
        max_relative_error=relative,
        max_absolute_error=absolute,
        allow_sign_flip=False,
    )


def _check_criterion_unit(
    metric: str,
    unit: str,
    raw: Mapping[str, Any],
    label: str,
    errors: list[str],
) -> None:
    problem = suffix_problem(metric)
    if problem:
        errors.append(f"Policy field '{label}': {problem}")
    inferred = infer_unit_from_key(metric)
    if inferred is not None and not units_equivalent(unit, inferred):
        errors.append(
            f"Policy field '{label}.expected_unit' ({unit}) contradicts the unit "
            f"implied by the metric name ({inferred})."
        )
    if is_offset_temperature(unit) or is_offset_temperature(inferred):
        if "max_absolute_error" not in raw:
            errors.append(
                f"Policy field '{label}' uses an offset temperature scale and must "
                "declare 'max_absolute_error'."
            )
        if "max_relative_error" in raw:
            errors.append(
                f"Policy field '{label}' uses an offset temperature scale; declare only "
                "'max_absolute_error', because relative temperature error depends on "
                "the scale's offset."
            )


def parse_acceptance_criteria(
    data: Mapping[str, Any],
    required_metrics: tuple[tuple[str, tuple[str, ...]], ...],
    errors: list[str],
) -> tuple[AcceptanceCriterion, ...]:
    """Parse and strictly validate optional auditor acceptance criteria."""
    if "acceptance_criteria" not in data:
        return ()
    raw = data["acceptance_criteria"]
    if not isinstance(raw, Mapping) or not raw:
        errors.append(
            "Policy field 'acceptance_criteria' must be a non-empty mapping from "
            "benchmark names to metric criteria."
        )
        return ()
    out: list[AcceptanceCriterion] = []
    for benchmark, metrics in raw.items():
        if not _valid_name(benchmark):
            errors.append(
                "Policy field 'acceptance_criteria' benchmark names must be non-empty "
                "strings without surrounding whitespace."
            )
            continue
        if not isinstance(metrics, Mapping) or not metrics:
            errors.append(
                f"Policy field 'acceptance_criteria.{benchmark}' must be a non-empty object."
            )
            continue
        for metric, criterion in metrics.items():
            if not _valid_name(metric):
                errors.append(
                    f"Policy field 'acceptance_criteria.{benchmark}' metric names must be "
                    "non-empty strings without surrounding whitespace."
                )
                continue
            parsed = _parse_criterion(benchmark, metric, criterion, errors)
            if parsed is not None:
                out.append(parsed)
    declared = {(c.benchmark, c.metric) for c in out}
    for benchmark, metrics in required_metrics:
        for metric in metrics:
            if (benchmark, metric) not in declared:
                errors.append(
                    f"Policy field 'acceptance_criteria' has no criterion for required "
                    f"metric '{benchmark}.{metric}'."
                )
    return tuple(out)


def matches_benchmark(benchmark: NormalizedBenchmark, name: str) -> bool:
    if benchmark.name == name:
        return True
    raw = benchmark.raw.get("benchmark")
    return isinstance(raw, str) and bool(raw.strip()) and raw.strip() == name


def benchmark_criteria(
    benchmark: NormalizedBenchmark,
    policy: Any,
) -> dict[str, AcceptanceCriterion]:
    """Return criteria applicable to a benchmark, keyed by metric name."""
    if policy is None:
        return {}
    out: dict[str, AcceptanceCriterion] = {}
    for criterion in getattr(policy, "acceptance_criteria", ()):
        if matches_benchmark(benchmark, criterion.benchmark):
            out[criterion.metric] = criterion
    return out


def finding(code: str, category: str, subject: str, message: str) -> Finding:
    return Finding(code=code, category=category, subject=subject, message=message)


def _unit_declarations(
    benchmark: NormalizedBenchmark,
    keys: tuple[str, ...],
) -> list[tuple[str, Any]]:
    declarations: list[tuple[str, Any]] = []
    containers: list[tuple[str, Mapping[str, Any]]] = [("", benchmark.raw)]
    raw_details = benchmark.raw.get("details")
    if isinstance(raw_details, Mapping):
        containers.append(("details.", raw_details))
    for prefix, container in containers:
        for field_name in ("units",) + _SEPARATE_UNIT_FIELDS:
            mapping = container.get(field_name)
            if not isinstance(mapping, Mapping):
                continue
            for key in keys:
                if key in mapping:
                    declarations.append((f"{prefix}{field_name}.{key}", mapping[key]))
    return declarations


def resolve_units(
    benchmark: NormalizedBenchmark,
    key: str,
    *,
    criterion: AcceptanceCriterion | None = None,
    error_key: str | None = None,
) -> tuple[str | None, str, list[Finding]]:
    """Resolve and validate every unit declaration associated with one metric."""
    subject = f"{benchmark.name}.{key}"
    keys = (key,) if error_key is None else (key, error_key)
    declarations = _unit_declarations(benchmark, keys)
    # Include normalized units for callers constructing NormalizedBenchmark directly.
    for k in keys:
        if k in benchmark.units:
            value = benchmark.units[k]
            if not any(v == value and type(v) is type(value) for _, v in declarations):
                declarations.append((f"units.{k}", value))

    findings: list[Finding] = []
    valid: list[tuple[str, str]] = []
    for label, value in declarations:
        if value is None or value == "":
            findings.append(
                finding("MISSING_UNIT", "missing", subject,
                        f"Metric '{key}' has an empty unit declaration in '{label}'.")
            )
        elif canonical_unit(value) is None:
            findings.append(
                finding(
                    "INVALID_UNIT", "failed", subject,
                    f"Metric '{key}' declares unrecognized unit {value!r} in '{label}'. "
                    "Units must be registered, case-sensitive SI or engineering units.",
                )
            )
        else:
            valid.append((label, value))

    inferred, inferred_source = _inferred_unit(key, error_key)
    problem = suffix_problem(key)
    if problem:
        findings.append(finding("UNIT_CONFLICT", "failed", subject, problem))

    reference = valid[0][1] if valid else inferred
    _check_unit_agreement(key, subject, valid, inferred, criterion, error_key, findings)

    if reference is None:
        if not findings:
            findings.append(
                finding(
                    "MISSING_UNIT", "missing", subject,
                    f"Metric '{key}' has no explicit unit metadata and no recognized unit suffix.",
                )
            )
        source = _problem_source(findings)
        return None, source, findings

    if findings:
        display = reference
        distinct = list(dict.fromkeys(v for _, v in valid))
        if any(f.code == "UNIT_CONFLICT" for f in findings):
            parts = list(dict.fromkeys(distinct + ([inferred] if inferred else [])))
            if criterion is not None and criterion.expected_unit not in parts:
                parts.append(criterion.expected_unit)
            display = " vs ".join(parts) if parts else reference
        elif any(f.code == "INVALID_UNIT" for f in findings) and not valid:
            display = str(declarations[0][1])
        return display, _problem_source(findings), findings

    if valid:
        return valid[0][1], "explicit", findings
    return reference, inferred_source, findings


def _inferred_unit(key: str, error_key: str | None) -> tuple[str | None, str]:
    inferred = infer_unit_from_key(key)
    if inferred is not None:
        return inferred, "key_suffix"
    if error_key is not None:
        return "dimensionless", "direct_error_metric"
    return None, "missing"


def _check_unit_agreement(
    key: str,
    subject: str,
    valid: list[tuple[str, str]],
    inferred: str | None,
    criterion: AcceptanceCriterion | None,
    error_key: str | None,
    findings: list[Finding],
) -> None:
    comparisons: list[tuple[str, str]] = list(valid)
    if inferred is not None:
        comparisons.append(("metric name", inferred))
    if criterion is not None:
        comparisons.append(("auditor expected_unit", criterion.expected_unit))
    if not comparisons:
        return
    first = comparisons[0][1]
    if any(not units_equivalent(first, value) for _, value in comparisons[1:]):
        described = ", ".join(f"{label}={value!r}" for label, value in comparisons)
        findings.append(
            finding("UNIT_CONFLICT", "failed", subject,
                    f"Metric '{key}' has conflicting unit declarations: {described}.")
        )


def _problem_source(findings: list[Finding]) -> str:
    codes = {f.code for f in findings}
    if "UNIT_CONFLICT" in codes:
        return "conflict"
    if "INVALID_UNIT" in codes:
        return "invalid"
    return "missing"


def select_tolerance(
    benchmark: NormalizedBenchmark,
    key: str,
    criterion: AcceptanceCriterion | None,
) -> tuple[float | None, list[Finding]]:
    """Select the effective relative tolerance and report contradictory declarations."""
    subject = f"{benchmark.name}.{key}"
    findings: list[Finding] = []
    declared: float | None = None
    if key not in benchmark.tolerance:
        if criterion is None:
            findings.append(
                finding("MISSING_TOLERANCE", "missing", subject,
                        f"Metric '{key}' is missing from 'tolerance'.")
            )
    else:
        raw = benchmark.tolerance.get(key)
        if not finite_number(raw) or float(raw) < 0.0:
            findings.append(
                finding(
                    "CORRUPTED_TOLERANCE", "failed", subject,
                    f"Tolerance for '{key}' must be a finite non-negative number, got {raw!r}.",
                )
            )
        else:
            declared = float(raw)

    if criterion is None:
        if declared is not None and declared >= EXPORTER_RELATIVE_TOLERANCE_CEILING:
            findings.append(
                finding(
                    "TOLERANCE_CEILING_EXCEEDED", "failed", subject,
                    f"Exporter tolerance for '{key}' is {declared:g} "
                    f"({declared * 100.0:g}%). Relative tolerances are fractions "
                    "(0.05 = 5%); exporter tolerances must be below 1.0 (100%) "
                    "unless an auditor policy explicitly allows a larger value.",
                )
            )
        return declared, findings

    auditor = criterion.max_relative_error
    if declared is not None:
        if auditor is not None and declared > auditor:
            findings.append(
                finding(
                    "CONTRADICTORY_TOLERANCE", "failed", subject,
                    f"Exporter tolerance for '{key}' ({declared:g}) is looser than the "
                    f"auditor's maximum relative error ({auditor:g}). The metric was "
                    "evaluated against the auditor's criteria.",
                )
            )
        elif auditor is None and declared >= EXPORTER_RELATIVE_TOLERANCE_CEILING:
            findings.append(
                finding(
                    "TOLERANCE_CEILING_EXCEEDED", "failed", subject,
                    f"Exporter tolerance for '{key}' is {declared:g}, at or above "
                    "1.0 (100%), and the auditor did not allow such a relative tolerance. "
                    "The metric was evaluated against the auditor's criteria.",
                )
            )
    return auditor, findings


def _opposite_signs(measured: float, analytical: float) -> bool:
    return (measured < 0.0 < analytical) or (analytical < 0.0 < measured)


def compare_values(
    *,
    subject: str,
    key: str,
    measured: float,
    analytical: float,
    relative_error: float | None,
    tolerance: float | None,
    criterion: AcceptanceCriterion | None,
    unit: str | None,
) -> tuple[bool, list[Finding]]:
    """Compare measured and reference values using absolute and/or relative limits."""
    absolute_limit = criterion.max_absolute_error if criterion is not None else None
    difference = abs(measured - analytical)
    absolute_ok = absolute_limit is not None and difference <= absolute_limit

    exact = exact_match_result(
        subject=subject, key=key, measured=measured, analytical=analytical,
        relative_error=relative_error, tolerance=tolerance, absolute_limit=absolute_limit,
    )
    if exact is not None:
        return exact

    if is_offset_temperature(unit) or is_offset_temperature(infer_unit_from_key(key)):
        if absolute_limit is None:
            return False, [
                finding(
                    "ABSOLUTE_TOLERANCE_REQUIRED", "failed", subject,
                    f"Metric '{key}' uses an offset temperature scale; an auditor policy "
                    "must declare 'max_absolute_error'. Relative error is not used for "
                    "Celsius or Fahrenheit temperatures.",
                )
            ]
        if absolute_ok:
            return True, []
        return False, [_exceeded(subject, key, difference, relative_error, tolerance, absolute_limit)]

    if absolute_ok:
        return True, []

    if _opposite_signs(measured, analytical):
        return False, [
            finding(
                "SIGN_FLIP", "failed", subject,
                f"Metric '{key}' reverses sign: measured={measured:g}, "
                f"analytical={analytical:g}. Opposite signs are accepted only when an "
                "auditor-defined absolute tolerance covers the difference.",
            )
        ]

    if analytical == 0.0 and measured != 0.0:
        if absolute_limit is not None:
            return False, [
                _exceeded(subject, key, difference, relative_error, tolerance, absolute_limit)
            ]
        return False, [
            finding(
                "ZERO_ANALYTICAL_BASELINE", "failed", subject,
                f"Cannot compute relative error for '{key}': analytical value is 0.0 "
                f"while measured is {measured}.",
            )
        ]

    if tolerance is None:
        if absolute_limit is not None:
            return False, [
                _exceeded(subject, key, difference, relative_error, tolerance, absolute_limit)
            ]
        return False, []

    if relative_error is not None and relative_error <= tolerance:
        return True, []
    return False, [
        _exceeded(subject, key, difference, relative_error, tolerance, absolute_limit)
    ]


def exact_match_result(
    *,
    subject: str,
    key: str,
    measured: float,
    analytical: float,
    relative_error: float | None,
    tolerance: float | None,
    absolute_limit: float | None,
) -> tuple[bool, list[Finding]] | None:
    """Enforce exact equality when every applicable tolerance is zero."""
    limits = [value for value in (tolerance, absolute_limit) if value is not None]
    if not limits or any(value != 0.0 for value in limits):
        return None
    try:
        equal = exact_decimal(measured) == exact_decimal(analytical)
        left, right = exact_pair(measured, analytical)
    except (ValueError, OverflowError) as exc:
        return False, [Finding(
            code="CORRUPTED_MEASURED_VALUE",
            category="failed",
            subject=subject,
            message=f"Metric '{key}' cannot be compared exactly: {exc}.",
        )]
    if equal:
        return True, []
    difference = abs(float(measured) - float(analytical))
    return False, [Finding(
        code="TOLERANCE_EXCEEDED",
        category="failed",
        subject=subject,
        message=(
            f"Metric '{key}' failed exact-match check: measured {left} != analytical {right}; "
            "a tolerance of 0 requires exact equality."
        ),
        details={
            "measured": float(measured),
            "analytical": float(analytical),
            **(
                {
                    "exact_measured": decimal_text(measured),
                    "exact_analytical": decimal_text(analytical),
                }
                if isinstance(measured, ExactFloat) or isinstance(analytical, ExactFloat)
                else {}
            ),
            **({"absolute_error": difference} if math.isfinite(difference) else {}),
            **({"tolerance": tolerance} if tolerance is not None else {}),
            **({"max_absolute_error": absolute_limit} if absolute_limit is not None else {}),
        },
    )]


def _exceeded(
    subject: str,
    key: str,
    difference: float,
    relative_error: float | None,
    tolerance: float | None,
    absolute_limit: float | None,
) -> Finding:
    details: dict[str, Any] = {}
    if relative_error is not None:
        details["recomputed_relative_error"] = relative_error
    if tolerance is not None:
        details["tolerance"] = tolerance
    if absolute_limit is None and relative_error is not None and tolerance is not None:
        error_text, tolerance_text = format_pair(relative_error, tolerance, percent=True)
        message = (
            f"Metric '{key}' failed tolerance check: recomputed error "
            f"{error_text} > tolerance {tolerance_text}."
        )
    else:
        limits: list[str] = []
        if tolerance is not None:
            relative_text, tolerance_text = format_pair(relative_error, tolerance, percent=True)
            limits.append(f"relative tolerance {tolerance_text}")
        difference_text = f"{difference:g}"
        if absolute_limit is not None:
            difference_text, absolute_text = format_pair(difference, absolute_limit)
            limits.append(f"absolute tolerance {absolute_text}")
            details["absolute_error"] = difference
            details["max_absolute_error"] = absolute_limit
        message = (
            f"Metric '{key}' failed tolerance check: absolute error {difference_text} "
            f"is outside the auditor's {' and '.join(limits)}."
        )
    return Finding(
        code="TOLERANCE_EXCEEDED",
        category="failed",
        subject=subject,
        message=message,
        details=details,
    )


def benchmark_structure_findings(benchmark: NormalizedBenchmark) -> list[Finding]:
    """Reject malformed unit containers, orphan unit entries, and report-defined criteria."""
    findings: list[Finding] = []
    known = (
        set(benchmark.measured)
        | set(benchmark.analytical)
        | set(benchmark.relative_error)
        | set(benchmark.tolerance)
    )
    direct = benchmark.raw.get("error")
    if isinstance(direct, Mapping):
        known |= set(direct)
    containers: list[tuple[str, Mapping[str, Any]]] = [("", benchmark.raw)]
    if isinstance(benchmark.raw.get("details"), Mapping):
        containers.append(("details.", benchmark.raw["details"]))
    for prefix, container in containers:
        for name in ("units",) + _SEPARATE_UNIT_FIELDS:
            if name not in container:
                continue
            label = f"{benchmark.name}.{prefix}{name}"
            mapping = container[name]
            if not isinstance(mapping, Mapping):
                findings.append(
                    finding(
                        "INVALID_UNIT", "failed", f"{benchmark.name}",
                        f"Unit field '{label}' must be an object mapping metric names to units.",
                    )
                )
                continue
            if name != "units":
                for metric in mapping:
                    if metric not in known:
                        findings.append(
                            finding(
                                "UNIT_CONFLICT", "failed", f"{benchmark.name}.{metric}",
                                f"Unit field '{label}' refers to unknown metric '{metric}'.",
                            )
                        )
        findings.extend(_report_criteria_findings(container, f"{benchmark.name}.{prefix}".rstrip(".")))
    return findings


def _report_criteria_findings(container: Mapping[str, Any], subject: str) -> list[Finding]:
    findings: list[Finding] = []
    for name in _REPORT_CRITERIA_FIELDS:
        if name in container:
            findings.append(
                finding(
                    "UNTRUSTED_ACCEPTANCE_CRITERIA", "failed", subject,
                    f"The submitted report declares '{name}'. Acceptance criteria must be "
                    "supplied through an independently selected auditor policy.",
                )
            )
    return findings


def top_level_criteria_findings(payload: Mapping[str, Any]) -> list[Finding]:
    """Check top-level fields of multi-benchmark reports that are not benchmark fields."""
    if "benchmarks" not in payload:
        return []
    findings = _report_criteria_findings(payload, "input")
    for name in ("units",) + _SEPARATE_UNIT_FIELDS:
        if name in payload:
            findings.append(
                finding(
                    "UNIT_CONFLICT", "failed", "input",
                    f"Top-level unit field '{name}' is ambiguous in a multi-benchmark "
                    "report; declare units within each benchmark.",
                )
            )
    return findings
