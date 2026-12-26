"""ParaView headless installation detection and mesh/case inspection helpers.

Phase 4 verifies ParaView (pvpython/pvbatch) installation and headless dataset
inspection without requiring an X11 display.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any

from .errors import CadError

DEFAULT_DETECT_TIMEOUT_SECONDS = 15.0
DEFAULT_INSPECT_TIMEOUT_SECONDS = 60.0
PVPYTHON_ENV = "HELLOBLUEGK_PVPYTHON_CMD"
PARAVIEW_ENV = "HELLOBLUEGK_PARAVIEW_CMD"
PVPYTHON_CANDIDATES = ("pvpython", "pvbatch")
PARAVIEW_CANDIDATES = ("paraview",)
SUPPORTED_EXTENSIONS = (".stl", ".foam", ".vtk", ".vtu", ".vtp")

_VERSION_PATTERN = re.compile(
    r"paraview\s+version\s+([0-9]+(?:\.[0-9]+)+[^\s]*)",
    re.IGNORECASE,
)
_JSON_MARKER = "HELLOBLUEGK_PARAVIEW_JSON:"

_INSPECT_SCRIPT = r"""
import json
import os
import sys
import paraview.simple as pvs

target = sys.argv[1] if len(sys.argv) > 1 else ""
if target == "__BUILTIN_BOX__":
    src = pvs.Box()
    reader_type = "Box"
else:
    ext = os.path.splitext(target)[1].lower()
    if ext == ".stl":
        src = pvs.STLReader(FileNames=[target])
        reader_type = "STLReader"
    elif ext == ".foam":
        src = pvs.OpenFOAMReader(FileName=target)
        reader_type = "OpenFOAMReader"
    else:
        src = pvs.OpenDataFile(target)
        reader_type = type(src).__name__ if src is not None else "Unknown"

if src is None:
    raise RuntimeError(f"ParaView could not open dataset: {target}")

timesteps = []
if hasattr(src, "TimestepValues") and src.TimestepValues:
    timesteps = [float(t) for t in src.TimestepValues]
    src.UpdatePipeline(time=timesteps[-1])
else:
    src.UpdatePipeline()

info = src.GetDataInformation()
bounds = [float(x) for x in info.GetBounds()]
cells = int(info.GetNumberOfCells())
points = int(info.GetNumberOfPoints())

fields = []
for array_container in (info.GetPointDataInformation(), info.GetCellDataInformation()):
    if array_container is None:
        continue
    for idx in range(array_container.GetNumberOfArrays()):
        arr = array_container.GetArrayInformation(idx)
        if arr is not None:
            name = arr.GetName()
            if name and name not in fields:
                fields.append(name)

ver = pvs.GetParaViewVersion()
version_str = f"{ver.major}.{ver.minor}" if hasattr(ver, "major") else ".".join(str(x) for x in ver)

