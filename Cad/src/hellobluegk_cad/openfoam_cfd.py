"""OpenFOAM CFD installation detection and minimal headless smoke case runner.

Phase 4 verifies OpenFOAM installation and headless execution (blockMesh + icoFoam).
Benchmark validation against standard CFD cases is Phase 5.
"""

from __future__ import annotations

from dataclasses import dataclass
import glob
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from .errors import CadError
from .paths import prepare_output_dir

DEFAULT_DETECT_TIMEOUT_SECONDS = 15.0
DEFAULT_SOLVE_TIMEOUT_SECONDS = 120.0
OPENFOAM_DIR_ENV = "HELLOBLUEGK_OPENFOAM_DIR"
BLOCKMESH_ENV = "HELLOBLUEGK_BLOCKMESH_CMD"
ICOFOAM_ENV = "HELLOBLUEGK_ICOFOAM_CMD"

_STANDARD_OPENFOAM_ROOTS = (
    "/usr/share/openfoam",
    "/usr/lib/openfoam/openfoam*",
    "/opt/openfoam*",
)

_VERSION_USING_PATTERN = re.compile(
    r"Using:\s*OpenFOAM-([A-Za-z0-9._-]*)(?:\s*\(([^)]+)\))?",
    re.IGNORECASE,
)
_VERSION_BUILD_PATTERN = re.compile(r"\bOPENFOAM=([A-Za-z0-9._-]+)", re.IGNORECASE)
_CELLS_PATTERN = re.compile(r"\bnCells:\s*(\d+)")
_POINTS_PATTERN = re.compile(r"\bnPoints:\s*(\d+)")

SMOKE_BLOCK_MESH_DICT = """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      blockMeshDict;
}

scale 0.1;

vertices
(
    (0 0 0)
    (1 0 0)
    (1 1 0)
    (0 1 0)
    (0 0 0.1)
    (1 0 0.1)
    (1 1 0.1)
    (0 1 0.1)
);

blocks
(
    hex (0 1 2 3 4 5 6 7) (4 4 1) simpleGrading (1 1 1)
);

edges
(
);

boundary
(
    movingWall
    {
        type wall;
        faces
        (
            (3 7 6 2)
        );
    }
    fixedWalls
    {
        type wall;
        faces
        (
            (0 4 7 3)
            (2 6 5 1)
            (1 5 4 0)
        );
    }
    frontAndBack
    {
        type empty;
        faces
        (
            (0 3 2 1)
            (4 5 6 7)
        );
    }
);

mergePatchPairs
(
);
"""

SMOKE_CONTROL_DICT = """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "system";
    object      controlDict;
}

application     icoFoam;
startFrom       startTime;
startTime       0;
stopAt          endTime;
endTime         0.025;
deltaT          0.005;
writeControl    timeStep;
writeInterval   5;
purgeWrite      0;
writeFormat     ascii;
writePrecision  6;
writeCompression off;
timeFormat      general;
timePrecision   6;
runTimeModifiable true;
"""

SMOKE_FV_SCHEMES = """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "system";
    object      fvSchemes;
}

ddtSchemes
{
    default         Euler;
}

gradSchemes
{
    default         Gauss linear;
    grad(p)         Gauss linear;
}

divSchemes
{
    default         none;
    div(phi,U)      Gauss linear;
}

laplacianSchemes
{
    default         Gauss linear orthogonal;
}

interpolationSchemes
{
    default         linear;
}

snGradSchemes
{
    default         orthogonal;
}
"""

SMOKE_FV_SOLUTION = """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "system";
    object      fvSolution;
}

solvers
{
    p
    {
        solver          PCG;
        preconditioner  DIC;
        tolerance       1e-06;
        relTol          0.05;
    }

    pFinal
    {
        $p;
        relTol          0;
    }

    U
    {
        solver          smoothSolver;
        smoother        symGaussSeidel;
        tolerance       1e-05;
        relTol          0;
    }
}

PISO
{
    nCorrectors     2;
    nNonOrthogonalCorrectors 0;
    pRefCell        0;
    pRefValue       0;
}
"""

SMOKE_TRANSPORT_PROPERTIES = """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "constant";
    object      transportProperties;
}

nu              [0 2 -1 0 0 0 0] 0.01;
"""

