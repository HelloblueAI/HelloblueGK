import tempfile
import unittest
from pathlib import Path

from hellobluegk_cad.detect import detect_cadquery
from hellobluegk_cad.errors import CadError
from hellobluegk_cad.geometry import make_calibration_cube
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
