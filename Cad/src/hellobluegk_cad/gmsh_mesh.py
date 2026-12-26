"""Optional Gmsh CLI detection and STEP/BREP/STL mesh generation."""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import CadError

GMSH_CMD_ENV = "HELLOBLUEGK_GMSH_CMD"
GMSH_CANDIDATES: tuple[str, ...] = ("gmsh",)
SUPPORTED_INPUT_FORMATS: frozenset[str] = frozenset({".step", ".stp", ".brep", ".stl"})
SUPPORTED_OUTPUT_FORMATS: frozenset[str] = frozenset({".msh", ".inp"})
DEFAULT_DETECT_TIMEOUT_SECONDS = 15.0
DEFAULT_MESH_TIMEOUT_SECONDS = 120.0

# Gmsh .msh 2.2 element type codes.
_MSH2_LINE_TYPES = frozenset({1, 8})
_MSH2_SURFACE_TYPES = frozenset({2, 3, 9, 10, 16})
_MSH2_VOLUME_TYPES = frozenset({4, 5, 6, 7, 11, 12, 13, 14, 17, 18, 19})

_QUALITY_LINE = re.compile(
    r"([0-9.]+)\s*<\s*quality\s*<\s*([0-9.]+)\s*:\s*(\d+)\s*elements"
)
_VERSION_LINE = re.compile(r"^\d+\.\d+")


@dataclass(frozen=True)
class GmshMeshResult:
    """Structured result for a Gmsh mesh generation run."""

    input_path: str
    output_path: str
    input_format: str
    output_format: str
    dimension: int
    mesh_kind: str
    node_count: int
    element_count: int
    line_element_count: int
    surface_element_count: int
    volume_element_count: int
    element_types: dict[str, int]
    output_bytes: int
    executable: str
    quality_histogram: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "code": "GMSH_MESH_OK",
            "input_path": self.input_path,
            "output_path": self.output_path,
            "input_format": self.input_format,
            "output_format": self.output_format,
            "dimension": self.dimension,
            "mesh_kind": self.mesh_kind,
            "node_count": self.node_count,
            "element_count": self.element_count,
            "line_element_count": self.line_element_count,
            "surface_element_count": self.surface_element_count,
            "volume_element_count": self.volume_element_count,
            "element_types": self.element_types,
            "output_bytes": self.output_bytes,
            "executable": self.executable,
            "quality_histogram": self.quality_histogram,
            "note": "Mesh generation only. This is not an FEA or CFD result.",
        }


def find_gmsh_executable(executable: str | None = None) -> str | None:
    """Locate the Gmsh CLI via explicit path, HELLOBLUEGK_GMSH_CMD, or PATH."""
    explicit = executable or os.environ.get(GMSH_CMD_ENV)
    if explicit:
        candidate = Path(explicit).expanduser()
        if candidate.is_file():
            return str(candidate.resolve())
        return shutil.which(explicit)

    for name in GMSH_CANDIDATES:
        resolved = shutil.which(name)
        if resolved:
            return resolved
    return None


def _invalid_timeout(timeout_seconds: float) -> bool:
    return not (timeout_seconds > 0) or math.isnan(timeout_seconds)