SMOKE_INITIAL_U = """FoamFile
{
    version     2.0;
    format      ascii;
    class       volVectorField;
    object      U;
}

dimensions      [0 1 -1 0 0 0 0];

internalField   uniform (0 0 0);

boundaryField
{
    movingWall
    {
        type            fixedValue;
        value           uniform (1 0 0);
    }

    fixedWalls
    {
        type            noSlip;
    }

    frontAndBack
    {
        type            empty;
    }
}
"""

SMOKE_INITIAL_P = """FoamFile
{
    version     2.0;
    format      ascii;
    class       volScalarField;
    object      p;
}

dimensions      [0 2 -2 0 0 0 0];

internalField   uniform 0;

boundaryField
{
    movingWall
    {
        type            zeroGradient;
    }

    fixedWalls
    {
        type            zeroGradient;
    }

    frontAndBack
    {
        type            empty;
    }
}
"""


@dataclass(frozen=True)
class OpenFoamRunResult:
    case_dir: str
    foam_file: str
    blockmesh_executable: str
    icofoam_executable: str
    project_dir: str | None
    version: str | None
    cell_count: int | None
    point_count: int | None
    time_directories: tuple[str, ...]
    final_time: str
    final_fields: tuple[str, ...]
    blockmesh_log: str
    solver_log: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "code": "OPENFOAM_SMOKE_PASSED",
            "message": "OpenFOAM blockMesh and icoFoam smoke case completed cleanly.",
            "case_dir": self.case_dir,
            "foam_file": self.foam_file,
            "blockmesh_executable": self.blockmesh_executable,
            "icofoam_executable": self.icofoam_executable,
            "project_dir": self.project_dir,
            "version": self.version,
            "cell_count": self.cell_count,
            "point_count": self.point_count,
            "time_directories": list(self.time_directories),
            "final_time": self.final_time,
            "final_fields": list(self.final_fields),
            "blockmesh_log": self.blockmesh_log,
            "solver_log": self.solver_log,
        }


def _invalid_timeout(timeout_seconds: float) -> bool:
    return not (timeout_seconds > 0) or math.isnan(timeout_seconds)


def _has_control_dict(directory: Path) -> bool:
    return (directory / "etc" / "controlDict").is_file()


def _iter_standard_openfoam_roots() -> list[Path]:
    roots: list[Path] = []
    for pattern in _STANDARD_OPENFOAM_ROOTS:
        if "*" in pattern:
            matches = sorted(glob.glob(pattern), reverse=True)
            roots.extend(Path(m) for m in matches)
        else:
            roots.append(Path(pattern))
    return roots


def find_openfoam_project_dir(project_dir: str | Path | None = None) -> str | None:
    """Locate an OpenFOAM WM_PROJECT_DIR containing etc/controlDict."""
    candidates: list[Path] = []
    if project_dir is not None:
        explicit = Path(project_dir).expanduser()
        return str(explicit.resolve()) if _has_control_dict(explicit) else None

    for env_name in (OPENFOAM_DIR_ENV, "WM_PROJECT_DIR"):
        env_val = os.environ.get(env_name)
        if env_val:
            candidates.append(Path(env_val).expanduser())

    candidates.extend(_iter_standard_openfoam_roots())

    for candidate in candidates:
        if _has_control_dict(candidate):
            return str(candidate.resolve())
    return None


def find_openfoam_executable(
    tool_name: str,
    executable: str | None = None,
    *,
    env_var: str | None = None,
    project_dir: str | Path | None = None,
) -> str | None:
    """Locate an OpenFOAM binary (e.g., blockMesh or icoFoam)."""
    explicit = executable or (os.environ.get(env_var) if env_var else None)
    if explicit:
        candidate = Path(explicit).expanduser()
        if candidate.is_file():
            return str(candidate.resolve())
        return shutil.which(explicit)

    on_path = shutil.which(tool_name)
    if on_path:
        return on_path

    search_roots: list[Path] = []
    resolved_dir = find_openfoam_project_dir(project_dir)
    if resolved_dir:
        search_roots.append(Path(resolved_dir))
    search_roots.extend(_iter_standard_openfoam_roots())

    for root in search_roots:
        for bin_match in sorted(root.glob(f"platforms/*/bin/{tool_name}"), reverse=True):
            if bin_match.is_file():
                return str(bin_match.resolve())
    return None


def _build_openfoam_env(project_dir: str | None) -> dict[str, str]:
    env = dict(os.environ)
    if project_dir:
        env["WM_PROJECT_DIR"] = project_dir
    return env


