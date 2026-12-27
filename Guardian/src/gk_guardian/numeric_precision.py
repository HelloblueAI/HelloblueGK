"""Scale-aware consistency checks and numeric formatting for engineering comparisons."""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any

CONSISTENCY_RELATIVE = 1e-6


def _finite(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def roundoff_allowance(measured: float | None, analytical: float | None) -> float:
    """Floating-point resolution of a relative error computed from two input values."""
    if measured is None or analytical is None or analytical == 0.0:
        return 0.0
    resolution = math.ulp(float(measured)) + math.ulp(float(analytical))
    result = resolution / abs(float(analytical))
    return result if math.isfinite(result) else 0.0


def error_consistency_limit(
    reported: float,
    recomputed: float,
    *,
    measured: float | None = None,
    analytical: float | None = None,
    tolerance: float | None = None,
) -> float:
    """Allowed discrepancy between a claimed error and the independently computed error."""
    if not (math.isfinite(reported) and math.isfinite(recomputed)):
        return 0.0
    if recomputed == 0.0:
        return 0.0
    scaled = CONSISTENCY_RELATIVE * max(abs(reported), abs(recomputed))
    floor = roundoff_allowance(measured, analytical)
    if tolerance is not None and math.isfinite(tolerance):
        floor = min(floor, abs(tolerance) * CONSISTENCY_RELATIVE)
    return max(scaled, floor)


def errors_disagree(
    reported: float,
    recomputed: float,
    *,
    measured: float | None = None,
    analytical: float | None = None,
    tolerance: float | None = None,
) -> bool:
    if reported == recomputed and math.isfinite(reported):
        return False
    allowed = error_consistency_limit(
        reported,
        recomputed,
        measured=measured,
        analytical=analytical,
        tolerance=tolerance,
    )
    if abs(reported - recomputed) > allowed:
        return True
    if tolerance is not None and math.isfinite(tolerance):
        return (reported <= tolerance) != (recomputed <= tolerance)
    return False


def exact_number(value: float) -> str:
    """Shortest decimal representation that round-trips to the same float."""
    if value == 0:
        return "0"
    text = repr(float(value))
    if text.endswith(".0"):
        return text[:-2]
    return text


def exact_percent(value: float) -> str:
    """Percentage computed in decimal so multiplying by 100 adds no binary error."""
    if value == 0:
        return "0%"
    if not math.isfinite(value):
        return f"{value}%"
    scaled = Decimal(repr(float(value))) * 100
    if Decimal("1e-6") <= abs(scaled) < Decimal("1e16"):
        text = format(scaled, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
    else:
        mantissa, exponent = format(scaled.normalize(), "E").split("E")
        text = f"{mantissa}e{int(exponent):+d}"
    return text + "%"


def _parse(text: str) -> float:
    return float(text.rstrip("%"))


def _order(a: float, b: float) -> int:
    return (a > b) - (a < b)


def _default(value: float, percent: bool, digits: int) -> str:
    if percent:
        return f"{value * 100.0:.4f}%"
    return f"{value:.{digits}g}"


def format_group(values: list[float | None], *, percent: bool = False, digits: int = 6) -> list[str]:
    """Format values, increasing precision only when default rounding hides a difference."""
    out = ["n/a" if v is None else _default(v, percent, digits) for v in values]
    present = [(i, float(v)) for i, v in enumerate(values) if v is not None]
    if any(not math.isfinite(v) for _, v in present):
        return out
    hidden = any(v != 0.0 and _parse(out[i]) == 0.0 for i, v in present)
    if not hidden:
        for n, (i, a) in enumerate(present):
            for j, b in present[n + 1:]:
                if _order(a, b) != _order(_parse(out[i]), _parse(out[j])):
                    hidden = True
                    break
            if hidden:
                break
    if not hidden:
        return out
    for i, v in present:
        out[i] = exact_percent(v) if percent else exact_number(v)
    return out


def format_pair(
    left: float | None,
    right: float | None,
    *,
    percent: bool = False,
    digits: int = 6,
) -> tuple[str, str]:
    a, b = format_group([left, right], percent=percent, digits=digits)
    return a, b
