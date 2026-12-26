"""STL mesh parsing and geometric/topological validation (pure stdlib)."""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import CadError

DEFAULT_BBOX_TOLERANCE_MM = 0.05
DEFAULT_VOLUME_TOLERANCE_MM3 = 1.0
DEFAULT_VERTEX_MERGE_TOLERANCE_MM = 1e-6
DEGENERATE_AREA_EPS_MM2 = 1e-12

Vec3 = tuple[float, float, float]
Triangle = tuple[Vec3, Vec3, Vec3]


@dataclass(frozen=True)
class MeshValidationResult:
    """Structured result for STL mesh geometry and topology validation."""

    path: str
    format: str
    passed: bool
    triangle_count: int
    bounding_box_min_mm: dict[str, float]
    bounding_box_max_mm: dict[str, float]
    bounding_box_extents_mm: dict[str, float]
    surface_area_mm2: float
    signed_volume_mm3: float
    degenerate_triangle_count: int
    boundary_edge_count: int
    non_manifold_edge_count: int
    inconsistent_winding_edge_count: int
    watertight: bool
    manifold: bool
    outward_normals_consistent: bool
    failure_codes: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    expected_bbox_mm: dict[str, float] | None = None
    expected_volume_mm3: float | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": self.passed,
            "code": "MESH_VALIDATION_PASSED" if self.passed else "MESH_VALIDATION_FAILED",
            "passed": self.passed,
            "path": self.path,
            "format": self.format,
            "triangle_count": self.triangle_count,
            "bounding_box_min_mm": self.bounding_box_min_mm,
            "bounding_box_max_mm": self.bounding_box_max_mm,
            "bounding_box_extents_mm": self.bounding_box_extents_mm,
            "surface_area_mm2": self.surface_area_mm2,
            "signed_volume_mm3": self.signed_volume_mm3,
            "degenerate_triangle_count": self.degenerate_triangle_count,
            "boundary_edge_count": self.boundary_edge_count,
            "non_manifold_edge_count": self.non_manifold_edge_count,
            "inconsistent_winding_edge_count": self.inconsistent_winding_edge_count,
            "watertight": self.watertight,
            "manifold": self.manifold,
            "outward_normals_consistent": self.outward_normals_consistent,
            "failure_codes": list(self.failure_codes),
            "failures": list(self.failures),
        }
        if self.expected_bbox_mm is not None:
            payload["expected_bbox_mm"] = self.expected_bbox_mm
        if self.expected_volume_mm3 is not None:
            payload["expected_volume_mm3"] = self.expected_volume_mm3
        return payload


def _check_finite_vertex(vertex: Vec3, path: Path, triangle_index: int) -> None:
    if not all(math.isfinite(coord) for coord in vertex):
        raise CadError(
            "MESH_NON_FINITE_COORDINATE",
            "STL mesh contains a NaN or infinite vertex coordinate.",
            {
                "path": str(path),
                "triangle_index": triangle_index,
                "vertex": [str(coord) for coord in vertex],
            },
        )


def _parse_binary_stl(data: bytes, path: Path) -> list[Triangle]:
    if len(data) < 84:
        raise CadError(
            "MESH_TRUNCATED_BINARY",
            "Binary STL file is shorter than the 84-byte header.",
            {"path": str(path), "actual_bytes": len(data), "min_bytes": 84},
        )
    (tri_count,) = struct.unpack_from("<I", data, 80)
    expected_bytes = 84 + tri_count * 50
    if len(data) != expected_bytes:
        raise CadError(
            "MESH_TRUNCATED_BINARY",
            "Binary STL file size does not match its declared triangle count.",
            {
                "path": str(path),
                "declared_triangles": tri_count,
                "expected_bytes": expected_bytes,
                "actual_bytes": len(data),
            },
        )
    triangles: list[Triangle] = []
    offset = 84
    for idx in range(tri_count):
        vals = struct.unpack_from("<12fH", data, offset)
        offset += 50
        v0: Vec3 = (vals[3], vals[4], vals[5])
        v1: Vec3 = (vals[6], vals[7], vals[8])
        v2: Vec3 = (vals[9], vals[10], vals[11])
        _check_finite_vertex(v0, path, idx)
        _check_finite_vertex(v1, path, idx)
        _check_finite_vertex(v2, path, idx)
        triangles.append((v0, v1, v2))
    return triangles