def detect_gmsh(
    executable: str | None = None,
    *,
    timeout_seconds: float = DEFAULT_DETECT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Report whether the Gmsh CLI is available and its reported version."""
    if _invalid_timeout(timeout_seconds):
        return CadError(
            "INVALID_TIMEOUT",
            "Gmsh timeout must be positive.",
            {"timeout_seconds": timeout_seconds},
        ).to_dict()

    exe = find_gmsh_executable(executable)
    if not exe:
        return {
            "ok": False,
            "code": "GMSH_NOT_FOUND",
            "message": "No Gmsh executable was found on PATH or via HELLOBLUEGK_GMSH_CMD.",
            "gmsh_available": False,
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
            "code": "GMSH_TIMEOUT",
            "message": "Gmsh version check timed out.",
            "gmsh_available": False,
            "executable": exe,
            "version": None,
            "details": {"timeout_seconds": timeout_seconds},
        }
    except OSError as exc:
        return {
            "ok": False,
            "code": "GMSH_EXECUTION_FAILED",
            "message": "Gmsh executable could not be launched.",
            "gmsh_available": False,
            "executable": exe,
            "version": None,
            "details": {"error": str(exc)},
        }

    raw_output = ((completed.stdout or "") + "\n" + (completed.stderr or "")).strip()
    version = None
    for line in raw_output.splitlines():
        if _VERSION_LINE.match(line.strip()):
            version = line.strip()
            break

    if completed.returncode != 0 or version is None:
        return {
            "ok": False,
            "code": "GMSH_EXECUTION_FAILED",
            "message": "Gmsh version check did not report a version.",
            "gmsh_available": False,
            "executable": exe,
            "version": None,
            "details": {
                "returncode": completed.returncode,
                "stderr": (completed.stderr or "").strip(),
            },
        }

    return {
        "ok": True,
        "code": "GMSH_AVAILABLE",
        "message": "Gmsh CLI is available.",
        "gmsh_available": True,
        "executable": exe,
        "version": version,
    }


def parse_msh2(text: str) -> dict[str, Any]:
    """Count nodes and elements in a Gmsh .msh 2.2 ASCII file."""
    lines = text.splitlines()
    node_count = 0
    type_counts: dict[int, int] = {}
    index = 0
    while index < len(lines):
        marker = lines[index].strip()
        if marker == "$Nodes" and index + 1 < len(lines):
            try:
                node_count = int(lines[index + 1].strip())
            except ValueError:
                node_count = 0
        elif marker == "$Elements" and index + 1 < len(lines):
            try:
                declared = int(lines[index + 1].strip())
            except ValueError:
                declared = 0
            for offset in range(declared):
                pos = index + 2 + offset
                if pos >= len(lines) or lines[pos].strip().startswith("$"):
                    break
                parts = lines[pos].split()
                if len(parts) < 2:
                    continue
                try:
                    element_type = int(parts[1])
                except ValueError:
                    continue
                type_counts[element_type] = type_counts.get(element_type, 0) + 1
        index += 1

    line_count = sum(c for t, c in type_counts.items() if t in _MSH2_LINE_TYPES)
    surface_count = sum(c for t, c in type_counts.items() if t in _MSH2_SURFACE_TYPES)
    volume_count = sum(c for t, c in type_counts.items() if t in _MSH2_VOLUME_TYPES)
    return {
        "node_count": node_count,
        "element_count": sum(type_counts.values()),
        "line_element_count": line_count,
        "surface_element_count": surface_count,
        "volume_element_count": volume_count,
        "element_types": {str(t): c for t, c in sorted(type_counts.items())},
    }


def parse_inp_mesh(text: str) -> dict[str, Any]:
    """Count nodes and elements in an Abaqus/CalculiX .inp mesh written by Gmsh."""
    node_count = 0
    type_counts: dict[str, int] = {}
    section: str | None = None
    current_type = "UNKNOWN"
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("**"):
            continue
        if line.startswith("*"):
            upper = line.upper()
            if upper == "*NODE" or upper.startswith("*NODE,"):
                section = "node"
            elif upper.startswith("*ELEMENT"):
                section = "element"
                current_type = "UNKNOWN"
                for item in line.split(",")[1:]:
                    key, _, value = item.partition("=")
                    if key.strip().upper() == "TYPE":
                        current_type = value.strip().upper()
            else:
                section = None
            continue
        if section == "node":
            node_count += 1
        elif section == "element":
            type_counts[current_type] = type_counts.get(current_type, 0) + 1

    line_count = sum(c for t, c in type_counts.items() if t.startswith(("T3D", "B3")))
    surface_count = sum(
        c
        for t, c in type_counts.items()
        if t.startswith(("CPS", "CPE", "S", "M3D", "STRI"))
    )
    volume_count = sum(c for t, c in type_counts.items() if t.startswith("C3D"))
    return {
        "node_count": node_count,
        "element_count": sum(type_counts.values()),
        "line_element_count": line_count,
        "surface_element_count": surface_count,
        "volume_element_count": volume_count,
        "element_types": dict(sorted(type_counts.items())),
    }


def parse_quality_histogram(log_text: str) -> list[dict[str, Any]]:
    """Return the last Gmsh mesh quality histogram printed in the log, if any."""
    histograms: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    previous_low: float | None = None
    for match in _QUALITY_LINE.finditer(log_text or ""):
        low = float(match.group(1))
        if previous_low is not None and low <= previous_low and current:
            histograms.append(current)
            current = []
        current.append(
            {
                "quality_min": low,
                "quality_max": float(match.group(2)),
                "elements": int(match.group(3)),
            }
        )
        previous_low = low
    if current:
        histograms.append(current)
    return histograms[-1] if histograms else []


def _mesh_kind(stats: dict[str, Any]) -> str:
    if stats["volume_element_count"] > 0:
        return "volume"
    if stats["surface_element_count"] > 0:
        return "surface"
    if stats["element_count"] > 0:
        return "curve"
    return "empty"


def generate_mesh(
    input_path: str | Path,
    output_path: str | Path,
    *,
    dimension: int | None = None,
    mesh_size_max: float | None = None,
    executable: str | None = None,
    timeout_seconds: float = DEFAULT_MESH_TIMEOUT_SECONDS,
) -> GmshMeshResult:
    """Mesh a STEP, BREP, or STL file with the Gmsh CLI into .msh (2.2) or .inp."""
    if _invalid_timeout(timeout_seconds):
        raise CadError(
            "INVALID_TIMEOUT",
            "Gmsh mesh timeout must be positive.",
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
    if in_ext not in SUPPORTED_INPUT_FORMATS or out_ext not in SUPPORTED_OUTPUT_FORMATS:
        raise CadError(
            "UNSUPPORTED_FORMAT",
            "Gmsh meshing supports STEP (.step/.stp), BREP (.brep), or STL (.stl) input "
            "and .msh or .inp output.",
            {
                "input_format": in_ext,
                "output_format": out_ext,
                "supported_input_formats": sorted(SUPPORTED_INPUT_FORMATS),
                "supported_output_formats": sorted(SUPPORTED_OUTPUT_FORMATS),
            },
        )

    if dimension is None:
        dimension = 2 if in_ext == ".stl" else 3
    if dimension not in (2, 3):
        raise CadError(
            "INVALID_MESH_DIMENSION",
            "Mesh dimension must be 2 (surface) or 3 (volume).",
            {"dimension": dimension},
        )
    if mesh_size_max is not None and not (mesh_size_max > 0):
        raise CadError(
            "INVALID_MESH_SIZE",
            "Maximum mesh element size must be positive.",
            {"mesh_size_max": mesh_size_max},
        )

    exe = find_gmsh_executable(executable)
    if not exe:
        raise CadError(
            "GMSH_NOT_FOUND",
            "No Gmsh executable was found on PATH or via HELLOBLUEGK_GMSH_CMD.",
            {"candidates": list(GMSH_CANDIDATES)},
        )

    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            if dst.is_dir():
                raise CadError(
                    "OUTPUT_PATH_INVALID",
                    "Gmsh output path is a directory, not a file.",
                    {"output_path": str(dst)},
                )
            dst.unlink()
    except OSError as exc:
        raise CadError(
            "OUTPUT_DIR_UNWRITABLE",
            "Could not prepare the Gmsh output path.",
            {"output_path": str(dst), "error": str(exc)},
        ) from exc

    command = [
        exe,
        str(src.resolve()),
        f"-{dimension}",
        "-format",
        "msh2" if out_ext == ".msh" else "inp",
    ]
    command += ["-o", str(dst.resolve())]
    if mesh_size_max is not None:
        command += ["-clmax", repr(float(mesh_size_max))]

    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CadError(
            "GMSH_TIMEOUT",
            "Gmsh mesh generation timed out.",
            {
                "executable": exe,
                "timeout_seconds": timeout_seconds,
                "input_path": str(src),
            },
        ) from exc
    except OSError as exc:
        raise CadError(
            "GMSH_EXECUTION_FAILED",
            "Gmsh process could not be started.",
            {"executable": exe, "error": str(exc)},
        ) from exc

    log_text = (completed.stdout or "") + "\n" + (completed.stderr or "")
    if completed.returncode != 0:
        raise CadError(
            "GMSH_EXECUTION_FAILED",
            "Gmsh mesh generation failed.",
            {
                "executable": exe,
                "returncode": completed.returncode,
                "stderr": (completed.stderr or "").strip()[-2000:],
                "stdout": (completed.stdout or "").strip()[-2000:],
            },
        )

    if not dst.is_file() or dst.stat().st_size <= 0:
        raise CadError(
            "GMSH_OUTPUT_MISSING",
            "Gmsh exited cleanly but produced no mesh file.",
            {"executable": exe, "output_path": str(dst)},
        )

    text = dst.read_text(encoding="utf-8", errors="replace")
    stats = parse_msh2(text) if out_ext == ".msh" else parse_inp_mesh(text)
    kind = _mesh_kind(stats)
    if stats["node_count"] <= 0 or stats["element_count"] <= 0:
        raise CadError(
            "GMSH_MESH_EMPTY",
            "Gmsh produced a mesh with no nodes or elements.",
            {
                "output_path": str(dst),
                "node_count": stats["node_count"],
                "element_count": stats["element_count"],
            },
        )
    if dimension == 3 and stats["volume_element_count"] <= 0:
        raise CadError(
            "GMSH_VOLUME_MESH_MISSING",
            "A 3D mesh was requested, but the output contains no volume elements.",
            {"input_path": str(src), "output_path": str(dst), "mesh_kind": kind},
        )

    return GmshMeshResult(
        input_path=str(src.resolve()),
        output_path=str(dst.resolve()),
        input_format=in_ext,
        output_format=out_ext,
        dimension=dimension,
        mesh_kind=kind,
        node_count=stats["node_count"],
        element_count=stats["element_count"],
        line_element_count=stats["line_element_count"],
        surface_element_count=stats["surface_element_count"],
        volume_element_count=stats["volume_element_count"],
        element_types=stats["element_types"],
        output_bytes=dst.stat().st_size,
        executable=exe,
        quality_histogram=parse_quality_histogram(log_text),
    )


def generate_mesh_safe(
    input_path: str | Path,
    output_path: str | Path,
    *,
    dimension: int | None = None,
    mesh_size_max: float | None = None,
    executable: str | None = None,
    timeout_seconds: float = DEFAULT_MESH_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run generate_mesh and return a JSON-serializable dict, catching CadError."""
    try:
        return generate_mesh(
            input_path,
            output_path,
            dimension=dimension,
            mesh_size_max=mesh_size_max,
            executable=executable,
            timeout_seconds=timeout_seconds,
        ).to_dict()
    except CadError as exc:
        return exc.to_dict()
