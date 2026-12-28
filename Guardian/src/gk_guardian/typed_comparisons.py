"""Shared verification of typed CSV and JSON engineering comparisons."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import math
from typing import Any

from .acceptance import AcceptanceCriterion, finite_number, resolve_units, select_tolerance
from .comparison_policy import DIRECT_ERROR, EQUALITY, LOWER_BOUND, MARGIN, MODES, UPPER_BOUND, is_typed
from .models import Finding, MetricVerification, NormalizedBenchmark
from .numeric_precision import (
    CONSISTENCY_RELATIVE, decimal_text, errors_disagree, exact_decimal, exact_pair,
    format_pair,
)
from .units import canonical_unit, is_offset_temperature

REPORT_FIELDS = (
    "upper_bound",
    "lower_bound",
    "allowable",
    "safety_factor",
    "margin_of_safety",
    "error",
    "bound_units",
)
MAPPING_FIELDS = ("comparison_modes",) + REPORT_FIELDS

_ALLOWED_REPORT_FIELDS = {
    EQUALITY: frozenset({"error"}),
    UPPER_BOUND: frozenset({"upper_bound", "bound_units"}),
    LOWER_BOUND: frozenset({"lower_bound", "bound_units"}),
    MARGIN: frozenset({"allowable", "safety_factor", "margin_of_safety", "bound_units"}),
    DIRECT_ERROR: frozenset({"error"}),
}


def mapping(benchmark: NormalizedBenchmark, name: str) -> Mapping[str, Any]:
    value = benchmark.raw.get(name)
    return value if isinstance(value, Mapping) else {}


def submitted(benchmark: NormalizedBenchmark, name: str, key: str) -> tuple[bool, Any]:
    values = mapping(benchmark, name)
    return key in values, values.get(key)


def declared_mode(benchmark: NormalizedBenchmark, key: str) -> tuple[bool, Any]:
    return submitted(benchmark, "comparison_modes", key)


def typed_keys(benchmark: NormalizedBenchmark, criteria: Mapping[str, AcceptanceCriterion]) -> set[str]:
    present = (
        set(benchmark.measured)
        | set(benchmark.analytical)
        | set(benchmark.relative_error)
        | set(benchmark.tolerance)
        | extra_keys(benchmark)
    )
    # Absent metrics are reported by the policy coverage checks.
    keys = {key for key, criterion in criteria.items() if is_typed(criterion) and key in present}
    for key, mode in mapping(benchmark, "comparison_modes").items():
        if mode != EQUALITY or key not in criteria:
            if mode != EQUALITY:
                keys.add(key)
    return keys


def extra_keys(benchmark: NormalizedBenchmark) -> set[str]:
    keys: set[str] = set()
    for name in MAPPING_FIELDS:
        keys.update(mapping(benchmark, name))
    return keys


def structure_findings(benchmark: NormalizedBenchmark) -> list[Finding]:
    out: list[Finding] = []
    for name in MAPPING_FIELDS:
        if name in benchmark.raw and not isinstance(benchmark.raw[name], Mapping):
            out.append(Finding(
                code="INVALID_COMPARISON_DATA",
                category="failed",
                subject=benchmark.name,
                message=f"Field '{benchmark.name}.{name}' must be an object mapping metric names to values.",
            ))
    if "comparison_modes" in benchmark.details:
        out.append(Finding(
            code="INVALID_COMPARISON_DATA",
            category="failed",
            subject=benchmark.name,
            message="Declare 'comparison_modes' on the benchmark, not inside 'details'.",
        ))
    return out


@dataclass
class _Check:
    benchmark: NormalizedBenchmark
    key: str
    mode: str
    criterion: AcceptanceCriterion | None
    findings: list[Finding] = field(default_factory=list)
    unit: str | None = None
    unit_source: str = "missing"
    measured: float | None = None
    tolerance: float | None = None
    reported_error: float | None = None
    recomputed_error: float | None = None
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def subject(self) -> str:
        return f"{self.benchmark.name}.{self.key}"

    def add(self, code: str, category: str, message: str, **details: Any) -> None:
        self.findings.append(Finding(
            code=code, category=category, subject=self.subject, message=message, details=details,
        ))

    def number(
        self,
        values: Mapping[str, Any],
        name: str,
        *,
        required: bool = False,
        nonnegative: bool = False,
        positive: bool = False,
    ) -> float | None:
        if self.key not in values:
            if required:
                self.add(
                    f"MISSING_{name.upper()}_VALUE", "missing",
                    f"Metric '{self.key}' is missing from '{name}'.",
                )
            return None
        raw = values[self.key]
        valid = finite_number(raw)
        if valid and positive:
            valid = float(raw) > 0.0
        elif valid and nonnegative:
            valid = float(raw) >= 0.0
        if not valid:
            requirement = "a finite number"
            if positive:
                requirement = "a finite positive number"
            elif nonnegative:
                requirement = "a finite non-negative number"
            self.add(
                f"CORRUPTED_{name.upper()}_VALUE", "failed",
                f"Field '{name}' for '{self.key}' must be {requirement}, got {raw!r}.",
            )
            return None
        return float(raw)

    def result(self, success: str | None) -> tuple[MetricVerification, list[Finding]]:
        passed = not any(f.category in ("failed", "missing") for f in self.findings)
        if passed and success:
            self.add("METRIC_VERIFIED", "passed", success)
        metric = MetricVerification(
            benchmark=self.benchmark.name,
            metric=self.key,
            measured=self.measured,
            analytical=None,
            reported_relative_error=self.reported_error,
            recomputed_relative_error=self.recomputed_error,
            tolerance=self.tolerance,
            unit=self.unit,
            unit_source=self.unit_source,
            passed=passed,
            issues=[f.message for f in self.findings if f.category in ("failed", "missing")],
            acceptance_source="auditor" if self.criterion is not None else "exporter",
            comparison_mode=self.mode,
            comparison=self.details,
        )
        return metric, self.findings


def mode_findings(
    benchmark: NormalizedBenchmark,
    key: str,
    criterion: AcceptanceCriterion | None,
) -> list[Finding]:
    """Reject invalid or conflicting mode declarations and fields from another mode."""
    out: list[Finding] = []
    subject = f"{benchmark.name}.{key}"
    present, declared = declared_mode(benchmark, key)
    mode = criterion.comparison_mode if criterion is not None else EQUALITY
    if present:
        if not isinstance(declared, str) or declared not in MODES:
            out.append(Finding(
                code="INVALID_COMPARISON_MODE", category="failed", subject=subject,
                message=(
                    f"Metric '{key}' declares invalid comparison mode {declared!r}; expected one of "
                    + ", ".join(MODES) + "."
                ),
            ))
        elif criterion is not None and declared != criterion.comparison_mode:
            out.append(Finding(
                code="COMPARISON_MODE_MISMATCH", category="failed", subject=subject,
                message=(
                    f"Metric '{key}' declares comparison mode '{declared}', but the auditor policy "
                    f"requires '{criterion.comparison_mode}'. The auditor's criterion remains authoritative."
                ),
            ))
        elif criterion is None:
            mode = declared
    allowed = _ALLOWED_REPORT_FIELDS.get(mode, frozenset())
    for name in REPORT_FIELDS:
        if key in mapping(benchmark, name) and name not in allowed:
            out.append(Finding(
                code="INCOMPATIBLE_COMPARISON_DATA", category="failed", subject=subject,
                message=f"Field '{name}' for metric '{key}' is not applicable to comparison mode '{mode}'.",
            ))
    return out


def _prepare(check: _Check) -> None:
    b, key = check.benchmark, check.key
    check.findings.extend(mode_findings(b, key, check.criterion))
    check.unit, check.unit_source, unit_findings = resolve_units(b, key, criterion=check.criterion)
    check.findings.extend(unit_findings)
    has_unit, bound_unit = submitted(b, "bound_units", key)
    if has_unit:
        expected = check.criterion.expected_unit if check.criterion is not None else check.unit
        if canonical_unit(bound_unit) is None or canonical_unit(bound_unit) != canonical_unit(expected):
            check.add(
                "UNIT_CONFLICT", "failed",
                f"Bound or allowable unit for '{key}' is {bound_unit!r}, which does not match {expected!r}.",
            )
    if check.criterion is None:
        check.add(
            "MISSING_COMPARISON_CRITERIA", "missing",
            f"Metric '{key}' uses comparison mode '{check.mode}' and requires an independent "
            "auditor-controlled acceptance criterion. Submitted limits are not authoritative.",
        )


def _reject_reference_fields(check: _Check, names: tuple[str, ...]) -> None:
    for name in names:
        values = getattr(check.benchmark, name)
        if check.key in values:
            check.add(
                "INCOMPATIBLE_COMPARISON_DATA", "failed",
                f"Field '{name}' for metric '{check.key}' is not applicable to comparison mode '{check.mode}'.",
            )


def _submitted_limit(
    check: _Check,
    name: str,
    auditor: float,
    *,
    weaker_if_greater: bool,
    positive: bool = False,
) -> None:
    values = mapping(check.benchmark, name)
    value = check.number(values, name, positive=positive)
    if value is None:
        return
    left_value: Any = value
    right_value: Any = auditor
    if name in (UPPER_BOUND, LOWER_BOUND):
        try:
            left_value = exact_decimal(values[check.key])
            right_value = exact_decimal(auditor)
        except (ValueError, OverflowError):
            check.add(
                "INVALID_COMPARISON_DATA", "failed",
                f"Field '{name}' for '{check.key}' cannot be compared as a bounded decimal.",
            )
            return
    weaker = left_value > right_value if weaker_if_greater else left_value < right_value
    if weaker:
        left, right = (
            exact_pair(values[check.key], auditor)
            if name in (UPPER_BOUND, LOWER_BOUND)
            else format_pair(value, auditor)
        )
        check.add(
            "CONTRADICTORY_COMPARISON_CRITERION", "failed",
            f"Submitted '{name}' for '{check.key}' ({left}) is less strict than the auditor's "
            f"value ({right}). The auditor's criterion remains authoritative.",
        )


def _bound(check: _Check) -> str | None:
    b, key, c = check.benchmark, check.key, check.criterion
    _reject_reference_fields(check, ("analytical", "relative_error", "tolerance"))
    check.measured = check.number(b.measured, "measured", required=True)
    if c is None:
        return None
    upper = check.mode == UPPER_BOUND
    name = UPPER_BOUND if upper else LOWER_BOUND
    limit = c.upper_bound if upper else c.lower_bound
    if limit is None or not finite_number(limit):
        check.add("ACCEPTANCE_POLICY_INVALID", "failed", f"Auditor criterion for '{key}' has no valid {name}.")
        return None
    _submitted_limit(check, name, limit, weaker_if_greater=upper)
    check.details = {name: float(limit)}
    if check.measured is None:
        return None
    raw_measured = b.measured[key]
    try:
        measured_exact = exact_decimal(raw_measured)
        limit_exact = exact_decimal(limit)
        left, right = exact_pair(raw_measured, limit)
    except (ValueError, OverflowError) as exc:
        check.add(
            "INVALID_COMPARISON_DATA", "failed",
            f"Metric '{key}' cannot be compared as a bounded decimal: {exc}.",
        )
        return None
    ok = measured_exact <= limit_exact if upper else measured_exact >= limit_exact
    if (
        measured_exact != limit_exact
        and check.measured == float(limit)
    ):
        check.details["exact_measured"] = decimal_text(raw_measured)
        check.details[f"exact_{name}"] = decimal_text(limit)
    relation = "<=" if upper else ">="
    if not ok:
        violation = ">" if upper else "<"
        code = "UPPER_BOUND_EXCEEDED" if upper else "LOWER_BOUND_VIOLATED"
        check.add(
            code, "failed",
            f"Metric '{key}' failed {name} check: measured {left} {check.unit} {violation} "
            f"auditor {name} {right} {check.unit}.",
            measured=check.measured, **{name: float(limit)},
        )
        return None
    return (
        f"Independently verified '{key}' [{check.unit}]: measured={left} {relation} "
        f"auditor {name} {right}."
    )


def compute_margin(allowable: float, applied: float, safety_factor: float) -> float | None:
    """Compute allowable / (applied * safety_factor) - 1 without unnecessary overflow."""
    try:
        ratio = allowable / applied
        margin = ratio / safety_factor - 1.0
    except (OverflowError, ZeroDivisionError):
        return None
    if not math.isfinite(margin):
        return None
    if ratio == 0.0:
        return None
    return margin


def _margin_inputs(check: _Check) -> tuple[float, float, float] | None:
    c = check.criterion
    if c is None:
        return None
    allowable, factor, minimum = c.allowable, c.safety_factor, c.min_margin_of_safety
    if (
        not finite_number(allowable) or allowable <= 0.0
        or not finite_number(factor) or factor < 1.0
        or not finite_number(minimum)
    ):
        check.add(
            "ACCEPTANCE_POLICY_INVALID", "failed",
            f"Auditor margin-of-safety criterion for '{check.key}' is invalid.",
        )
        return None
    return float(allowable), float(factor), float(minimum)


def margins_disagree(reported: float, computed: float, minimum: float) -> bool:
    if reported == computed:
        return False
    allowed = CONSISTENCY_RELATIVE * max(abs(reported), abs(computed))
    if abs(reported - computed) > allowed:
        return True
    return (reported >= minimum) != (computed >= minimum)


def _margin(check: _Check) -> str | None:
    b, key = check.benchmark, check.key
    _reject_reference_fields(check, ("analytical", "relative_error", "tolerance"))
    check.measured = check.number(b.measured, "measured", required=True, positive=True)
    reported = check.number(mapping(b, "margin_of_safety"), "margin_of_safety")
    inputs = _margin_inputs(check)
    if inputs is None:
        return None
    allowable, factor, minimum = inputs
    _submitted_limit(check, "allowable", allowable, weaker_if_greater=True, positive=True)
    _submitted_limit(check, "safety_factor", factor, weaker_if_greater=False, positive=True)
    submitted_factor = mapping(b, "safety_factor").get(key)
    if finite_number(submitted_factor) and float(submitted_factor) < 1.0:
        check.add(
            "CORRUPTED_SAFETY_FACTOR_VALUE", "failed",
            f"Safety factor for '{key}' must be greater than or equal to 1, got {submitted_factor!r}.",
        )
    if is_offset_temperature(check.unit):
        check.add(
            "INVALID_COMPARISON_DATA", "failed",
            f"Margin of safety for '{key}' cannot use an offset temperature scale.",
        )
        return None
    check.details = {
        "allowable": allowable,
        "safety_factor": factor,
        "min_margin_of_safety": minimum,
        "margin_of_safety": None,
        "reported_margin_of_safety": reported,
    }
    if check.measured is None:
        return None
    margin = compute_margin(allowable, check.measured, factor)
    if margin is None:
        check.add(
            "INVALID_MARGIN_OF_SAFETY", "failed",
            f"Margin of safety for '{key}' could not be computed as a finite number.",
        )
        return None
    check.details["margin_of_safety"] = margin
    if reported is not None and margins_disagree(reported, margin, minimum):
        left, right = format_pair(reported, margin)
        check.add(
            "REPORTED_MARGIN_MISMATCH", "failed",
            f"Reported margin_of_safety ({left}) for '{key}' contradicts independently "
            f"computed margin ({right}).",
            reported=reported, recomputed=margin,
        )
    left, right = format_pair(margin, minimum)
    if margin < minimum:
        check.add(
            "MARGIN_OF_SAFETY_INSUFFICIENT", "failed",
            f"Metric '{key}' failed margin-of-safety check: computed margin {left} < "
            f"auditor minimum {right}.",
            margin_of_safety=margin, min_margin_of_safety=minimum,
        )
        return None
    return (
        f"Independently verified '{key}' [{check.unit}]: margin of safety={left} >= "
        f"auditor minimum {right}."
    )


def _direct_values(check: _Check) -> list[tuple[str, float]]:
    b, key = check.benchmark, check.key
    errors = mapping(b, "error")
    values: list[tuple[str, float]] = []
    if key not in errors and key not in b.measured:
        check.add(
            "MISSING_ERROR_VALUE", "missing",
            f"Direct error metric '{key}' is missing from 'error' and 'measured'.",
        )
    for name, container in (("error", errors), ("measured", b.measured)):
        value = check.number(container, name, nonnegative=True)
        if value is not None:
            values.append((name, value))
    reported = check.number(b.relative_error, "relative_error", nonnegative=True)
    check.reported_error = reported
    if reported is not None:
        values.append(("relative_error", reported))
    return values


def _direct(check: _Check) -> str | None:
    b, key, c = check.benchmark, check.key, check.criterion
    _reject_reference_fields(check, ("analytical",))
    if canonical_unit(check.unit) != "dimensionless":
        if not any(f.code in ("MISSING_UNIT", "INVALID_UNIT", "UNIT_CONFLICT") for f in check.findings):
            check.add(
                "UNIT_CONFLICT", "failed",
                f"Direct error metric '{key}' must use 'dimensionless' and express the error as a fraction.",
            )
    values = _direct_values(check)
    limit: float | None = None
    if c is not None:
        limit = c.max_error
        if limit is None or not finite_number(limit) or limit < 0.0:
            check.add(
                "ACCEPTANCE_POLICY_INVALID", "failed",
                f"Auditor criterion for '{key}' has no valid direct error limit.",
            )
            return None
        # Reuse tolerance validation with the direct limit expressed as a relative fraction.
        proxy = AcceptanceCriterion(
            benchmark=c.benchmark, metric=c.metric, expected_unit=c.expected_unit,
            max_relative_error=limit,
        )
        _, tolerance_findings = select_tolerance(b, key, proxy)
    else:
        limit, tolerance_findings = select_tolerance(b, key, None)
    check.findings.extend(tolerance_findings)
    check.tolerance = limit
    if not values:
        return None
    primary = values[0][1]
    check.measured = primary
    check.recomputed_error = primary
    check.details = {"error": primary, "max_error": limit}
    for name, value in values[1:]:
        if errors_disagree(value, primary, tolerance=limit):
            left, right = format_pair(value, primary)
            check.add(
                "REPORTED_ERROR_MISMATCH", "failed",
                f"Field '{name}' ({left}) for direct error metric '{key}' contradicts "
                f"'{values[0][0]}' ({right}).",
                reported=value, recomputed=primary,
            )
    if limit is None:
        return None
    exceeded = False
    for name, value in values:
        if value > limit:
            exceeded = True
            left, right = format_pair(value, limit, percent=True)
            check.add(
                "TOLERANCE_EXCEEDED", "failed",
                f"Metric '{key}' failed tolerance check: {name} {left} > tolerance {right}.",
                error=value, tolerance=limit,
            )
    if exceeded:
        return None
    left, right = format_pair(primary, limit, percent=True)
    return (
        f"Independently verified direct error metric '{key}' [dimensionless]: "
        f"error={left} <= tolerance {right}."
    )


def verify_typed(
    benchmark: NormalizedBenchmark,
    key: str,
    criterion: AcceptanceCriterion | None,
) -> tuple[MetricVerification, list[Finding]]:
    if criterion is not None:
        mode = criterion.comparison_mode
    else:
        _, declared = declared_mode(benchmark, key)
        mode = declared if isinstance(declared, str) and declared in MODES else "invalid"
    check = _Check(benchmark=benchmark, key=key, mode=mode, criterion=criterion)
    _prepare(check)
    if mode in (UPPER_BOUND, LOWER_BOUND):
        success = _bound(check)
    elif mode == MARGIN:
        success = _margin(check)
    elif mode == DIRECT_ERROR:
        success = _direct(check)
    else:
        check.measured = check.number(benchmark.measured, "measured", required=True)
        success = None
    return check.result(success)


def _absolute_error_findings(
    benchmark: NormalizedBenchmark,
    key: str,
    criterion: AcceptanceCriterion | None,
) -> list[Finding]:
    """Cross-check an optional absolute error recorded for an equality comparison."""
    errors = mapping(benchmark, "error")
    if key not in errors:
        return []
    check = _Check(benchmark=benchmark, key=key, mode=EQUALITY, criterion=criterion)
    reported = check.number(errors, "error", nonnegative=True)
    measured, analytical = benchmark.measured.get(key), benchmark.analytical.get(key)
    if reported is None or not finite_number(measured) or not finite_number(analytical):
        return check.findings
    actual = abs(float(measured) - float(analytical))
    if not math.isfinite(actual) or absolute_errors_disagree(reported, actual, float(measured), float(analytical)):
        left, right = format_pair(reported, actual) if math.isfinite(actual) else (str(reported), "non-finite")
        check.add(
            "REPORTED_ERROR_MISMATCH", "failed",
            f"Reported absolute error ({left}) for '{key}' contradicts independently "
            f"computed absolute error ({right}).",
        )
    return check.findings


def absolute_errors_disagree(reported: float, actual: float, measured: float, analytical: float) -> bool:
    if reported == actual:
        return False
    if actual == 0.0:
        return True
    allowed = max(
        CONSISTENCY_RELATIVE * max(abs(reported), abs(actual)),
        math.ulp(measured) + math.ulp(analytical),
    )
    return abs(reported - actual) > allowed


def legacy_direct_pairs(
    pairs: dict[str, str],
    benchmark: NormalizedBenchmark,
    criteria: Mapping[str, AcceptanceCriterion],
) -> dict[str, str]:
    """Keep legacy direct-error pairs unless an explicit typed comparison owns either key."""
    typed = typed_keys(benchmark, criteria)
    out: dict[str, str] = {}
    for stem, error_key in pairs.items():
        criterion = criteria.get(stem)
        _, declared = declared_mode(benchmark, stem)
        legacy_direct = (
            criterion is not None
            and criterion.comparison_mode == DIRECT_ERROR
            and declared in (None, DIRECT_ERROR)
            and stem not in mapping(benchmark, "error")
        )
        if legacy_direct and error_key not in typed:
            out[stem] = error_key
        elif stem not in typed and error_key not in typed:
            out[stem] = error_key
    return out


def legacy_criterion(criterion: AcceptanceCriterion | None) -> AcceptanceCriterion | None:
    """Translate an explicit direct-error criterion for the legacy JSON representation."""
    if criterion is not None and criterion.comparison_mode == DIRECT_ERROR:
        return AcceptanceCriterion(
            benchmark=criterion.benchmark,
            metric=criterion.metric,
            expected_unit=criterion.expected_unit,
            max_relative_error=criterion.max_error,
        )
    return criterion


def dispatch_typed(
    benchmark: NormalizedBenchmark,
    criteria: Mapping[str, AcceptanceCriterion],
    legacy_consumed: set[str],
    findings: list[Finding],
    metrics: list[MetricVerification],
) -> tuple[set[str], bool]:
    """Verify typed metrics and return the keys consumed by this dispatcher."""
    structural = structure_findings(benchmark)
    findings.extend(structural)
    ok = not structural
    typed = typed_keys(benchmark, criteria) - legacy_consumed
    for key in sorted(typed):
        metric, found = verify_typed(benchmark, key, criteria.get(key))
        metrics.append(metric)
        findings.extend(found)
        if not metric.passed:
            # Missing auditor criteria alone leave the overall result incomplete.
            hard = [
                f for f in found
                if f.category == "failed"
                or (f.category == "missing" and f.code != "MISSING_COMPARISON_CRITERIA")
            ]
            if hard:
                ok = False

    # Legacy direct-error metrics retain their original verification path.
    for stem in sorted(legacy_consumed):
        criterion = criteria.get(stem)
        if stem in mapping(benchmark, "comparison_modes") or any(
            stem in mapping(benchmark, name) for name in REPORT_FIELDS
        ):
            extra = mode_findings(benchmark, stem, criterion)
            if stem in mapping(benchmark, "error"):
                extra.append(Finding(
                    code="INCOMPATIBLE_COMPARISON_DATA", category="failed",
                    subject=f"{benchmark.name}.{stem}",
                    message=f"Legacy direct error metric '{stem}' cannot also declare 'error'.",
                ))
            findings.extend(extra)
            if extra:
                ok = False
                _fail_metric(metrics, stem, extra)
    return typed, ok


def _fail_metric(metrics: list[MetricVerification], key: str, extra: list[Finding]) -> None:
    from dataclasses import replace

    for index, metric in enumerate(metrics):
        if metric.metric == key:
            metrics[index] = replace(
                metric, passed=False,
                issues=[*metric.issues, *(f.message for f in extra)],
            )


def equality_extra_findings(
    benchmark: NormalizedBenchmark,
    key: str,
    criterion: AcceptanceCriterion | None,
) -> list[Finding]:
    if not any(key in mapping(benchmark, name) for name in MAPPING_FIELDS):
        return []
    return mode_findings(benchmark, key, criterion) + _absolute_error_findings(
        benchmark, key, criterion
    )
