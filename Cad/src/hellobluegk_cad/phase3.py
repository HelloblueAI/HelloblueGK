"""Phase 3 smoke check: Gmsh and CalculiX installation, meshing, and solver execution."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .calculix_solver import detect_calculix, run_calculix_smoke
from .errors import CadError
from .gmsh_mesh import detect_gmsh, generate_mesh
from .paths import prepare_output_dir
from .pipeline import run_calibration_cube


def run_phase3_smoke(output_dir: str | Path | None = None) -> dict[str, Any]:
    """Detect Gmsh and CalculiX, mesh the 50 mm calibration cube, and run the CalculiX smoke deck."""
    directory = prepare_output_dir(output_dir)

    gmsh_status = detect_gmsh()
    calculix_status = detect_calculix()
    missing = [
        status["code"]
        for status in (gmsh_status, calculix_status)
        if not status.get("ok")
    ]
    if missing:
        raise CadError(
            "PHASE3_TOOLS_MISSING",
            "Phase 3 requires both Gmsh and CalculiX to be installed.",
            {"gmsh": gmsh_status, "calculix": calculix_status, "failures": missing},
        )

    calibration = run_calibration_cube(output_dir=directory / "calibration")
    step_path = calibration["step_path"]
    stl_path = calibration["stl_path"]
    mesh_dir = directory / "mesh"

    volume_msh = generate_mesh(
        step_path, mesh_dir / "calibration_cube_50mm.msh", dimension=3
    )
    volume_inp = generate_mesh(
        step_path, mesh_dir / "calibration_cube_50mm.inp", dimension=3
    )
    surface_msh = generate_mesh(
        stl_path, mesh_dir / "calibration_cube_50mm_surface.msh", dimension=2
    )
    solver = run_calculix_smoke(directory / "calculix")

    return {
        "ok": True,
        "code": "PHASE3_SMOKE_PASSED",
        "message": "Gmsh and CalculiX are installed; the calibration cube was meshed and the CalculiX smoke deck solved.",
        "output_dir": str(directory),
        "gmsh": gmsh_status,
        "calculix": calculix_status,
        "volume_mesh_msh": volume_msh.to_dict(),
        "volume_mesh_inp": volume_inp.to_dict(),
        "surface_mesh_msh": surface_msh.to_dict(),
        "calculix_smoke": solver,
        "note": "Installation and execution smoke check only. Benchmark validation is Phase 5.",
    }


def run_phase3_smoke_safe(output_dir: str | Path | None = None) -> dict[str, Any]:
    """Run run_phase3_smoke and return a JSON-serializable dict, catching CadError."""
    try:
        return run_phase3_smoke(output_dir)
    except CadError as exc:
        return exc.to_dict()
