"""Parsing of auditor-controlled typed engineering comparison criteria."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .numeric_precision import preserve_number
from .units import canonical_unit, infer_unit_from_key, is_offset_temperature, suffix_problem, units_equivalent

EQUALITY = "equality"
UPPER_BOUND = "upper_bound"
LOWER_BOUND = "lower_bound"
MARGIN = "margin_of_safety"
DIRECT_ERROR = "direct_error"
MODES = (EQUALITY, UPPER_BOUND, LOWER_BOUND, MARGIN, DIRECT_ERROR)

DIRECT_LIMIT_FIELDS = ("max_error", "max_relative_error", "max_absolute_error")

_MODE_FIELDS = {
    UPPER_BOUND: frozenset({"comparison_mode", "expected_unit", "upper_bound"}),
    LOWER_BOUND: frozenset({"comparison_mode", "expected_unit", "lower_bound"}),
    MARGIN: frozenset({
        "comparison_mode", "expected_unit", "allowable", "safety_factor", "min_margin_of_safety",
    }),
    DIRECT_ERROR: frozenset({"comparison_mode", "expected_unit", *DIRECT_LIMIT_FIELDS}),
}


def is_typed(criterion: Any) -> bool:
    return criterion is not None and getattr(criterion, "comparison_mode", EQUALITY) != EQUALITY


def _number(
    raw: Mapping[str, Any],
    key: str,
    label: str,
    errors: list[str],
    *,
    required: bool = True,
    default: float | None = None,
    minimum: float | None = None,
    positive: bool = False,
) -> float | None:
    from .acceptance import finite_number

    if key not in raw:
        if required:
            errors.append(f"Policy field '{label}' must declare '{key}'.")
        return default
    value = raw[key]
    valid = finite_number(value)
    if valid and positive and float(value) <= 0.0:
        valid = False
    if valid and minimum is not None and float(value) < minimum:
        valid = False
    if not valid:
        requirement = "a finite number"
        if positive:
            requirement = "a finite positive number"
        elif minimum is not None:
            requirement = f"a finite number greater than or equal to {minimum:g}"
        errors.append(f"Policy field '{label}.{key}' must be {requirement}, got {value!r}.")
        return None
    return float(value)


def _check_unit(metric: str, unit: Any, mode: str, label: str, errors: list[str]) -> None:
    canonical = canonical_unit(unit)
    if canonical is None:
        errors.append(
            f"Policy field '{label}.expected_unit' must be a registered, "
            f"case-sensitive unit, got {unit!r}."
        )
        return
    problem = suffix_problem(metric)
    if problem:
        errors.append(f"Policy field '{label}': {problem}")
    inferred = infer_unit_from_key(metric)
    if inferred is not None and not units_equivalent(unit, inferred):
        errors.append(
            f"Policy field '{label}.expected_unit' ({unit}) contradicts the unit "
            f"implied by the metric name ({inferred})."
        )
    if mode == DIRECT_ERROR and canonical != "dimensionless":
        errors.append(
            f"Policy field '{label}.expected_unit' must be 'dimensionless' for direct_error; "
            "direct errors are expressed as fractions."
        )
    if mode == MARGIN and (is_offset_temperature(unit) or is_offset_temperature(inferred)):
        errors.append(
            f"Policy field '{label}' cannot use margin_of_safety with an offset temperature scale."
        )


def _mode_values(mode: str, raw: Mapping[str, Any], label: str, errors: list[str]) -> dict[str, Any]:
    if mode in (UPPER_BOUND, LOWER_BOUND):
        value = _number(raw, mode, label, errors)
        if value is not None:
            try:
                return {mode: preserve_number(raw[mode])}
            except (ValueError, OverflowError) as exc:
                errors.append(f"Policy field '{label}.{mode}' is invalid: {exc}.")
                return {}
        return {mode: value}
    if mode == MARGIN:
        return {
            "allowable": _number(raw, "allowable", label, errors, positive=True),
            "safety_factor": _number(
                raw, "safety_factor", label, errors, required=False, default=1.0, minimum=1.0
            ),
            "min_margin_of_safety": _number(
                raw, "min_margin_of_safety", label, errors, minimum=0.0
            ),
        }
    declared = [key for key in DIRECT_LIMIT_FIELDS if key in raw]
    if len(declared) != 1:
        errors.append(
            f"Policy field '{label}' must declare exactly one of "
            + ", ".join(f"'{key}'" for key in DIRECT_LIMIT_FIELDS)
            + " for direct_error."
        )
        return {}
    return {"max_error": _number(raw, declared[0], label, errors, minimum=0.0)}


def parse_typed_criterion(
    benchmark: str,
    metric: str,
    raw: Mapping[str, Any],
    errors: list[str],
) -> Any:
    from .acceptance import AcceptanceCriterion

    label = f"acceptance_criteria.{benchmark}.{metric}"
    mode = raw.get("comparison_mode")
    if not isinstance(mode, str) or mode not in _MODE_FIELDS:
        errors.append(
            f"Policy field '{label}.comparison_mode' must be one of "
            + ", ".join(MODES) + f", got {mode!r}."
        )
        return None
    before = len(errors)
    unknown = sorted(str(k) for k in raw if k not in _MODE_FIELDS[mode])
    if unknown:
        errors.append(
            f"Policy field '{label}' contains unsupported field(s) for {mode}: "
            + ", ".join(unknown) + "."
        )
    unit = raw.get("expected_unit")
    _check_unit(metric, unit, mode, label, errors)
    values = _mode_values(mode, raw, label, errors)
    if len(errors) != before:
        return None
    return AcceptanceCriterion(
        benchmark=benchmark,
        metric=metric,
        expected_unit=str(unit),
        comparison_mode=mode,
        **values,
    )
