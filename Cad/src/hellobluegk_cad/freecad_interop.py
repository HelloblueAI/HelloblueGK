"""Optional headless FreeCAD CLI detection and STEP/STL/FCStd interoperability."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import CadError

FREECAD_CMD_ENV = "HELLOBLUEGK_FREECAD_CMD"
FREECAD_CANDIDATES: tuple[str, ...] = ("freecadcmd", "FreeCADCmd", "freecad", "FreeCAD")
SUPPORTED_FORMATS: frozenset[str] = frozenset({".step", ".stp", ".stl", ".fcstd"})
DEFAULT_DETECT_TIMEOUT_SECONDS = 15.0
DEFAULT_CONVERT_TIMEOUT_SECONDS = 60.0

# Static headless conversion script. Input/output paths are passed via environment
# variables rather than string interpolation to avoid path-escaping or injection issues.
_HEADLESS_CONVERT_SCRIPT = """import json
import os
import sys
from pathlib import Path

import FreeCAD
import Mesh
import Part

in_path = Path(os.environ["HELLOBLUEGK_FC_INPUT"])
out_path = Path(os.environ["HELLOBLUEGK_FC_OUTPUT"])
result_path = Path(os.environ["HELLOBLUEGK_FC_RESULT"])

in_ext = in_path.suffix.lower()
out_ext = out_path.suffix.lower()

doc = FreeCAD.newDocument("HelloblueGKInterop")
meta = {"input_format": in_ext, "output_format": out_ext}

if in_ext in (".step", ".stp"):
    shape = Part.Shape()
    shape.read(str(in_path))
    if shape.isNull():
        raise RuntimeError("FreeCAD loaded a null shape from STEP.")
    obj = doc.addObject("Part::Feature", "ImportedShape")
    obj.Shape = shape
    doc.recompute()
    bbox = shape.BoundBox
    meta["solid_volume_mm3"] = float(shape.Volume)
    meta["bounding_box_mm"] = {
        "x_mm": float(bbox.XLength),
        "y_mm": float(bbox.YLength),
        "z_mm": float(bbox.ZLength),
    }
    if out_ext in (".step", ".stp"):
        shape.exportStep(str(out_path))
    elif out_ext == ".stl":
        Mesh.export([obj], str(out_path))
    elif out_ext == ".fcstd":
        doc.saveAs(str(out_path))
    else:
        raise RuntimeError(f"Unsupported output extension: {out_ext}")
elif in_ext == ".stl":
    mesh_obj = doc.addObject("Mesh::Feature", "ImportedMesh")
    mesh_obj.Mesh = Mesh.Mesh(str(in_path))
    doc.recompute()
    if out_ext == ".stl":
        mesh_obj.Mesh.write(str(out_path))
    elif out_ext == ".fcstd":
        doc.saveAs(str(out_path))
    elif out_ext in (".step", ".stp"):
        shape = Part.Shape()
        shape.makeShapeFromMesh(mesh_obj.Mesh.Topology, 0.1)
        shape.exportStep(str(out_path))
    else:
        raise RuntimeError(f"Unsupported output extension: {out_ext}")
elif in_ext == ".fcstd":
    FreeCAD.closeDocument(doc.Name)
    doc = FreeCAD.openDocument(str(in_path))
    objs = [o for o in doc.Objects if hasattr(o, "Shape") or hasattr(o, "Mesh")]
    if not objs:
        raise RuntimeError("FCStd document contains no exportable shapes or meshes.")
    if out_ext == ".fcstd":
        doc.saveAs(str(out_path))
    elif out_ext == ".stl":
        Mesh.export(objs, str(out_path))
    elif out_ext in (".step", ".stp"):
        part_objs = [o for o in objs if hasattr(o, "Shape")]
        if not part_objs:
            raise RuntimeError("FCStd document has no Part shapes for STEP export.")
        Part.export(part_objs, str(out_path))
    else:
        raise RuntimeError(f"Unsupported output extension: {out_ext}")
else:
    raise RuntimeError(f"Unsupported input extension: {in_ext}")

