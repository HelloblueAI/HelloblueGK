"""Scale-aware consistency checks and numeric formatting for engineering comparisons."""

from __future__ import annotations

import math
import re
from decimal import Decimal, DecimalException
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


MAX_DECIMAL_TOKEN_CHARS = 1024
MAX_DECIMAL_DIGITS = 256
MAX_DECIMAL_EXPONENT = 2048
_DECIMAL_TOKEN = re.compile(
    r"([+-]?)([0-9]*)(?:\.([0-9]*))?(?:[eE]([+-]?[0-9]+))?"
)


class ExactFloat(float):
    """A binary float retaining the bounded decimal value of its input token."""

    decimal_value: Decimal

    def __new__(cls, number: float, decimal_value: Decimal) -> "ExactFloat":
        obj = super().__new__(cls, number)
        obj.decimal_value = decimal_value
        return obj

    def __reduce__(self) -> Any:
        return (_restore_exact_float, (float(self), self.decimal_value))


def _restore_exact_float(number: float, decimal_value: Decimal) -> ExactFloat:
    return ExactFloat(number, decimal_value)


def bounded_decimal(text: str) -> Decimal:
    """Parse a decimal token without allowing unbounded digits or exponents."""
    if not isinstance(text, str) or len(text) > MAX_DECIMAL_TOKEN_CHARS:
        raise ValueError(
            f"Numeric token exceeds the exact-decimal limit of {MAX_DECIMAL_TOKEN_CHARS} characters."
        )
    match = _DECIMAL_TOKEN.fullmatch(text)
    if match is None:
        raise ValueError("Numeric token is not a decimal number.")
    sign, whole, fraction, exponent = match.groups()
    fraction = fraction or ""
    if not whole and not fraction:
        raise ValueError("Numeric token is not a decimal number.")
    power = 0
    if exponent is not None:
        digits = exponent.lstrip("+-").lstrip("0") or "0"
        if len(digits) > 6:
            raise ValueError("Numeric exponent exceeds the exact-decimal limit.")
        power = int(digits) * (-1 if exponent.startswith("-") else 1)
    if abs(power) > MAX_DECIMAL_EXPONENT:
        raise ValueError("Numeric exponent exceeds the exact-decimal limit.")
    coefficient = (whole + fraction).lstrip("0")
    significant = coefficient.rstrip("0")
    if not significant:
        return Decimal("-0") if sign == "-" else Decimal(0)
    if len(significant) > MAX_DECIMAL_DIGITS:
        raise ValueError(
            f"Numeric value exceeds the exact-decimal limit of {MAX_DECIMAL_DIGITS} significant digits."
        )
    trailing = len(coefficient) - len(significant)
    scale = power - len(fraction) + trailing
    try:
        return Decimal(f"{sign}{significant}E{scale}")
    except (DecimalException, ValueError, OverflowError) as exc:
        raise ValueError("Numeric token cannot be represented as a bounded decimal.") from exc


def preserve_decimal(number: float, text: str) -> float:
    """Retain the input decimal when binary conversion changes its decimal value."""
    decimal_value = bounded_decimal(text)
    if decimal_value == Decimal(repr(float(number))):
        return number
    return ExactFloat(number, decimal_value)


def exact_decimal(value: Any) -> Decimal:
    """Return the original decimal value of a finite input number."""
    if isinstance(value, bool):
        raise ValueError("Boolean values are not engineering numbers.")
    if isinstance(value, ExactFloat):
        return value.decimal_value
    if isinstance(value, int):
        if value.bit_length() > 4096:
            raise ValueError("Integer exceeds the exact-decimal limit.")
        return Decimal(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Numeric value is not finite.")
        return Decimal(repr(float(value)))
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Numeric value is not finite.")
        return bounded_decimal(str(value))
    if isinstance(value, str):
        return bounded_decimal(value)
    raise ValueError("Value is not a finite engineering number.")


def preserve_number(value: Any) -> float:
    """Convert a validated number to float while retaining its exact decimal value."""
    number = float(value)
    if isinstance(value, ExactFloat):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        decimal_value = exact_decimal(value)
        if decimal_value != Decimal(repr(number)):
            return ExactFloat(number, decimal_value)
    return number


def decimal_text(value: Any) -> str:
    decimal_value = exact_decimal(value)
    if decimal_value == 0:
        return "0"
    text = str(decimal_value)
    if "E" in text:
        mantissa, exponent = text.split("E")
        return f"{mantissa}e{int(exponent):+d}"
    return text


def exact_pair(left: Any, right: Any) -> tuple[str, str]:
    """Format a pair, showing original decimals when rounding would hide a difference."""
    a, b = format_pair(float(left), float(right))
    if exact_decimal(left) != exact_decimal(right) and (
        Decimal(a) == Decimal(b) or a == b
    ):
        return decimal_text(left), decimal_text(right)
    return a, b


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
