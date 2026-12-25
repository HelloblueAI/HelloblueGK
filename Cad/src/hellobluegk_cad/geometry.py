"""Neutral calibration solids. These are not engine geometry."""

from __future__ import annotations

from typing import Any

from .detect import detect_cadquery
from .errors import CadError

CALIBRATION_CUBE_MM = 50.0


def require_cadquery() -> Any:
    status = detect_cadquery()
    if not status["ok"]:
        raise CadError(
            status.get("code", "CADQUERY_MISSING"),
            status.get("message", "CadQuery is not available."),
            status.get("details", {}),
        )
    import cadquery as cq

    return cq


def make_calibration_cube(edge_mm: float = CALIBRATION_CUBE_MM) -> Any:
    if edge_mm <= 0:
        raise CadError(
            "INVALID_EDGE_LENGTH",
            "Calibration cube edge length must be positive.",
            {"edge_mm": edge_mm},
        )
    cq = require_cadquery()
    return cq.Workplane("XY").box(edge_mm, edge_mm, edge_mm)