FreeCAD.closeDocument(doc.Name)
result_path.write_text(json.dumps(meta), encoding="utf-8")
"""


@dataclass(frozen=True)
class FreeCadConversionResult:
    """Structured result for a headless FreeCAD file conversion."""

    input_path: str
    output_path: str
    input_format: str
    output_format: str
    output_bytes: int
    executable: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "code": "FREECAD_CONVERSION_OK",
            "input_path": self.input_path,
            "output_path": self.output_path,
            "input_format": self.input_format,
            "output_format": self.output_format,
            "output_bytes": self.output_bytes,
            "executable": self.executable,
            "metadata": self.metadata,
        }


def find_freecad_executable(executable: str | None = None) -> str | None:
    """Locate a FreeCAD CLI binary via explicit path, env var, or PATH."""
    explicit = executable or os.environ.get(FREECAD_CMD_ENV)
    if explicit:
        candidate = Path(explicit).expanduser()
        if candidate.is_file():
            return str(candidate.resolve())
        resolved = shutil.which(explicit)
        if resolved:
            return resolved
        return None

    for name in FREECAD_CANDIDATES:
        resolved = shutil.which(name)
        if resolved:
            return resolved
    return None


def detect_freecad(
    executable: str | None = None,
    *,
    timeout_seconds: float = DEFAULT_DETECT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Report whether a FreeCAD CLI binary is available and its reported version."""
    if timeout_seconds <= 0:
        return CadError(
            "INVALID_TIMEOUT",
            "FreeCAD timeout must be positive.",
            {"timeout_seconds": timeout_seconds},
        ).to_dict()

    exe = find_freecad_executable(executable)
    if not exe:
        return {
            "ok": False,
            "code": "FREECAD_NOT_FOUND",
            "message": "No FreeCAD CLI executable was found on PATH or via HELLOBLUEGK_FREECAD_CMD.",
            "freecad_available": False,
            "executable": None,
            "version": None,
        }

    try:
        completed = subprocess.run(
            [exe, "--version"],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "code": "FREECAD_TIMEOUT",
            "message": "FreeCAD version check timed out.",
            "freecad_available": False,
            "executable": exe,
            "version": None,
            "details": {"timeout_seconds": timeout_seconds},
        }
    except OSError as exc:
        return {
            "ok": False,
            "code": "FREECAD_EXECUTION_FAILED",
            "message": "FreeCAD executable could not be launched.",
            "freecad_available": False,
            "executable": exe,
            "version": None,
            "details": {"error": str(exc)},
        }

    if completed.returncode != 0:
        return {
            "ok": False,
            "code": "FREECAD_EXECUTION_FAILED",
            "message": "FreeCAD version check exited with a non-zero status.",
            "freecad_available": False,
            "executable": exe,
            "version": None,
            "details": {
                "returncode": completed.returncode,
                "stderr": completed.stderr.strip(),
            },
        }

    raw_output = (completed.stdout or completed.stderr).strip()
    version_line = raw_output.splitlines()[0].strip() if raw_output else None
    return {
        "ok": True,
        "code": "FREECAD_AVAILABLE",
        "message": "FreeCAD CLI is available.",
        "freecad_available": True,
        "executable": exe,
        "version": version_line,
    }


