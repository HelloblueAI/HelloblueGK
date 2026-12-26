import io
import json
import math
import struct
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from hellobluegk_cad.__main__ import main as cli_main
from hellobluegk_cad.errors import CadError
from hellobluegk_cad.mesh_validation import validate_stl_mesh, validate_stl_mesh_safe


def _cube_triangles(edge: float = 50.0, invert: bool = False) -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Return 12 outward-oriented triangles for an axis-aligned cube [0, edge]^3."""
    e = edge
    v = [
        (0.0, 0.0, 0.0),  # 0
        (e, 0.0, 0.0),    # 1
        (e, e, 0.0),      # 2
        (0.0, e, 0.0),    # 3
        (0.0, 0.0, e),    # 4
        (e, 0.0, e),      # 5
        (e, e, e),        # 6
        (0.0, e, e),      # 7
    ]
    faces = [
        # bottom (-Z)
        (0, 2, 1), (0, 3, 2),
        # top (+Z)
        (4, 5, 6), (4, 6, 7),
        # front (-Y)
        (0, 1, 5), (0, 5, 4),
        # back (+Y)
        (2, 3, 7), (2, 7, 6),
        # left (-X)
        (0, 4, 7), (0, 7, 3),
        # right (+X)
        (1, 2, 6), (1, 6, 5),
    ]
    tris = []
    for i0, i1, i2 in faces:
        if invert:
            tris.append((v[i0], v[i2], v[i1]))
        else:
            tris.append((v[i0], v[i1], v[i2]))
    return tris


def _write_binary_stl(
    path: Path,
    triangles: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]],
    header: bytes = b"HelloblueGK test binary STL",
) -> Path:
    padded_header = header[:80].ljust(80, b"\x00")
    chunks = [padded_header, struct.pack("<I", len(triangles))]
    for v0, v1, v2 in triangles:
        chunks.append(
            struct.pack(
                "<12fH",
                0.0, 0.0, 0.0,
                v0[0], v0[1], v0[2],
                v1[0], v1[1], v1[2],
                v2[0], v2[1], v2[2],
                0,
            )
        )
    path.write_bytes(b"".join(chunks))
    return path


def _write_ascii_stl(
    path: Path,
    triangles: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]],
    name: str = "cube",
) -> Path:
    lines = [f"solid {name}"]
    for v0, v1, v2 in triangles:
        lines.append("  facet normal 0 0 0")
        lines.append("    outer loop")
        lines.append(f"      vertex {v0[0]} {v0[1]} {v0[2]}")
        lines.append(f"      vertex {v1[0]} {v1[1]} {v1[2]}")
        lines.append(f"      vertex {v2[0]} {v2[1]} {v2[2]}")
        lines.append("    endloop")
        lines.append("  endfacet")
    lines.append(f"endsolid {name}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class MeshValidationPositiveTests(unittest.TestCase):
    def test_valid_binary_stl_cube_passes_all_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stl = _write_binary_stl(Path(tmp) / "cube.stl", _cube_triangles(50.0))
            result = validate_stl_mesh(
                stl,
                expected_bbox_mm=(50.0, 50.0, 50.0),
                expected_volume_mm3=125000.0,
            )
            self.assertTrue(result.passed)
            self.assertEqual(result.format, "binary")
            self.assertEqual(result.triangle_count, 12)
            self.assertAlmostEqual(result.surface_area_mm2, 15000.0, places=3)
            self.assertAlmostEqual(result.signed_volume_mm3, 125000.0, places=3)
            self.assertEqual(result.degenerate_triangle_count, 0)
            self.assertEqual(result.boundary_edge_count, 0)
            self.assertEqual(result.non_manifold_edge_count, 0)
            self.assertEqual(result.inconsistent_winding_edge_count, 0)
            self.assertTrue(result.watertight)
            self.assertTrue(result.manifold)
            self.assertTrue(result.outward_normals_consistent)
            self.assertEqual(result.failure_codes, [])

    def test_binary_stl_with_solid_header_prefix_parses_as_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stl = _write_binary_stl(
                Path(tmp) / "solid_header.stl",
                _cube_triangles(10.0),
                header=b"solid generated_binary_mesh",
            )
            result = validate_stl_mesh(stl)
            self.assertTrue(result.passed)
            self.assertEqual(result.format, "binary")
            self.assertAlmostEqual(result.signed_volume_mm3, 1000.0, places=3)

    def test_valid_ascii_stl_cube_passes_all_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stl = _write_ascii_stl(Path(tmp) / "cube_ascii.stl", _cube_triangles(50.0))
            result = validate_stl_mesh(
                stl,
                expected_bbox_mm=(50.0, 50.0, 50.0),
                expected_volume_mm3=125000.0,
            )
            self.assertTrue(result.passed)
            self.assertEqual(result.format, "ascii")
            self.assertEqual(result.triangle_count, 12)
            self.assertAlmostEqual(result.signed_volume_mm3, 125000.0, places=3)
            self.assertTrue(result.watertight)
            self.assertTrue(result.manifold)

    def test_cli_validate_mesh_exits_zero_on_valid_stl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stl = _write_binary_stl(Path(tmp) / "cli_cube.stl", _cube_triangles(50.0))
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli_main([
                    "validate-mesh",
                    str(stl),
                    "--expected-bbox", "50", "50", "50",
                    "--expected-volume", "125000",
                ])
            self.assertEqual(code, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["code"], "MESH_VALIDATION_PASSED")
            self.assertTrue(payload["watertight"])


class MeshValidationNegativeTests(unittest.TestCase):
    def test_open_mesh_with_missing_face_fails_watertight_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Drop one triangle to create an open boundary.
            tris = _cube_triangles(50.0)[:-1]
            stl = _write_binary_stl(Path(tmp) / "open.stl", tris)
            result = validate_stl_mesh(stl)
            self.assertFalse(result.passed)
            self.assertFalse(result.watertight)
            self.assertGreater(result.boundary_edge_count, 0)
            self.assertIn("MESH_NOT_WATERTIGHT", result.failure_codes)

    def test_non_manifold_edge_fails_manifold_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tris = _cube_triangles(50.0)
            # Add an extra fin triangle sharing edge (0,0,0)-(50,0,0) with 2 existing faces.
            tris.append(((0.0, 0.0, 0.0), (50.0, 0.0, 0.0), (25.0, -25.0, 25.0)))
            stl = _write_binary_stl(Path(tmp) / "non_manifold.stl", tris)
            result = validate_stl_mesh(stl)
            self.assertFalse(result.passed)
            self.assertFalse(result.manifold)
            self.assertGreater(result.non_manifold_edge_count, 0)
            self.assertIn("MESH_NON_MANIFOLD", result.failure_codes)

    def test_degenerate_zero_area_triangle_is_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tris = _cube_triangles(50.0)
            tris.append(((0.0, 0.0, 0.0), (25.0, 0.0, 0.0), (50.0, 0.0, 0.0)))
            stl = _write_binary_stl(Path(tmp) / "degenerate.stl", tris)
            result = validate_stl_mesh(stl)
            self.assertFalse(result.passed)
            self.assertEqual(result.degenerate_triangle_count, 1)
            self.assertIn("MESH_DEGENERATE_TRIANGLES", result.failure_codes)

    def test_inverted_normals_produce_negative_volume_and_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stl = _write_binary_stl(
                Path(tmp) / "inverted.stl",
                _cube_triangles(50.0, invert=True),
            )
            result = validate_stl_mesh(stl)
            self.assertFalse(result.passed)
            self.assertLess(result.signed_volume_mm3, 0.0)
            self.assertFalse(result.outward_normals_consistent)
            self.assertIn("MESH_INVERTED_NORMALS", result.failure_codes)

    def test_inconsistent_winding_on_single_face_is_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tris = _cube_triangles(50.0)
            v0, v1, v2 = tris[0]
            tris[0] = (v0, v2, v1)
            stl = _write_binary_stl(Path(tmp) / "bad_winding.stl", tris)
            result = validate_stl_mesh(stl)
            self.assertFalse(result.passed)
            self.assertGreater(result.inconsistent_winding_edge_count, 0)
            self.assertIn("MESH_INCONSISTENT_WINDING", result.failure_codes)

    def test_nan_and_inf_vertices_report_structured_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            nan_tris = _cube_triangles(50.0)
            nan_tris[0] = ((math.nan, 0.0, 0.0), nan_tris[0][1], nan_tris[0][2])
            stl_nan = _write_binary_stl(Path(tmp) / "nan.stl", nan_tris)
            payload_nan = validate_stl_mesh_safe(stl_nan)
            self.assertFalse(payload_nan["ok"])
            self.assertEqual(payload_nan["code"], "MESH_NON_FINITE_COORDINATE")

            inf_tris = _cube_triangles(50.0)
            inf_tris[0] = ((math.inf, 0.0, 0.0), inf_tris[0][1], inf_tris[0][2])
            stl_inf = _write_ascii_stl(Path(tmp) / "inf.stl", inf_tris)
            payload_inf = validate_stl_mesh_safe(stl_inf)
            self.assertFalse(payload_inf["ok"])
            self.assertEqual(payload_inf["code"], "MESH_NON_FINITE_COORDINATE")

    def test_expected_bbox_and_volume_tolerance_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stl = _write_binary_stl(Path(tmp) / "cube_25.stl", _cube_triangles(25.0))
            result = validate_stl_mesh(
                stl,
                expected_bbox_mm=(50.0, 50.0, 50.0),
                bbox_tolerance_mm=0.05,
                expected_volume_mm3=125000.0,
                volume_tolerance_mm3=1.0,
            )
            self.assertFalse(result.passed)
            self.assertIn("MESH_BBOX_OUT_OF_TOLERANCE", result.failure_codes)
            self.assertIn("MESH_VOLUME_OUT_OF_TOLERANCE", result.failure_codes)


class MeshValidationFailurePathTests(unittest.TestCase):
    def test_nonexistent_file_reports_structured_error(self) -> None:
        payload = validate_stl_mesh_safe("/nonexistent/path/to/missing.stl")
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["code"], "MESH_FILE_NOT_FOUND")

    def test_directory_path_reports_structured_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            payload = validate_stl_mesh_safe(tmp)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["code"], "MESH_PATH_IS_DIRECTORY")

    def test_empty_file_reports_structured_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty.stl"
            empty.write_bytes(b"")
            payload = validate_stl_mesh_safe(empty)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["code"], "MESH_FILE_EMPTY")

    def test_zero_triangle_binary_stl_reports_structured_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stl = _write_binary_stl(Path(tmp) / "zero.stl", [])
            payload = validate_stl_mesh_safe(stl)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["code"], "MESH_EMPTY_TRIANGLES")

    def test_truncated_binary_stl_reports_structured_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            short = Path(tmp) / "short.stl"
            short.write_bytes(b"\x00" * 40)
            self.assertEqual(validate_stl_mesh_safe(short)["code"], "MESH_TRUNCATED_BINARY")

            bad_len = Path(tmp) / "bad_len.stl"
            # Header declares 2 triangles (184 bytes expected), but only 100 bytes present.
            bad_len.write_bytes(b"\x00" * 80 + struct.pack("<I", 2) + b"\x00" * 16)
            self.assertEqual(validate_stl_mesh_safe(bad_len)["code"], "MESH_TRUNCATED_BINARY")

    def test_malformed_ascii_stl_reports_structured_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_ascii = Path(tmp) / "malformed.stl"
            bad_ascii.write_text("solid broken\n  facet normal 0 0 1\n    outer loop\n      vertex 0 0 0\n", encoding="utf-8")
            payload = validate_stl_mesh_safe(bad_ascii)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["code"], "MESH_MALFORMED_ASCII")

    def test_invalid_tolerance_raises_cad_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stl = _write_binary_stl(Path(tmp) / "cube.stl", _cube_triangles(10.0))
            with self.assertRaises(CadError) as raised:
                validate_stl_mesh(stl, bbox_tolerance_mm=-1.0)
            self.assertEqual(raised.exception.code, "INVALID_TOLERANCE")

    def test_cli_validate_mesh_exits_nonzero_on_invalid_stl(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli_main(["validate-mesh", "/nonexistent/missing.stl"])
        self.assertEqual(code, 1)
        payload = json.loads(buf.getvalue())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["code"], "MESH_FILE_NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