def _parse_ascii_stl(text: str, path: Path) -> list[Triangle]:
    triangles: list[Triangle] = []
    in_solid = False
    saw_endsolid = False
    in_facet = False
    in_loop = False
    current_vertices: list[Vec3] = []

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        lower = line.lower()
        tokens = line.split()
        keyword = tokens[0].lower()

        if keyword == "solid" and not in_solid:
            in_solid = True
            continue
        if keyword == "endsolid":
            if not in_solid or in_facet or in_loop:
                raise CadError(
                    "MESH_MALFORMED_ASCII",
                    "Unexpected endsolid in ASCII STL.",
                    {"path": str(path), "line": line_no},
                )
            saw_endsolid = True
            in_solid = False
            continue
        if not in_solid:
            raise CadError(
                "MESH_MALFORMED_ASCII",
                "ASCII STL content found outside solid/endsolid block.",
                {"path": str(path), "line": line_no},
            )
        if keyword == "facet":
            if in_facet or len(tokens) < 2 or tokens[1].lower() != "normal":
                raise CadError(
                    "MESH_MALFORMED_ASCII",
                    "Malformed facet declaration in ASCII STL.",
                    {"path": str(path), "line": line_no},
                )
            in_facet = True
            current_vertices = []
            continue
        if lower == "outer loop":
            if not in_facet or in_loop:
                raise CadError(
                    "MESH_MALFORMED_ASCII",
                    "Unexpected outer loop in ASCII STL.",
                    {"path": str(path), "line": line_no},
                )
            in_loop = True
            continue
        if keyword == "vertex":
            if not in_loop or len(tokens) != 4:
                raise CadError(
                    "MESH_MALFORMED_ASCII",
                    "Malformed vertex declaration in ASCII STL.",
                    {"path": str(path), "line": line_no},
                )
            try:
                vertex: Vec3 = (float(tokens[1]), float(tokens[2]), float(tokens[3]))
            except ValueError as exc:
                raise CadError(
                    "MESH_MALFORMED_ASCII",
                    "Vertex coordinate is not a valid float in ASCII STL.",
                    {"path": str(path), "line": line_no, "error": str(exc)},
                ) from exc
            _check_finite_vertex(vertex, path, len(triangles))
            current_vertices.append(vertex)
            continue
        if keyword == "endloop":
            if not in_loop or len(current_vertices) != 3:
                raise CadError(
                    "MESH_MALFORMED_ASCII",
                    "Malformed endloop or wrong vertex count in ASCII STL.",
                    {
                        "path": str(path),
                        "line": line_no,
                        "vertex_count": len(current_vertices),
                    },
                )
            in_loop = False
            continue
        if keyword == "endfacet":
            if not in_facet or in_loop or len(current_vertices) != 3:
                raise CadError(
                    "MESH_MALFORMED_ASCII",
                    "Malformed endfacet in ASCII STL.",
                    {"path": str(path), "line": line_no},
                )
            triangles.append(
                (current_vertices[0], current_vertices[1], current_vertices[2])
            )
            in_facet = False
            current_vertices = []
            continue
        raise CadError(
            "MESH_MALFORMED_ASCII",
            "Unrecognized directive in ASCII STL.",
            {"path": str(path), "line": line_no, "token": tokens[0]},
        )

    if not saw_endsolid or in_solid or in_facet or in_loop:
        raise CadError(
            "MESH_MALFORMED_ASCII",
            "Incomplete ASCII STL file (missing endsolid or unclosed facet).",
            {"path": str(path)},
        )
    return triangles


def _load_stl_triangles(path: Path) -> tuple[str, list[Triangle]]:
    if not path.exists():
        raise CadError(
            "MESH_FILE_NOT_FOUND",
            "STL mesh file does not exist.",
            {"path": str(path)},
        )
    if path.is_dir():
        raise CadError(
            "MESH_PATH_IS_DIRECTORY",
            "STL mesh path is a directory, not a file.",
            {"path": str(path)},
        )

    try:
        data = path.read_bytes()
    except OSError as exc:
        raise CadError(
            "MESH_READ_FAILED",
            "STL mesh file could not be read.",
            {"path": str(path), "error": str(exc)},
        ) from exc

    if not data:
        raise CadError(
            "MESH_FILE_EMPTY",
            "STL mesh file is empty.",
            {"path": str(path)},
        )

    # Check exact binary STL length first (binary headers sometimes begin with "solid").
    if len(data) >= 84:
        (tri_count,) = struct.unpack_from("<I", data, 80)
        if 84 + tri_count * 50 == len(data):
            return "binary", _parse_binary_stl(data, path)

    # Otherwise try ASCII if it looks like text starting with "solid".
    stripped = data.lstrip()
    if stripped[:5].lower() == b"solid":
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CadError(
                "MESH_MALFORMED_ASCII",
                "ASCII STL file is not valid UTF-8 text.",
                {"path": str(path), "error": str(exc)},
            ) from exc
        return "ascii", _parse_ascii_stl(text, path)

    # Fall back to binary parser to produce a structured truncation error.
    return "binary", _parse_binary_stl(data, path)


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _quantize(v: Vec3, tol: float) -> tuple[int, int, int]:
    return (round(v[0] / tol), round(v[1] / tol), round(v[2] / tol))


