"""End-to-end calibration: build, export, reimport, and measure a 50 mm cube."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .errors import CadError
from .export import export_step, export_stl, import_step
from .geometry import CALIBRATION_CUBE_MM, make_calibration_cube
from .mesh_validation import validate_stl_mesh
from .paths import prepare_output_dir
from .units import convert_length, convert_volume
from .validate import assert_calibration_cube


def _edge_label(edge_mm: float) -> str:
    """Format an edge length for filenames and messages without a trailing .0."""
    if float(edge_mm).is_integer():
        return str(int(edge_mm))
    return format(edge_mm, ".12g")


def run_calibration_cube(
    output_dir: str | Path | None = None,
    edge_mm: float = CALIBRATION_CUBE_MM,
) -> dict[str, Any]:
    directory = prepare_output_dir(output_dir)
    cube = make_calibration_cube(edge_mm)
    native = assert_calibration_cube(cube, edge_mm)

    label = _edge_label(edge_mm)
    step_path = export_step(cube, directory / f"calibration_cube_{label}mm.step")
    stl_path = export_stl(cube, directory / f"calibration_cube_{label}mm.stl")
    reimported = import_step(step_path)
    roundtrip = assert_calibration_cube(reimported, edge_mm)

    stl_mesh = validate_stl_mesh(
        stl_path,
        expected_bbox_mm=(edge_mm, edge_mm, edge_mm),
        expected_volume_mm3=edge_mm ** 3,
    )
    if not stl_mesh.passed:
        raise CadError(
            "STL_MESH_VALIDATION_FAILED",
            "Exported calibration cube STL failed mesh validation.",
            {"stl_mesh": stl_mesh.to_dict()},
        )

    return {
        "ok": True,
        "code": "CALIBRATION_PASSED",
        "message": f"The {label} mm calibration cube exported, reimported, and matched the expected size and volume.",
        "units": "mm",
        "edge_mm": edge_mm,
        "edge_m": convert_length(edge_mm, "mm", "m"),
        "output_dir": str(directory),
        "step_path": str(step_path),
        "stl_path": str(stl_path),
        "stl_bytes": stl_path.stat().st_size,
        "stl_mesh": stl_mesh.to_dict(),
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
