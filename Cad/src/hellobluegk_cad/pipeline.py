"""End-to-end calibration: build, export, reimport, and measure a 50 mm cube."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .errors import CadError
from .export import export_step, export_stl, import_step
from .geometry import CALIBRATION_CUBE_MM, make_calibration_cube
from .paths import prepare_output_dir
from .units import convert_length, convert_volume
from .validate import assert_calibration_cube


def run_calibration_cube(
    output_dir: str | Path | None = None,
    edge_mm: float = CALIBRATION_CUBE_MM,
) -> dict[str, Any]:
    directory = prepare_output_dir(output_dir)
    cube = make_calibration_cube(edge_mm)
    native = assert_calibration_cube(cube, edge_mm)

    step_path = export_step(cube, directory / "calibration_cube_50mm.step")
    stl_path = export_stl(cube, directory / "calibration_cube_50mm.stl")
    reimported = import_step(step_path)
    roundtrip = assert_calibration_cube(reimported, edge_mm)

    return {
        "ok": True,
        "code": "CALIBRATION_PASSED",
        "message": "The 50 mm calibration cube exported, reimported, and matched the expected size and volume.",
        "units": "mm",
        "edge_mm": edge_mm,
        "edge_m": convert_length(edge_mm, "mm", "m"),
        "output_dir": str(directory),
        "step_path": str(step_path),
        "stl_path": str(stl_path),
        "stl_bytes": stl_path.stat().st_size,
        "native": native,
        "reimported": roundtrip,
        "native_volume_m3": convert_volume(native["volume_mm3"], "mm3", "m3"),
        "note": "Calibration geometry only. This is not engine geometry and not a performance result.",
    }


def run_calibration_cube_safe(
    output_dir: str | Path | None = None,
    edge_mm: float = CALIBRATION_CUBE_MM,
) -> dict[str, Any]:
    try:
        return run_calibration_cube(output_dir=output_dir, edge_mm=edge_mm)
    except CadError as exc:
        return exc.to_dict()