payload = {
    "reader_type": reader_type,
    "version": version_str,
    "number_of_cells": cells,
    "number_of_points": points,
    "bounds": bounds,
    "field_names": sorted(fields),
    "timesteps": timesteps,
}
print("HELLOBLUEGK_PARAVIEW_JSON:" + json.dumps(payload))
"""


@dataclass(frozen=True)
class ParaViewInspectResult:
    input_path: str
    reader_type: str
    pvpython_executable: str
    version: str | None
    number_of_cells: int
    number_of_points: int
    bounds: tuple[float, float, float, float, float, float]
    field_names: tuple[str, ...]
    timesteps: tuple[float, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "code": "PARAVIEW_INSPECT_OK",
            "message": "ParaView inspected the dataset headlessly.",
            "input_path": self.input_path,
            "reader_type": self.reader_type,
            "pvpython_executable": self.pvpython_executable,
            "version": self.version,
            "number_of_cells": self.number_of_cells,
            "number_of_points": self.number_of_points,
            "bounds": list(self.bounds),
            "field_names": list(self.field_names),
            "timesteps": list(self.timesteps),
        }


def _invalid_timeout(timeout_seconds: float) -> bool:
    return not (timeout_seconds > 0) or math.isnan(timeout_seconds)


def _build_headless_env() -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    return env


def _find_binary(
    executable: str | None,
    env_var: str,
    candidates: tuple[str, ...],
) -> str | None:
    explicit = executable or os.environ.get(env_var)
    if explicit:
        candidate = Path(explicit).expanduser()
        if candidate.is_file():
            return str(candidate.resolve())
        return shutil.which(explicit)

    for name in candidates:
        resolved = shutil.which(name)
        if resolved:
            return resolved
    return None


def find_pvpython_executable(executable: str | None = None) -> str | None:
    """Locate pvpython or pvbatch."""
    return _find_binary(executable, PVPYTHON_ENV, PVPYTHON_CANDIDATES)


def find_paraview_executable(executable: str | None = None) -> str | None:
    """Locate the paraview binary if installed."""
    return _find_binary(executable, PARAVIEW_ENV, PARAVIEW_CANDIDATES)


def extract_paraview_version(text: str) -> str | None:
    """Extract the ParaView version string from --version output."""
    match = _VERSION_PATTERN.search(text or "")
    return match.group(1) if match else None


def detect_paraview(
    pvpython_executable: str | None = None,
    paraview_executable: str | None = None,
    *,
    timeout_seconds: float = DEFAULT_DETECT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Report whether headless ParaView scripting (pvpython/pvbatch) is available."""
    if _invalid_timeout(timeout_seconds):
        return CadError(
            "INVALID_TIMEOUT",
            "ParaView timeout must be positive.",
            {"timeout_seconds": timeout_seconds},
        ).to_dict()

    pv_py = find_pvpython_executable(pvpython_executable)
    pv_gui = find_paraview_executable(paraview_executable)
    if not pv_py:
        return {
            "ok": False,
            "code": "PARAVIEW_NOT_FOUND",
            "message": (
                "No ParaView Python executable (pvpython or pvbatch) was found on PATH "
                "or via HELLOBLUEGK_PVPYTHON_CMD."
            ),
            "paraview_available": False,
            "pvpython_executable": None,
            "paraview_executable": pv_gui,
            "version": None,
        }

    try:
        completed = subprocess.run(
            [pv_py, "--version"],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
            env=_build_headless_env(),
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "code": "PARAVIEW_TIMEOUT",
            "message": "ParaView version check timed out.",
            "paraview_available": False,
            "pvpython_executable": pv_py,
            "paraview_executable": pv_gui,
            "version": None,
            "details": {"timeout_seconds": timeout_seconds},
        }
    except OSError as exc:
        return {
            "ok": False,
            "code": "PARAVIEW_EXECUTION_FAILED",
            "message": "ParaView executable could not be launched.",
            "paraview_available": False,
            "pvpython_executable": pv_py,
            "paraview_executable": pv_gui,
            "version": None,
            "details": {"error": str(exc)},
        }

    combined = (completed.stdout or "") + "\n" + (completed.stderr or "")
    version = extract_paraview_version(combined)
    if completed.returncode != 0 or version is None:
        return {
            "ok": False,
            "code": "PARAVIEW_EXECUTION_FAILED",
            "message": "ParaView version check failed or did not report a version.",
            "paraview_available": False,
            "pvpython_executable": pv_py,
            "paraview_executable": pv_gui,
            "version": version,
            "details": {
                "returncode": completed.returncode,
                "stderr": (completed.stderr or "").strip(),
            },
        }

    return {
        "ok": True,
        "code": "PARAVIEW_AVAILABLE",
        "message": "ParaView headless Python runtime is available.",
        "paraview_available": True,
        "pvpython_executable": pv_py,
        "paraview_executable": pv_gui,
        "version": version,
    }


def _parse_marker_payload(stdout: str) -> dict[str, Any] | None:
    for line in (stdout or "").splitlines():
        if line.startswith(_JSON_MARKER):
            raw = line[len(_JSON_MARKER) :].strip()
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                return None
            if isinstance(parsed, dict):
                return parsed
    return None


def _run_paraview_script(
    target_arg: str,
    *,
    pvpython_executable: str | None = None,
    timeout_seconds: float = DEFAULT_INSPECT_TIMEOUT_SECONDS,
) -> tuple[str, dict[str, Any]]:
    if _invalid_timeout(timeout_seconds):
        raise CadError(
            "INVALID_TIMEOUT",
            "ParaView timeout must be positive.",
            {"timeout_seconds": timeout_seconds},
        )

    pv_py = find_pvpython_executable(pvpython_executable)
    if not pv_py:
        raise CadError(
            "PARAVIEW_NOT_FOUND",
            "ParaView Python executable (pvpython or pvbatch) is not installed.",
            {},
        )

    with tempfile.TemporaryDirectory(prefix="hellobluegk_pv_") as tmpdir:
        script_path = Path(tmpdir) / "inspect_dataset.py"
        script_path.write_text(_INSPECT_SCRIPT, encoding="utf-8")
        try:
            completed = subprocess.run(
                [pv_py, str(script_path), target_arg],
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
                env=_build_headless_env(),
            )
        except subprocess.TimeoutExpired as exc:
            raise CadError(
                "PARAVIEW_TIMEOUT",
                "ParaView headless inspection timed out.",
                {"timeout_seconds": timeout_seconds, "target": target_arg},
            ) from exc
        except OSError as exc:
            raise CadError(
                "PARAVIEW_EXECUTION_FAILED",
                "ParaView executable could not be launched.",
                {"executable": pv_py, "error": str(exc)},
            ) from exc

    if completed.returncode != 0:
        raise CadError(
            "PARAVIEW_EXECUTION_FAILED",
            "ParaView headless inspection exited with a non-zero status.",
            {
                "returncode": completed.returncode,
                "stderr": (completed.stderr or "").strip(),
                "stdout": (completed.stdout or "").strip(),
            },
        )

    payload = _parse_marker_payload(completed.stdout or "")
    if payload is None:
        raise CadError(
            "PARAVIEW_OUTPUT_INVALID",
            "ParaView headless inspection did not emit a valid JSON summary.",
            {
                "stdout": (completed.stdout or "").strip(),
                "stderr": (completed.stderr or "").strip(),
            },
        )
    return pv_py, payload


