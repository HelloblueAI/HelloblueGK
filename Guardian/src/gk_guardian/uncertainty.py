"""Shared validation of measurement uncertainty for JSON and CSV evidence."""

from __future__ import annotations

from collections.abc import Mapping
import math
from typing import Any

from .models import Finding, NormalizedBenchmark, NormalizedEvidenceInput
from .units import canonical_unit, infer_unit_from_key, units_equivalent

UNCERTAINTY_KEYS = ("uncertainty", "measurement_uncertainty")
QUALIFIERS = ("uncertainty_unit", "uncertainty_type", "confidence_level")
UNCERTAINTY_TYPES = ("absolute", "standard", "expanded")
OBJECT_FIELDS = frozenset({"value", "unit", "uncertainty_type", "confidence_level"})


def _finite(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def qualifier_problem(name: str, value: Any) -> str | None:
    if name in ("unit", "uncertainty_unit"):
        if canonical_unit(value) is None:
            return f"'{name}' must be a registered, case-sensitive unit, got {value!r}."
    elif name == "uncertainty_type":
        if not isinstance(value, str) or value not in UNCERTAINTY_TYPES:
            return (
                f"'uncertainty_type' must be one of {', '.join(UNCERTAINTY_TYPES)}, got {value!r}."
            )
    elif name == "confidence_level":
        if not _finite(value) or not 0.0 < float(value) <= 1.0:
            return (
                "'confidence_level' must be a fraction greater than 0 and at most 1 "
                f"(0.95 = 95%), got {value!r}."
            )
    return None


def object_qualifiers_valid(value: Mapping[str, Any]) -> bool:
    return all(
        qualifier_problem(name, value[name]) is None
        for name in ("uncertainty_type", "confidence_level")
        if name in value
    )


def _fail(subject: str, message: str, code: str = "INVALID_MEASUREMENT_UNCERTAINTY") -> Finding:
    return Finding(code=code, category="failed", subject=subject, message=message)


def _metric_unit(bench: NormalizedBenchmark, metric: str) -> Any:
    if metric in bench.units:
        return bench.units[metric]
    return infer_unit_from_key(metric)


def _metrics(bench: NormalizedBenchmark) -> set[str]:
    out = set(bench.measured)
    errors = bench.raw.get("error")
    if isinstance(errors, Mapping):
        out.update(errors)
    return out


def _check_unit(
    bench: NormalizedBenchmark, metric: str, unit: Any, subject: str
) -> list[Finding]:
    expected = _metric_unit(bench, metric)
    if expected is None:
        return []
    if not units_equivalent(unit, expected):
        return [_fail(
            subject,
            f"Uncertainty unit {unit!r} for metric '{metric}' does not match "
            f"the measurement unit {expected!r}.",
            "UNIT_CONFLICT",
        )]
    return []


def _entry_findings(
    bench: NormalizedBenchmark,
    metric: str | None,
    entry: Any,
    subject: str,
) -> list[Finding]:
    if not isinstance(entry, Mapping):
        return []
    out: list[Finding] = []
    for name in ("uncertainty_type", "confidence_level"):
        if name in entry:
            problem = qualifier_problem(name, entry[name])
            if problem:
                out.append(_fail(subject, problem))
    if "unit" in entry:
        metrics = [metric] if metric is not None else sorted(_metrics(bench))
        for name in metrics:
            out.extend(_check_unit(bench, name, entry["unit"], subject))
    return out


def entries(value: Any) -> list[tuple[str | None, Any]]:
    if isinstance(value, Mapping):
        if "value" in value:
            return [(None, value)]
        return [(str(key), item) for key, item in value.items()]
    return [(None, value)]


def _record_findings(
    bench: NormalizedBenchmark, record: Mapping[str, Any], subject: str
) -> list[Finding]:
    out: list[Finding] = []
    for key in UNCERTAINTY_KEYS:
        if key in record:
            for metric, entry in entries(record[key]):
                out.extend(_entry_findings(bench, metric, entry, f"{subject}.{key}"))
    declared = [name for name in QUALIFIERS if name in record]
    if not declared:
        return out
    if not any(key in record for key in UNCERTAINTY_KEYS):
        out.append(_fail(
            f"{subject}.uncertainty",
            "Uncertainty metadata requires 'uncertainty' or 'measurement_uncertainty' "
            "in the same record.",
        ))
    for name in declared:
        problem = qualifier_problem(name, record[name])
        if problem:
            out.append(_fail(f"{subject}.{name}", problem))
    if "uncertainty_unit" in record and qualifier_problem(
        "uncertainty_unit", record["uncertainty_unit"]
    ) is None:
        for metric in sorted(_metrics(bench)):
            out.extend(_check_unit(
                bench, metric, record["uncertainty_unit"], f"{subject}.uncertainty_unit"
            ))
    return out


def _coverage(
    payload: Mapping[str, Any], bench: NormalizedBenchmark, policy: Any, physical: bool
) -> list[Finding]:
    """A per-metric uncertainty mapping must cover every metric when uncertainty is required."""
    if not physical or policy is None or getattr(policy, "require_physical_uncertainty", False) is not True:
        return []
    records = [bench.raw, bench.details, payload]
    mapped: list[Mapping[str, Any]] = []
    for record in records:
        for key in UNCERTAINTY_KEYS:
            if key not in record:
                continue
            value = record[key]
            if isinstance(value, Mapping) and "value" not in value:
                mapped.append(value)
            else:
                return []
    if not mapped:
        return []
    missing = sorted(
        metric for metric in _metrics(bench)
        if not any(metric in value for value in mapped)
    )
    return [
        Finding(
            code="MISSING_PHYSICAL_UNCERTAINTY",
            category="missing",
            subject=f"{bench.name}.{metric}",
            message=f"Physical metric '{metric}' has no measurement uncertainty.",
        )
        for metric in missing
    ]


def check_uncertainty_details(
    payload: Mapping[str, Any], data: NormalizedEvidenceInput, policy: Any
) -> list[Finding]:
    from .evidence_consistency import benchmark_evidence_type, dedupe

    out: list[Finding] = []
    for bench in data.benchmarks:
        records: list[tuple[str, Mapping[str, Any]]] = [
            (bench.name, bench.raw),
            (f"{bench.name}.details", bench.details),
        ]
        if data.input_format != "single_benchmark_report":
            records.append(("report", payload))
        for subject, record in records:
            out.extend(_record_findings(bench, record, subject))
            for nested_name in ("instrument", "calibration"):
                nested = record.get(nested_name)
                if isinstance(nested, Mapping):
                    out.extend(_record_findings(bench, nested, f"{subject}.{nested_name}"))
        physical = benchmark_evidence_type(bench, data) in ("physical_measurement", "hybrid")
        out.extend(_coverage(payload, bench, policy, physical))
    return dedupe(out)
