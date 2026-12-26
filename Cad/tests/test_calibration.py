import tempfile
import unittest
from pathlib import Path

from hellobluegk_cad.detect import detect_cadquery
from hellobluegk_cad.errors import CadError
from hellobluegk_cad.geometry import make_calibration_cube
from hellobluegk_cad.mesh_validation import validate_stl_mesh
from hellobluegk_cad.paths import prepare_output_dir
from hellobluegk_cad.pipeline import run_calibration_cube, run_calibration_cube_safe
from hellobluegk_cad.validate import assert_calibration_cube


CADQUERY_AVAILABLE = detect_cadquery()["ok"]


@unittest.skipUnless(CADQUERY_AVAILABLE, "CadQuery is not installed in this interpreter")
class CalibrationCubeTests(unittest.TestCase):
    def test_native_cube_matches_fifty_millimetres(self) -> None:
        measured = assert_calibration_cube(make_calibration_cube(50.0), 50.0)
        self.assertTrue(measured["passed"])
        self.assertAlmostEqual(measured["volume_mm3"], 125000.0, places=3)

    def test_step_stl_roundtrip_in_a_configured_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = run_calibration_cube(output_dir=tmp, edge_mm=50.0)
            self.assertTrue(result["ok"])
            self.assertEqual(result["code"], "CALIBRATION_PASSED")
            self.assertTrue(Path(result["step_path"]).is_file())
            self.assertTrue(Path(result["stl_path"]).is_file())
            self.assertGreater(result["stl_bytes"], 0)
            self.assertAlmostEqual(result["reimported"]["volume_mm3"], 125000.0, delta=1.0)
            self.assertEqual(result["edge_m"], 0.05)

            stl_mesh = result["stl_mesh"]
            self.assertTrue(stl_mesh["passed"])
            self.assertTrue(stl_mesh["watertight"])
            self.assertTrue(stl_mesh["manifold"])
            self.assertTrue(stl_mesh["outward_normals_consistent"])
            self.assertEqual(stl_mesh["degenerate_triangle_count"], 0)
            self.assertAlmostEqual(stl_mesh["signed_volume_mm3"], 125000.0, delta=1.0)
            for axis in ("x_mm", "y_mm", "z_mm"):
                self.assertAlmostEqual(stl_mesh["bounding_box_extents_mm"][axis], 50.0, delta=0.05)

            standalone = validate_stl_mesh(
                result["stl_path"],
                expected_bbox_mm=(50.0, 50.0, 50.0),
                expected_volume_mm3=125000.0,
            )
            self.assertTrue(standalone.passed)

    def test_default_cube_keeps_the_fifty_millimetre_labels(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = run_calibration_cube(output_dir=tmp, edge_mm=50.0)
            self.assertEqual(Path(result["step_path"]).name, "calibration_cube_50mm.step")
            self.assertEqual(Path(result["stl_path"]).name, "calibration_cube_50mm.stl")
            self.assertIn("50 mm", result["message"])

    def test_non_default_edge_labels_files_and_message_with_that_edge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = run_calibration_cube(output_dir=tmp, edge_mm=25.0)
            self.assertTrue(result["ok"])
            self.assertEqual(result["edge_mm"], 25.0)
            self.assertEqual(Path(result["step_path"]).name, "calibration_cube_25mm.step")
            self.assertEqual(Path(result["stl_path"]).name, "calibration_cube_25mm.stl")
            self.assertIn("25 mm", result["message"])
            self.assertNotIn("50 mm", result["message"])
            self.assertFalse((Path(tmp) / "calibration_cube_50mm.step").exists())

    def test_fractional_edge_keeps_its_decimal_label(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = run_calibration_cube(output_dir=tmp, edge_mm=12.5)
            self.assertEqual(Path(result["step_path"]).name, "calibration_cube_12.5mm.step")
            self.assertEqual(Path(result["stl_path"]).name, "calibration_cube_12.5mm.stl")
            self.assertIn("12.5 mm", result["message"])

    def test_invalid_edge_reports_a_structured_error(self) -> None:
        result = run_calibration_cube_safe(output_dir=tempfile.gettempdir(), edge_mm=0.0)
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "INVALID_EDGE_LENGTH")


class OutputDirectoryTests(unittest.TestCase):
    def test_prepare_output_dir_creates_the_requested_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cad-out"
            prepared = prepare_output_dir(target)
            self.assertTrue(prepared.is_dir())

    def test_unwritable_output_path_reports_a_structured_error(self) -> None:
        with tempfile.NamedTemporaryFile() as handle:
            with self.assertRaises(CadError) as raised:
                prepare_output_dir(handle.name)
            self.assertEqual(raised.exception.code, "OUTPUT_DIR_UNWRITABLE")


if __name__ == "__main__":
    unittest.main()
