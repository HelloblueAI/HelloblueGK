"""Phase 4 smoke check: OpenFOAM and ParaView installation, CFD smoke solve, and headless inspection."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .errors import CadError
from .openfoam_cfd import detect_openfoam, run_openfoam_smoke
from .paraview_viz import detect_paraview, inspect_with_paraview, run_paraview_smoke
from .paths import prepare_output_dir


def run_phase4_smoke(output_dir: str | Path | None = None) -> dict[str, Any]:
    """Detect OpenFOAM and ParaView, solve the minimal cavity case, and inspect it headlessly."""
    directory = prepare_output_dir(output_dir)

    openfoam_status = detect_openfoam()
    paraview_status = detect_paraview()
    missing = [
        status["code"]
        for status in (openfoam_status, paraview_status)
        if not status.get("ok")
    ]
    if missing:
        raise CadError(
            "PHASE4_TOOLS_MISSING",
            "Phase 4 requires both OpenFOAM and ParaView to be installed.",
            {
                "openfoam": openfoam_status,
                "paraview": paraview_status,
                "failures": missing,
            },
        )

    openfoam_smoke = run_openfoam_smoke(directory / "openfoam")
    foam_file = openfoam_smoke["foam_file"]
    paraview_openfoam = inspect_with_paraview(foam_file)
    paraview_smoke = run_paraview_smoke()

    return {
        "ok": True,
        "code": "PHASE4_SMOKE_PASSED",
        "message": (
            "OpenFOAM and ParaView are installed; the cavity smoke case solved "
            "and was inspected headlessly by ParaView."
        ),
        "output_dir": str(directory),
        "openfoam": openfoam_status,
        "paraview": paraview_status,
        "openfoam_smoke": openfoam_smoke,
        "paraview_openfoam_inspect": paraview_openfoam.to_dict(),
        "paraview_smoke": paraview_smoke,
        "note": "Installation and execution smoke check only. Benchmark validation is Phase 5.",
    }


def run_phase4_smoke_safe(output_dir: str | Path | None = None) -> dict[str, Any]:
    """Run run_phase4_smoke and return a JSON-serializable dict, catching CadError."""
    try:
        return run_phase4_smoke(output_dir)
    except CadError as exc:
        return exc.to_dict()
