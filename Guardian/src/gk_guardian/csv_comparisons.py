"""CSV column mapping for typed comparisons and physical measurement uncertainty."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from .acceptance import benchmark_criteria
from .comparison_policy import EQUALITY, MODES
from .models import NormalizedBenchmark
from .units import units_equivalent

COMPARISON_COLUMNS = (
    "comparison_mode",
    "upper_bound",
    "lower_bound",
    "allowable",
    "safety_factor",
    "margin_of_safety",
    "error",
    "bound_unit",
)
UNCERTAINTY_COLUMNS = ("uncertainty", "uncertainty_unit", "uncertainty_type", "confidence_level")
PHYSICAL_COLUMNS = ("instrument_id", "sensor_id", "calibration_id", "calibration_date")
EXTRA_COLUMNS = COMPARISON_COLUMNS + UNCERTAINTY_COLUMNS + PHYSICAL_COLUMNS

FIELD_MAP = {
    "comparison_mode": "comparison_modes",
    "upper_bound": "upper_bound",
    "lower_bound": "lower_bound",
    "allowable": "allowable",
    "safety_factor": "safety_factor",
    "margin_of_safety": "margin_of_safety",
    "error": "error",
    "bound_unit": "bound_units",
}
TEXT_COLUMNS = frozenset({"comparison_mode", "bound_unit"})


def row_mode(row: dict[str, str], policy: Any) -> str:
    """Determine which CSV cells a row needs; verification still enforces auditor policy."""
    declared = row.get("comparison_mode", "")
    if policy is not None:
        probe = NormalizedBenchmark(
            name=row["benchmark"], solver=None, solver_version=None, claimed_ok=None,
            measured={}, analytical={}, relative_error={}, tolerance={}, units={},
            details={}, evidence_type=None, raw={},
        )
        criterion = benchmark_criteria(probe, policy).get(row["metric"])
        if criterion is not None:
            return criterion.comparison_mode
    if declared in MODES:
        return declared
    return EQUALITY


def add_numeric_values(
    bench: dict[str, Any],
    row: dict[str, str],
    line: int,
    mode: str,
    parse: Callable[[str, str, int], float],
    fail: Callable[[str, str], Exception],
) -> None:
    metric = row["metric"]
    if mode not in MODES:
        raise fail("INVALID_COMPARISON_MODE", f"CSV line {line}: invalid comparison mode {mode!r}.")
    for column in ("measured", "analytical", "tolerance"):
        value = row.get(column)
        if mode != EQUALITY and (value is None or value == ""):
            continue
        if value is None:
            raise fail(
                "INVALID_CSV_HEADER",
                f"CSV header is missing required column(s): {column}.",
            )
        bench[column][metric] = parse(value, column, line)

    for column, target in FIELD_MAP.items():
        value = row.get(column, "")
        if value == "":
            continue
        parsed: Any = value if column in TEXT_COLUMNS else parse(value, column, line)
        bench.setdefault(target, {})[metric] = parsed


def add_uncertainty(
    bench: dict[str, Any],
    row: dict[str, str],
    line: int,
    parse: Callable[[str, str, int], float],
    fail: Callable[[str, str], Exception],
) -> None:
    metric = row["metric"]
    present = [column for column in UNCERTAINTY_COLUMNS if row.get(column, "") != ""]
    if present:
        if "uncertainty" not in present:
            raise fail(
                "INVALID_CSV_UNCERTAINTY",
                f"CSV line {line}: uncertainty metadata requires an 'uncertainty' value.",
            )
        value = parse(row["uncertainty"], "uncertainty", line)
        entry: Any = value
        if len(present) > 1:
            entry = {"value": value}
            if row.get("uncertainty_unit"):
                entry["unit"] = row["uncertainty_unit"]
            if row.get("uncertainty_type"):
                entry["uncertainty_type"] = row["uncertainty_type"]
            if row.get("confidence_level"):
                entry["confidence_level"] = parse(
                    row["confidence_level"], "confidence_level", line
                )
        if metric == "value":
            raise fail(
                "INVALID_CSV_UNCERTAINTY",
                f"CSV line {line}: per-metric uncertainty is ambiguous for a metric named 'value'; "
                "rename the metric or use sidecar metadata.",
            )
        bench.setdefault("uncertainty", {})[metric] = entry

    for column in PHYSICAL_COLUMNS:
        value = row.get(column, "")
        if not value:
            continue
        if column in bench and bench[column] != value:
            raise fail(
                "CONFLICTING_CSV_METADATA",
                f"CSV line {line}: benchmark '{row['benchmark']}' has conflicting '{column}' values.",
            )
        bench[column] = value


def _normalized_uncertainty(value: Any) -> Any:
    if isinstance(value, Mapping):
        return dict(value)
    return {"value": value}


def _compatible_uncertainty(row_value: Any, sidecar_value: Any) -> bool:
    left = _normalized_uncertainty(row_value)
    right = _normalized_uncertainty(sidecar_value)
    if left.get("value") != right.get("value"):
        return False
    for key in ("unit", "uncertainty_type", "confidence_level"):
        if key in left and key in right:
            if key == "unit":
                if not units_equivalent(left[key], right[key]):
                    return False
            elif left[key] != right[key]:
                return False
    return True


def uncertainty_sidecar_problem(
    payload: Mapping[str, Any], benchmarks: Mapping[str, Mapping[str, Any]]
) -> str | None:
    """Reject contradictory uncertainty declarations in CSV rows and the sidecar."""
    per_benchmark = payload.get("benchmark_metadata")
    for name, bench in benchmarks.items():
        rows = bench.get("uncertainty")
        if not isinstance(rows, Mapping):
            continue
        sources: list[Mapping[str, Any]] = [payload]
        if isinstance(per_benchmark, Mapping) and isinstance(per_benchmark.get(name), Mapping):
            sources.append(per_benchmark[name])
        for source in sources:
            for key in ("uncertainty", "measurement_uncertainty"):
                if key not in source:
                    continue
                value = source[key]
                for metric, row_value in rows.items():
                    other = value
                    if isinstance(value, Mapping) and "value" not in value:
                        if metric not in value:
                            continue
                        other = value[metric]
                    if not _compatible_uncertainty(row_value, other):
                        return (
                            f"CSV benchmark '{name}' metric '{metric}' has conflicting "
                            "uncertainty values in the CSV and metadata sidecar."
                        )
    return None


def copy_metric_fields(single: dict[str, Any], bench: dict[str, Any], metric: str) -> None:
    """Copy typed fields into the single-metric benchmark used for mixed CSV claims."""
    for target in FIELD_MAP.values():
        values = bench.get(target)
        if isinstance(values, dict) and metric in values:
            single[target] = {metric: values[metric]}


def has_direct_error(bench: Any, metric: str) -> bool:
    errors = bench.raw.get("error")
    return isinstance(errors, dict) and metric in errors and errors[metric] is not None


__all__ = [
    "EXTRA_COLUMNS",
    "add_numeric_values",
    "add_uncertainty",
    "copy_metric_fields",
    "has_direct_error",
    "row_mode",
]
