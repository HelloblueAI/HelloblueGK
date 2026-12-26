"""Geometry checks for calibration solids. Results are measurements of the solid."""

from __future__ import annotations

from typing import Any

from .errors import CadError

DEFAULT_LENGTH_TOLERANCE_MM = 0.05
DEFAULT_VOLUME_TOLERANCE_MM3 = 1.0


def _shape(workplane_or_shape: Any) -> Any:
    if hasattr(workplane_or_shape, "val"):
        return workplane_or_shape.val()
    return workplane_or_shape


def measure_solid(workplane_or_shape: Any) -> dict[str, Any]:
    shape = _shape(workplane_or_shape)
    try:
        valid = bool(shape.isValid())
        volume = float(shape.Volume())
        box = shape.BoundingBox()
        size = {
            "x_mm": float(box.xlen),
            "y_mm": float(box.ylen),
            "z_mm": float(box.zlen),
        }
    except Exception as exc:
        raise CadError(
            "MEASUREMENT_FAILED",
            "The solid could not be measured.",
            {"error": str(exc)},
        ) from exc
    return {
        "valid": valid,
        "volume_mm3": volume,
        "bounding_box_mm": size,
    }


def assert_calibration_cube(
    workplane_or_shape: Any,
    edge_mm: float,
    length_tolerance_mm: float = DEFAULT_LENGTH_TOLERANCE_MM,
    volume_tolerance_mm3: float = DEFAULT_VOLUME_TOLERANCE_MM3,
) -> dict[str, Any]:
    measured = measure_solid(workplane_or_shape)
    expected_volume = edge_mm ** 3
    failures: list[str] = []

    if not measured["valid"]:
        failures.append("solid is not valid")
    if measured["volume_mm3"] <= 0:
        failures.append("volume is not positive")

    for axis in ("x_mm", "y_mm", "z_mm"):
        actual = measured["bounding_box_mm"][axis]
        if abs(actual - edge_mm) > length_tolerance_mm:
            failures.append(
                f"bounding box {axis} {actual} differs from {edge_mm} mm"
            )

    if abs(measured["volume_mm3"] - expected_volume) > volume_tolerance_mm3:
        failures.append(
            f"volume {measured['volume_mm3']} differs from {expected_volume} mm3"
        )

    measured["expected_edge_mm"] = edge_mm
    measured["expected_volume_mm3"] = expected_volume
    measured["length_tolerance_mm"] = length_tolerance_mm
    measured["volume_tolerance_mm3"] = volume_tolerance_mm3
    measured["passed"] = not failures
    if failures:
        raise CadError(
            "CALIBRATION_CHECK_FAILED",
            "Calibration cube checks failed.",
            {"failures": failures, "measured": measured},
        )
    return measured
