"""Length and volume conversion. CadQuery calibration uses millimetres."""

from __future__ import annotations

from .errors import CadError

_LENGTH_TO_METRE = {
    "mm": 0.001,
    "cm": 0.01,
    "m": 1.0,
}

_VOLUME_TO_CUBIC_METRE = {
    "mm3": 1e-9,
    "cm3": 1e-6,
    "m3": 1.0,
}


def convert_length(value: float, source: str, target: str) -> float:
    try:
        metres = float(value) * _LENGTH_TO_METRE[source]
        return metres / _LENGTH_TO_METRE[target]
    except KeyError as exc:
        raise CadError(
            "UNKNOWN_LENGTH_UNIT",
            "Length unit must be mm, cm, or m.",
            {"source": source, "target": target, "unknown": str(exc)},
        ) from exc


def convert_volume(value: float, source: str, target: str) -> float:
    try:
        cubic_metres = float(value) * _VOLUME_TO_CUBIC_METRE[source]
        return cubic_metres / _VOLUME_TO_CUBIC_METRE[target]
    except KeyError as exc:
        raise CadError(
            "UNKNOWN_VOLUME_UNIT",
            "Volume unit must be mm3, cm3, or m3.",
            {"source": source, "target": target, "unknown": str(exc)},
        ) from exc