def convert_with_freecad(
    input_path: str | Path,
    output_path: str | Path,
    *,
    executable: str | None = None,
    timeout_seconds: float = DEFAULT_CONVERT_TIMEOUT_SECONDS,
) -> FreeCadConversionResult:
    """Convert STEP/STL/FCStd files using a headless FreeCAD CLI subprocess."""
    if timeout_seconds <= 0:
        raise CadError(
            "INVALID_TIMEOUT",
            "FreeCAD conversion timeout must be positive.",
            {"timeout_seconds": timeout_seconds},
        )

    src = Path(input_path).expanduser()
    dst = Path(output_path).expanduser()

    if not src.exists():
        raise CadError(
            "INPUT_NOT_FOUND",
            "Input CAD file does not exist.",
            {"input_path": str(src)},
        )
    if src.is_dir():
        raise CadError(
            "INPUT_IS_DIRECTORY",
            "Input CAD path is a directory, not a file.",
            {"input_path": str(src)},
        )

    in_ext = src.suffix.lower()
    out_ext = dst.suffix.lower()
    if in_ext not in SUPPORTED_FORMATS or out_ext not in SUPPORTED_FORMATS:
        raise CadError(
            "UNSUPPORTED_FORMAT",
            "FreeCAD interop supports only STEP (.step/.stp), STL (.stl), and FCStd (.fcstd).",
            {
                "input_format": in_ext,
                "output_format": out_ext,
                "supported_formats": sorted(SUPPORTED_FORMATS),
            },
        )

    exe = find_freecad_executable(executable)
    if not exe:
        raise CadError(
            "FREECAD_NOT_FOUND",
            "No FreeCAD CLI executable was found on PATH or via HELLOBLUEGK_FREECAD_CMD.",
            {"candidates": list(FREECAD_CANDIDATES)},
        )

    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CadError(
            "OUTPUT_DIR_UNWRITABLE",
            "Could not create output directory for FreeCAD conversion.",
            {"output_dir": str(dst.parent), "error": str(exc)},
        ) from exc

    with tempfile.TemporaryDirectory(prefix="hellobluegk-freecad-") as tmp_dir:
        tmp = Path(tmp_dir)
        script_path = tmp / "convert.py"
        result_path = tmp / "result.json"
        script_path.write_text(_HEADLESS_CONVERT_SCRIPT, encoding="utf-8")

        env = os.environ.copy()
        env["HELLOBLUEGK_FC_INPUT"] = str(src.resolve())
        env["HELLOBLUEGK_FC_OUTPUT"] = str(dst.resolve())
        env["HELLOBLUEGK_FC_RESULT"] = str(result_path)

        try:
            completed = subprocess.run(
                [exe, str(script_path)],
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise CadError(
                "FREECAD_TIMEOUT",
                "Headless FreeCAD conversion timed out.",
                {
                    "executable": exe,
                    "timeout_seconds": timeout_seconds,
                    "input_path": str(src),
                    "output_path": str(dst),
                },
            ) from exc
        except OSError as exc:
            raise CadError(
                "FREECAD_EXECUTION_FAILED",
                "Headless FreeCAD process could not be started.",
                {"executable": exe, "error": str(exc)},
            ) from exc

        if completed.returncode != 0:
            raise CadError(
                "FREECAD_EXECUTION_FAILED",
                "Headless FreeCAD conversion failed.",
                {
                    "executable": exe,
                    "returncode": completed.returncode,
                    "stderr": completed.stderr.strip(),
                    "stdout": completed.stdout.strip(),
                },
            )

        if not dst.is_file() or dst.stat().st_size <= 0:
            raise CadError(
                "FREECAD_OUTPUT_MISSING",
                "FreeCAD exited cleanly but produced no output file.",
                {"executable": exe, "output_path": str(dst)},
            )

        metadata: dict[str, Any] = {}
        if result_path.is_file():
            try:
                loaded = json.loads(result_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    metadata = loaded
            except (OSError, json.JSONDecodeError):
                metadata = {}

    return FreeCadConversionResult(
        input_path=str(src.resolve()),
        output_path=str(dst.resolve()),
        input_format=in_ext,
        output_format=out_ext,
        output_bytes=dst.stat().st_size,
        executable=exe,
        metadata=metadata,
    )


def convert_with_freecad_safe(
    input_path: str | Path,
    output_path: str | Path,
    *,
    executable: str | None = None,
    timeout_seconds: float = DEFAULT_CONVERT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run convert_with_freecad and return a JSON-serializable dict, catching CadError."""
    try:
        return convert_with_freecad(
            input_path,
            output_path,
            executable=executable,
            timeout_seconds=timeout_seconds,
        ).to_dict()
    except CadError as exc:
        return exc.to_dict()
