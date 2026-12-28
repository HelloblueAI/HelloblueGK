"""Shared validation of measurement uncertainty for JSON and CSV evidence."""

from __future__ import annotations

from collections.abc import Mapping
import math
from typing import Any

from .numeric_precision import exact_decimal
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


def _uncertainty_records(
    payload: Mapping[str, Any], bench: NormalizedBenchmark
) -> list[tuple[str, Mapping[str, Any], bool]]:
    roots: list[tuple[str, Any, bool]] = [
        (bench.name, bench.raw, False),
        (f"{bench.name}.details", bench.details, False),
        ("report", payload, True),
        ("report.details", payload.get("details"), True),
        ("report.environment", payload.get("environment"), True),
    ]
    out: list[tuple[str, Mapping[str, Any], bool]] = []
    seen: set[int] = set()

    def add(subject: str, record: Any, shared: bool) -> None:
        if isinstance(record, Mapping) and id(record) not in seen:
            seen.add(id(record))
            out.append((subject, record, shared))

    for subject, record, shared in roots:
        add(subject, record, shared)
        if isinstance(record, Mapping):
            for nested_name in ("instrument", "calibration"):
                add(f"{subject}.{nested_name}", record.get(nested_name), shared)
    return out


def _same_uncertainty_field(name: str, left: Any, right: Any) -> bool:
    if name == "unit":
        return units_equivalent(left, right) or left == right
    if name in ("value", "confidence_level") and _finite(left) and _finite(right):
        try:
            return exact_decimal(left) == exact_decimal(right)
        except (ValueError, OverflowError):
            return False
    return bool(left == right)


def _conflict(subject: str, metric: str | None, field_name: str, previous: str) -> Finding:
    target = f" for metric '{metric}'" if metric is not None else ""
    return _fail(
        f"{subject}.uncertainty",
        f"Conflicting uncertainty '{field_name}'{target} in '{previous}' and '{subject}'. "
        "All recorded uncertainty declarations for the same measurement must agree.",
        "CONFLICTING_MEASUREMENT_UNCERTAINTY",
    )


_Declaration = tuple[str, str | None, dict[str, Any], bool]


def _declarations(
    records: list[tuple[str, Mapping[str, Any], bool]],
) -> tuple[list[_Declaration], list[Finding]]:
    declarations: list[_Declaration] = []
    findings: list[Finding] = []
    sibling = {
        "unit": "uncertainty_unit",
        "uncertainty_type": "uncertainty_type",
        "confidence_level": "confidence_level",
    }
    for subject, record, shared in records:
        for key in UNCERTAINTY_KEYS:
            if key not in record:
                continue
            for metric, entry in entries(record[key]):
                data: dict[str, Any] = dict(entry) if isinstance(entry, Mapping) else {"value": entry}
                for name, outer in sibling.items():
                    if outer not in record:
                        continue
                    if name in data and not _same_uncertainty_field(name, data[name], record[outer]):
                        findings.append(_conflict(f"{subject}.{key}", metric, name, f"{subject}.{outer}"))
                    else:
                        data.setdefault(name, record[outer])
                declarations.append((f"{subject}.{key}", metric, data, shared))
    return declarations, findings


def _compare_group(
    bench: NormalizedBenchmark, metric: str | None, group: list[_Declaration]
) -> list[Finding]:
    findings: list[Finding] = []
    first: dict[str, tuple[str, Any]] = {}
    for subject, _, data, _ in group:
        for name in ("value", "unit", "uncertainty_type", "confidence_level"):
            if name not in data:
                continue
            value = data[name]
            if name not in first:
                first[name] = (subject, value)
                continue
            previous, expected = first[name]
            if not _same_uncertainty_field(name, expected, value):
                findings.append(_conflict(subject, metric, name, previous))
                return findings
    return findings


def _cross_record_conflicts(
    payload: Mapping[str, Any], bench: NormalizedBenchmark
) -> list[Finding]:
    declarations, findings = _declarations(_uncertainty_records(payload, bench))
    if not declarations:
        return findings
    metrics = _metrics(bench)
    local_metrics = {
        metric for _, metric, _, shared in declarations
        if metric is not None and not shared
    }
    targets = set(metrics) | local_metrics
    scalars = [d for d in declarations if d[1] is None]
    mapped: dict[str, list[_Declaration]] = {}
    for declaration in declarations:
        metric = declaration[1]
        if metric is not None and (metric in targets or not metrics):
            mapped.setdefault(metric, []).append(declaration)
    if not targets:
        targets.update(mapped)
    if not targets:
        return findings + _compare_group(bench, None, scalars)
    for metric in sorted(targets, key=str):
        group = scalars + mapped.get(metric, [])
        if len(group) > 1:
            findings.extend(_compare_group(bench, metric, group))
    return findings


def _scalar_uncertainty(value: Any) -> bool:
    if isinstance(value, Mapping):
        value = value.get("value")
    return _finite(value) and value >= 0


def _coverage(
    payload: Mapping[str, Any], bench: NormalizedBenchmark, policy: Any, physical: bool
) -> list[Finding]:
    """A per-metric uncertainty mapping must cover every metric when uncertainty is required."""
    if not physical or policy is None or getattr(policy, "require_physical_uncertainty", False) is not True:
        return []
    records = _uncertainty_records(payload, bench)
    primary = {
        id(record)
        for record in (bench.raw, bench.details, payload, payload.get("details"))
        if isinstance(record, Mapping)
    }
    metrics = _metrics(bench)
    scalar_present = any(
        key in record and _scalar_uncertainty(record[key])
        for _, record, _ in records
        for key in UNCERTAINTY_KEYS
    )
    mapped: list[Mapping[str, Any]] = []
    for _, record, _ in records:
        for key in UNCERTAINTY_KEYS:
            value = record.get(key)
            if not isinstance(value, Mapping) or "value" in value:
                continue
            # Instrument, calibration, and environment records may describe
            # channels or sensors rather than benchmark metrics. Such a mapping
            # does not replace an otherwise valid scalar uncertainty.
            if (
                id(record) not in primary
                and value
                and scalar_present
                and not any(metric in value for metric in metrics)
            ):
                continue
            mapped.append(value)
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
        out.extend(_cross_record_conflicts(payload, bench))
        out.extend(_coverage(payload, bench, policy, physical))
    return dedupe(out)