def _validate_inspect_payload(
    input_label: str, pv_py: str, payload: dict[str, Any]
) -> ParaViewInspectResult:
    cells = int(payload.get("number_of_cells", 0))
    points = int(payload.get("number_of_points", 0))
    raw_bounds = payload.get("bounds")
    if (
        not isinstance(raw_bounds, list)
        or len(raw_bounds) != 6
        or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in raw_bounds)
    ):
        raise CadError(
            "PARAVIEW_OUTPUT_INVALID",
            "ParaView returned invalid dataset bounds.",
            {"bounds": raw_bounds, "input_path": input_label},
        )
    if cells <= 0 or points <= 0:
        raise CadError(
            "PARAVIEW_EMPTY_DATASET",
            "ParaView opened the dataset but found no cells or points.",
            {
                "number_of_cells": cells,
                "number_of_points": points,
                "input_path": input_label,
            },
        )

    bounds = (
        float(raw_bounds[0]),
        float(raw_bounds[1]),
        float(raw_bounds[2]),
        float(raw_bounds[3]),
        float(raw_bounds[4]),
        float(raw_bounds[5]),
    )
    field_names = tuple(str(name) for name in (payload.get("field_names") or []))
    timesteps = tuple(float(t) for t in (payload.get("timesteps") or []))

    return ParaViewInspectResult(
        input_path=input_label,
        reader_type=str(payload.get("reader_type") or "Unknown"),
        pvpython_executable=pv_py,
        version=str(payload["version"]) if payload.get("version") else None,
        number_of_cells=cells,
        number_of_points=points,
        bounds=bounds,
        field_names=field_names,
        timesteps=timesteps,
    )


def inspect_with_paraview(
    input_path: str | Path,
    *,
    pvpython_executable: str | None = None,
    timeout_seconds: float = DEFAULT_INSPECT_TIMEOUT_SECONDS,
) -> ParaViewInspectResult:
    """Inspect an STL, OpenFOAM (.foam), or VTK dataset headlessly with ParaView."""
    source = Path(input_path).expanduser()
    if source.is_dir():
        foam_marker = source / "case.foam"
        if foam_marker.is_file():
            source = foam_marker
        else:
            raise CadError(
                "INPUT_NOT_FOUND",
                "Directory does not contain a case.foam file for ParaView inspection.",
                {"input_path": str(source)},
            )
    if not source.is_file():
        raise CadError(
            "INPUT_NOT_FOUND",
            "Dataset file for ParaView inspection does not exist.",
            {"input_path": str(source)},
        )

    ext = source.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise CadError(
            "UNSUPPORTED_FORMAT",
            "Unsupported dataset format for ParaView inspection.",
            {"input_path": str(source), "supported": list(SUPPORTED_EXTENSIONS)},
        )

    resolved = str(source.resolve())
    pv_py, payload = _run_paraview_script(
        resolved,
        pvpython_executable=pvpython_executable,
        timeout_seconds=timeout_seconds,
    )
    return _validate_inspect_payload(resolved, pv_py, payload)


def inspect_with_paraview_safe(
    input_path: str | Path,
    *,
    pvpython_executable: str | None = None,
    timeout_seconds: float = DEFAULT_INSPECT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run inspect_with_paraview and return a JSON-serializable dict, catching CadError."""
    try:
        return inspect_with_paraview(
            input_path,
            pvpython_executable=pvpython_executable,
            timeout_seconds=timeout_seconds,
        ).to_dict()
    except CadError as exc:
        return exc.to_dict()


def run_paraview_smoke(
    input_path: str | Path | None = None,
    *,
    pvpython_executable: str | None = None,
    timeout_seconds: float = DEFAULT_INSPECT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run a headless ParaView smoke check on an input dataset or built-in Box source."""
    if input_path is not None:
        result = inspect_with_paraview(
            input_path,
            pvpython_executable=pvpython_executable,
            timeout_seconds=timeout_seconds,
        )
    else:
        pv_py, payload = _run_paraview_script(
            "__BUILTIN_BOX__",
            pvpython_executable=pvpython_executable,
            timeout_seconds=timeout_seconds,
        )
        result = _validate_inspect_payload("__BUILTIN_BOX__", pv_py, payload)

    out = result.to_dict()
    out["code"] = "PARAVIEW_SMOKE_PASSED"
    out["message"] = "ParaView headless pipeline smoke check passed."
    return out


def run_paraview_smoke_safe(
    input_path: str | Path | None = None,
    *,
    pvpython_executable: str | None = None,
    timeout_seconds: float = DEFAULT_INSPECT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run run_paraview_smoke and return a JSON-serializable dict, catching CadError."""
    try:
        return run_paraview_smoke(
            input_path,
            pvpython_executable=pvpython_executable,
            timeout_seconds=timeout_seconds,
        )
    except CadError as exc:
        return exc.to_dict()