def validate_stl_mesh(
    stl_path: str | Path,
    *,
    expected_bbox_mm: tuple[float, float, float] | None = None,
    bbox_tolerance_mm: float = DEFAULT_BBOX_TOLERANCE_MM,
    expected_volume_mm3: float | None = None,
    volume_tolerance_mm3: float = DEFAULT_VOLUME_TOLERANCE_MM3,
    vertex_merge_tolerance_mm: float = DEFAULT_VERTEX_MERGE_TOLERANCE_MM,
) -> MeshValidationResult:
    """Parse and validate an STL mesh (binary or ASCII) for geometry and topology."""
    if bbox_tolerance_mm < 0 or volume_tolerance_mm3 < 0 or vertex_merge_tolerance_mm <= 0:
        raise CadError(
            "INVALID_TOLERANCE",
            "Mesh validation tolerances must be valid positive/non-negative numbers.",
            {
                "bbox_tolerance_mm": bbox_tolerance_mm,
                "volume_tolerance_mm3": volume_tolerance_mm3,
                "vertex_merge_tolerance_mm": vertex_merge_tolerance_mm,
            },
        )

    path = Path(stl_path)
    stl_format, triangles = _load_stl_triangles(path)
    if not triangles:
        raise CadError(
            "MESH_EMPTY_TRIANGLES",
            "STL mesh contains zero triangles.",
            {"path": str(path), "format": stl_format},
        )

    min_x = min_y = min_z = math.inf
    max_x = max_y = max_z = -math.inf
    surface_area = 0.0
    signed_volume = 0.0
    degenerate_count = 0

    # Track undirected edge incidence and directed traversals for winding consistency.
    undirected_counts: dict[tuple[tuple[int, int, int], tuple[int, int, int]], int] = {}
    directed_counts: dict[tuple[tuple[int, int, int], tuple[int, int, int]], int] = {}

    for v0, v1, v2 in triangles:
        for vx, vy, vz in (v0, v1, v2):
            if vx < min_x:
                min_x = vx
            if vy < min_y:
                min_y = vy
            if vz < min_z:
                min_z = vz
            if vx > max_x:
                max_x = vx
            if vy > max_y:
                max_y = vy
            if vz > max_z:
                max_z = vz

        cross_edges = _cross(_sub(v1, v0), _sub(v2, v0))
        area = 0.5 * math.sqrt(_dot(cross_edges, cross_edges))
        if area <= DEGENERATE_AREA_EPS_MM2:
            degenerate_count += 1
        surface_area += area
        signed_volume += _dot(v0, _cross(v1, v2)) / 6.0

        q0 = _quantize(v0, vertex_merge_tolerance_mm)
        q1 = _quantize(v1, vertex_merge_tolerance_mm)
        q2 = _quantize(v2, vertex_merge_tolerance_mm)
        for a, b in ((q0, q1), (q1, q2), (q2, q0)):
            if a == b:
                continue
            undirected = (a, b) if a < b else (b, a)
            undirected_counts[undirected] = undirected_counts.get(undirected, 0) + 1
            directed_counts[(a, b)] = directed_counts.get((a, b), 0) + 1

    boundary_edges = 0
    non_manifold_edges = 0
    inconsistent_winding_edges = 0

    for (a, b), count in undirected_counts.items():
        if count == 1:
            boundary_edges += 1
        elif count > 2:
            non_manifold_edges += 1
        elif count == 2:
            fwd = directed_counts.get((a, b), 0)
            rev = directed_counts.get((b, a), 0)
            if fwd != 1 or rev != 1:
                inconsistent_winding_edges += 1

    watertight = boundary_edges == 0 and non_manifold_edges == 0
    manifold = non_manifold_edges == 0
    outward_normals_consistent = signed_volume > 0.0 and inconsistent_winding_edges == 0

    extents = {
        "x_mm": max_x - min_x,
        "y_mm": max_y - min_y,
        "z_mm": max_z - min_z,
    }

    failure_codes: list[str] = []
    failures: list[str] = []

    if degenerate_count > 0:
        failure_codes.append("MESH_DEGENERATE_TRIANGLES")
        failures.append(f"mesh contains {degenerate_count} degenerate triangle(s)")
    if boundary_edges > 0:
        failure_codes.append("MESH_NOT_WATERTIGHT")
        failures.append(f"mesh is not watertight ({boundary_edges} boundary edge(s))")
    if non_manifold_edges > 0:
        failure_codes.append("MESH_NON_MANIFOLD")
        failures.append(
            f"mesh has {non_manifold_edges} non-manifold edge(s) shared by >2 triangles"
        )
    if inconsistent_winding_edges > 0:
        failure_codes.append("MESH_INCONSISTENT_WINDING")
        failures.append(
            f"mesh has {inconsistent_winding_edges} edge(s) with inconsistent triangle winding"
        )
    if signed_volume <= 0.0:
        failure_codes.append("MESH_INVERTED_NORMALS")
        failures.append(
            f"mesh signed volume is non-positive ({signed_volume:.6g} mm3); normals may be inverted"
        )

    expected_bbox_dict: dict[str, float] | None = None
    if expected_bbox_mm is not None:
        expected_bbox_dict = {
            "x_mm": float(expected_bbox_mm[0]),
            "y_mm": float(expected_bbox_mm[1]),
            "z_mm": float(expected_bbox_mm[2]),
        }
        bbox_failed = False
        for axis in ("x_mm", "y_mm", "z_mm"):
            actual = extents[axis]
            target = expected_bbox_dict[axis]
            if abs(actual - target) > bbox_tolerance_mm:
                bbox_failed = True
                failures.append(
                    f"bounding box {axis} {actual:.6g} differs from {target:.6g} mm (tol {bbox_tolerance_mm})"
                )
        if bbox_failed:
            failure_codes.append("MESH_BBOX_OUT_OF_TOLERANCE")

    if expected_volume_mm3 is not None:
        if abs(signed_volume - expected_volume_mm3) > volume_tolerance_mm3:
            failure_codes.append("MESH_VOLUME_OUT_OF_TOLERANCE")
            failures.append(
                f"volume {signed_volume:.6g} differs from {expected_volume_mm3:.6g} mm3 (tol {volume_tolerance_mm3})"
            )

    return MeshValidationResult(
        path=str(path),
        format=stl_format,
        passed=not failure_codes,
        triangle_count=len(triangles),
        bounding_box_min_mm={"x_mm": min_x, "y_mm": min_y, "z_mm": min_z},
        bounding_box_max_mm={"x_mm": max_x, "y_mm": max_y, "z_mm": max_z},
        bounding_box_extents_mm=extents,
        surface_area_mm2=surface_area,
        signed_volume_mm3=signed_volume,
        degenerate_triangle_count=degenerate_count,
        boundary_edge_count=boundary_edges,
        non_manifold_edge_count=non_manifold_edges,
        inconsistent_winding_edge_count=inconsistent_winding_edges,
        watertight=watertight,
        manifold=manifold,
        outward_normals_consistent=outward_normals_consistent,
        failure_codes=failure_codes,
        failures=failures,
        expected_bbox_mm=expected_bbox_dict,
        expected_volume_mm3=expected_volume_mm3,
    )


def validate_stl_mesh_safe(
    stl_path: str | Path,
    *,
    expected_bbox_mm: tuple[float, float, float] | None = None,
    bbox_tolerance_mm: float = DEFAULT_BBOX_TOLERANCE_MM,
    expected_volume_mm3: float | None = None,
    volume_tolerance_mm3: float = DEFAULT_VOLUME_TOLERANCE_MM3,
    vertex_merge_tolerance_mm: float = DEFAULT_VERTEX_MERGE_TOLERANCE_MM,
) -> dict[str, Any]:
    """Run validate_stl_mesh and return a JSON-serializable dict, catching CadError."""
    try:
        return validate_stl_mesh(
            stl_path,
            expected_bbox_mm=expected_bbox_mm,
            bbox_tolerance_mm=bbox_tolerance_mm,
            expected_volume_mm3=expected_volume_mm3,
            volume_tolerance_mm3=volume_tolerance_mm3,
            vertex_merge_tolerance_mm=vertex_merge_tolerance_mm,
        ).to_dict()
    except CadError as exc:
        return exc.to_dict()