def extract_openfoam_version(text: str) -> str | None:
    """Extract the OpenFOAM version string from -help or solver banner output."""
    match = _VERSION_USING_PATTERN.search(text or "")
    if not match:
        build_match = _VERSION_BUILD_PATTERN.search(text or "")
        return build_match.group(1) if build_match else None
    primary = (match.group(1) or "").strip()
    paren = (match.group(2) or "").strip()
    if primary:
        return primary
    if paren:
        return paren
    return None


def _fatal_error_lines(text: str) -> list[str]:
    return [
        line.strip()
        for line in (text or "").splitlines()
        if "FOAM FATAL ERROR" in line.upper()
    ]


def _has_end_marker(text: str) -> bool:
    return any(line.strip() == "End" for line in (text or "").splitlines())


def parse_blockmesh_stats(log_text: str) -> tuple[int | None, int | None]:
    """Parse nCells and nPoints from blockMesh output."""
    cells_match = _CELLS_PATTERN.search(log_text or "")
    points_match = _POINTS_PATTERN.search(log_text or "")
    cells = int(cells_match.group(1)) if cells_match else None
    points = int(points_match.group(1)) if points_match else None
    return cells, points


def detect_openfoam(
    blockmesh_executable: str | None = None,
    icofoam_executable: str | None = None,
    *,
    project_dir: str | Path | None = None,
    timeout_seconds: float = DEFAULT_DETECT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Report whether OpenFOAM (blockMesh and icoFoam) is available and runnable."""
    if _invalid_timeout(timeout_seconds):
        return CadError(
            "INVALID_TIMEOUT",
            "OpenFOAM timeout must be positive.",
            {"timeout_seconds": timeout_seconds},
        ).to_dict()

    wm_dir = find_openfoam_project_dir(project_dir)
    bm_exe = find_openfoam_executable(
        "blockMesh",
        blockmesh_executable,
        env_var=BLOCKMESH_ENV,
        project_dir=wm_dir,
    )
    ico_exe = find_openfoam_executable(
        "icoFoam",
        icofoam_executable,
        env_var=ICOFOAM_ENV,
        project_dir=wm_dir,
    )
    if not bm_exe or not ico_exe:
        return {
            "ok": False,
            "code": "OPENFOAM_NOT_FOUND",
            "message": (
                "OpenFOAM binaries (blockMesh and icoFoam) were not found on PATH, "
                "via HELLOBLUEGK_BLOCKMESH_CMD / HELLOBLUEGK_ICOFOAM_CMD, or in standard OpenFOAM directories."
            ),
            "openfoam_available": False,
            "blockmesh_executable": bm_exe,
            "icofoam_executable": ico_exe,
            "project_dir": wm_dir,
            "version": None,
        }

    env = _build_openfoam_env(wm_dir)
    detected_version: str | None = None
    for label, exe in (("blockMesh", bm_exe), ("icoFoam", ico_exe)):
        try:
            completed = subprocess.run(
                [exe, "-help"],
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "code": "OPENFOAM_TIMEOUT",
                "message": f"OpenFOAM {label} version check timed out.",
                "openfoam_available": False,
                "blockmesh_executable": bm_exe,
                "icofoam_executable": ico_exe,
                "project_dir": wm_dir,
                "version": None,
                "details": {"tool": label, "timeout_seconds": timeout_seconds},
            }
        except OSError as exc:
            return {
                "ok": False,
                "code": "OPENFOAM_EXECUTION_FAILED",
                "message": f"OpenFOAM {label} executable could not be launched.",
                "openfoam_available": False,
                "blockmesh_executable": bm_exe,
                "icofoam_executable": ico_exe,
                "project_dir": wm_dir,
                "version": None,
                "details": {"tool": label, "error": str(exc)},
            }

        combined = (completed.stdout or "") + "\n" + (completed.stderr or "")
        fatal = _fatal_error_lines(combined)
        if completed.returncode != 0 or fatal:
            return {
                "ok": False,
                "code": "OPENFOAM_EXECUTION_FAILED",
                "message": f"OpenFOAM {label} failed its help/version check.",
                "openfoam_available": False,
                "blockmesh_executable": bm_exe,
                "icofoam_executable": ico_exe,
                "project_dir": wm_dir,
                "version": None,
                "details": {
                    "tool": label,
                    "returncode": completed.returncode,
                    "fatal_errors": fatal,
                    "stderr": (completed.stderr or "").strip(),
                },
            }
        if detected_version is None:
            detected_version = extract_openfoam_version(combined)

    return {
        "ok": True,
        "code": "OPENFOAM_AVAILABLE",
        "message": "OpenFOAM (blockMesh and icoFoam) is available.",
        "openfoam_available": True,
        "blockmesh_executable": bm_exe,
        "icofoam_executable": ico_exe,
        "project_dir": wm_dir,
        "version": detected_version,
    }


def write_openfoam_smoke_case(case_dir: Path) -> Path:
    """Write a minimal 4x4x1 2D lid-driven cavity OpenFOAM case."""
    for sub in ("0", "constant", "system"):
        (case_dir / sub).mkdir(parents=True, exist_ok=True)

    (case_dir / "0" / "U").write_text(SMOKE_INITIAL_U, encoding="utf-8")
    (case_dir / "0" / "p").write_text(SMOKE_INITIAL_P, encoding="utf-8")
    (case_dir / "constant" / "transportProperties").write_text(
        SMOKE_TRANSPORT_PROPERTIES, encoding="utf-8"
    )
    (case_dir / "system" / "blockMeshDict").write_text(
        SMOKE_BLOCK_MESH_DICT, encoding="utf-8"
    )
    (case_dir / "system" / "controlDict").write_text(
        SMOKE_CONTROL_DICT, encoding="utf-8"
    )
    (case_dir / "system" / "fvSchemes").write_text(
        SMOKE_FV_SCHEMES, encoding="utf-8"
    )
    (case_dir / "system" / "fvSolution").write_text(
        SMOKE_FV_SOLUTION, encoding="utf-8"
    )
    foam_marker = case_dir / "case.foam"
    foam_marker.write_text("", encoding="utf-8")
    return foam_marker


def _numeric_time_dirs(case_dir: Path) -> list[str]:
    times: list[tuple[float, str]] = []
    for entry in case_dir.iterdir():
        if not entry.is_dir():
            continue
        try:
            value = float(entry.name)
        except ValueError:
            continue
        times.append((value, entry.name))
    times.sort(key=lambda item: item[0])
    return [name for _, name in times]


def run_openfoam_smoke(
    output_dir: str | Path | None = None,
    *,
    blockmesh_executable: str | None = None,
    icofoam_executable: str | None = None,
    project_dir: str | Path | None = None,
    timeout_seconds: float = DEFAULT_SOLVE_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Generate and solve the built-in minimal cavity case with blockMesh and icoFoam."""
    if _invalid_timeout(timeout_seconds):
        raise CadError(
            "INVALID_TIMEOUT",
            "OpenFOAM timeout must be positive.",
            {"timeout_seconds": timeout_seconds},
        )

    wm_dir = find_openfoam_project_dir(project_dir)
    bm_exe = find_openfoam_executable(
        "blockMesh",
        blockmesh_executable,
        env_var=BLOCKMESH_ENV,
        project_dir=wm_dir,
    )
    ico_exe = find_openfoam_executable(
        "icoFoam",
        icofoam_executable,
        env_var=ICOFOAM_ENV,
        project_dir=wm_dir,
    )
    if not bm_exe or not ico_exe:
        raise CadError(
            "OPENFOAM_NOT_FOUND",
            "OpenFOAM binaries (blockMesh and icoFoam) are required for openfoam-smoke.",
            {
                "blockmesh_executable": bm_exe,
                "icofoam_executable": ico_exe,
                "project_dir": wm_dir,
            },
        )

    directory = prepare_output_dir(output_dir)
    case_dir = directory / "cavity_smoke"
    if case_dir.exists():
        shutil.rmtree(case_dir)
    foam_file = write_openfoam_smoke_case(case_dir)
    env = _build_openfoam_env(wm_dir)

    bm_log_path = case_dir / "log.blockMesh"
    ico_log_path = case_dir / "log.icoFoam"

    # Step 1: blockMesh
    try:
        bm_completed = subprocess.run(
            [bm_exe, "-case", str(case_dir)],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise CadError(
            "OPENFOAM_TIMEOUT",
            "OpenFOAM blockMesh timed out.",
            {"timeout_seconds": timeout_seconds, "case_dir": str(case_dir)},
        ) from exc
    except OSError as exc:
        raise CadError(
            "OPENFOAM_EXECUTION_FAILED",
            "OpenFOAM blockMesh could not be launched.",
            {"executable": bm_exe, "error": str(exc)},
        ) from exc

    bm_output = (bm_completed.stdout or "") + "\n" + (bm_completed.stderr or "")
    bm_log_path.write_text(bm_output, encoding="utf-8")
    bm_fatal = _fatal_error_lines(bm_output)
    points_file = case_dir / "constant" / "polyMesh" / "points"
    if (
        bm_completed.returncode != 0
        or bm_fatal
        or not _has_end_marker(bm_output)
        or not points_file.is_file()
        or points_file.stat().st_size == 0
    ):
        raise CadError(
            "OPENFOAM_MESH_FAILED",
            "OpenFOAM blockMesh did not finish cleanly or produced no mesh.",
            {
                "returncode": bm_completed.returncode,
                "fatal_errors": bm_fatal,
                "has_end_marker": _has_end_marker(bm_output),
                "log_path": str(bm_log_path),
            },
        )

    cell_count, point_count = parse_blockmesh_stats(bm_output)

    # Step 2: icoFoam
    try:
        ico_completed = subprocess.run(
            [ico_exe, "-case", str(case_dir)],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise CadError(
            "OPENFOAM_TIMEOUT",
            "OpenFOAM icoFoam timed out.",
            {"timeout_seconds": timeout_seconds, "case_dir": str(case_dir)},
        ) from exc
    except OSError as exc:
        raise CadError(
            "OPENFOAM_EXECUTION_FAILED",
            "OpenFOAM icoFoam could not be launched.",
            {"executable": ico_exe, "error": str(exc)},
        ) from exc

    ico_output = (ico_completed.stdout or "") + "\n" + (ico_completed.stderr or "")
    ico_log_path.write_text(ico_output, encoding="utf-8")
    ico_fatal = _fatal_error_lines(ico_output)
    if (
        ico_completed.returncode != 0
        or ico_fatal
        or not _has_end_marker(ico_output)
    ):
        raise CadError(
            "OPENFOAM_SOLVE_FAILED",
            "OpenFOAM icoFoam did not finish cleanly.",
            {
                "returncode": ico_completed.returncode,
                "fatal_errors": ico_fatal,
                "has_end_marker": _has_end_marker(ico_output),
                "log_path": str(ico_log_path),
            },
        )

    time_dirs = _numeric_time_dirs(case_dir)
    nonzero_times = [t for t in time_dirs if float(t) > 0.0]
    if not nonzero_times:
        raise CadError(
            "OPENFOAM_OUTPUT_MISSING",
            "OpenFOAM icoFoam finished without writing any non-zero time directory.",
            {"case_dir": str(case_dir), "time_directories": time_dirs},
        )

    final_time = nonzero_times[-1]
    final_dir = case_dir / final_time
    required_fields = ("U", "p")
    missing_fields = [
        name
        for name in required_fields
        if not (final_dir / name).is_file() or (final_dir / name).stat().st_size == 0
    ]
    if missing_fields:
        raise CadError(
            "OPENFOAM_OUTPUT_MISSING",
            "OpenFOAM final time directory is missing expected field files.",
            {
                "final_time": final_time,
                "missing_fields": missing_fields,
                "case_dir": str(case_dir),
            },
        )

    final_fields = tuple(
        sorted(entry.name for entry in final_dir.iterdir() if entry.is_file())
    )
    version = extract_openfoam_version(ico_output) or extract_openfoam_version(bm_output)

    result = OpenFoamRunResult(
        case_dir=str(case_dir),
        foam_file=str(foam_file),
        blockmesh_executable=bm_exe,
        icofoam_executable=ico_exe,
        project_dir=wm_dir,
        version=version,
        cell_count=cell_count,
        point_count=point_count,
        time_directories=tuple(time_dirs),
        final_time=final_time,
        final_fields=final_fields,
        blockmesh_log=str(bm_log_path),
        solver_log=str(ico_log_path),
    )
    payload = result.to_dict()
    payload["note"] = "Minimal 4x4x1 cavity smoke check only. Benchmark validation is Phase 5."
    return payload


def run_openfoam_smoke_safe(
    output_dir: str | Path | None = None,
    *,
    blockmesh_executable: str | None = None,
    icofoam_executable: str | None = None,
    project_dir: str | Path | None = None,
    timeout_seconds: float = DEFAULT_SOLVE_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run run_openfoam_smoke and return a JSON-serializable dict, catching CadError."""
    try:
        return run_openfoam_smoke(
            output_dir,
            blockmesh_executable=blockmesh_executable,
            icofoam_executable=icofoam_executable,
            project_dir=project_dir,
            timeout_seconds=timeout_seconds,
        )
    except CadError as exc:
        return exc.to_dict()
