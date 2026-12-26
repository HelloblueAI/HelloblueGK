import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
import unittest.mock

from hellobluegk_cad.__main__ import main as cli_main
from hellobluegk_cad.freecad_interop import (
    convert_with_freecad,
    convert_with_freecad_safe,
    detect_freecad,
)


class FreeCadDetectionTests(unittest.TestCase):
    def test_detect_freecad_reports_available_when_binary_succeeds(self) -> None:
        completed = subprocess.CompletedProcess(
            args=["/usr/bin/freecadcmd", "--version"],
            returncode=0,
            stdout="FreeCAD 1.0.0 Revision: 39109 (Git)\n",
            stderr="",
        )
        with (
            unittest.mock.patch("hellobluegk_cad.freecad_interop.shutil.which", return_value="/usr/bin/freecadcmd"),
            unittest.mock.patch("hellobluegk_cad.freecad_interop.subprocess.run", return_value=completed) as run_mock,
        ):
            result = detect_freecad()

        self.assertTrue(result["ok"])
        self.assertEqual(result["code"], "FREECAD_AVAILABLE")
        self.assertTrue(result["freecad_available"])
        self.assertEqual(result["executable"], "/usr/bin/freecadcmd")
        self.assertIn("FreeCAD 1.0.0", result["version"])
        args, kwargs = run_mock.call_args
        self.assertIsInstance(args[0], list)
        self.assertFalse(kwargs.get("shell", False))
        self.assertGreater(kwargs["timeout"], 0)

    def test_detect_freecad_reports_missing_when_not_installed(self) -> None:
        with (
            unittest.mock.patch.dict("os.environ", {}, clear=False),
            unittest.mock.patch("hellobluegk_cad.freecad_interop.shutil.which", return_value=None),
        ):
            result = detect_freecad()

        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "FREECAD_NOT_FOUND")
        self.assertFalse(result["freecad_available"])
        self.assertIsNone(result["executable"])

    def test_detect_freecad_reports_timeout(self) -> None:
        with (
            unittest.mock.patch("hellobluegk_cad.freecad_interop.shutil.which", return_value="/usr/bin/freecadcmd"),
            unittest.mock.patch(
                "hellobluegk_cad.freecad_interop.subprocess.run",
                side_effect=subprocess.TimeoutExpired(cmd=["/usr/bin/freecadcmd", "--version"], timeout=1.0),
            ),
        ):
            result = detect_freecad(timeout_seconds=1.0)

        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "FREECAD_TIMEOUT")

    def test_detect_freecad_reports_nonzero_exit(self) -> None:
        completed = subprocess.CompletedProcess(
            args=["/usr/bin/freecadcmd", "--version"],
            returncode=2,
            stdout="",
            stderr="broken install",
        )
        with (
            unittest.mock.patch("hellobluegk_cad.freecad_interop.shutil.which", return_value="/usr/bin/freecadcmd"),
            unittest.mock.patch("hellobluegk_cad.freecad_interop.subprocess.run", return_value=completed),
        ):
            result = detect_freecad()

        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "FREECAD_EXECUTION_FAILED")
        self.assertEqual(result["details"]["returncode"], 2)

    def test_detect_freecad_rejects_non_positive_timeout(self) -> None:
        result = detect_freecad(timeout_seconds=0.0)
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "INVALID_TIMEOUT")


class FreeCadConversionTests(unittest.TestCase):
    def test_convert_step_to_stl_succeeds_with_stubbed_freecad(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "part.step"
            dst = Path(tmp) / "out" / "part.stl"
            src.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")

            def fake_run(cmd, **kwargs):
                self.assertIsInstance(cmd, list)
                self.assertFalse(kwargs.get("shell", False))
                self.assertGreater(kwargs["timeout"], 0)
                env = kwargs["env"]
                out_file = Path(env["HELLOBLUEGK_FC_OUTPUT"])
                res_file = Path(env["HELLOBLUEGK_FC_RESULT"])
                out_file.write_bytes(b"solid stub\nendsolid stub\n")
                res_file.write_text(
                    json.dumps({"input_format": ".step", "output_format": ".stl", "solid_volume_mm3": 125000.0}),
                    encoding="utf-8",
                )
                return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="ok", stderr="")

            with (
                unittest.mock.patch("hellobluegk_cad.freecad_interop.shutil.which", return_value="/usr/bin/freecadcmd"),
                unittest.mock.patch("hellobluegk_cad.freecad_interop.subprocess.run", side_effect=fake_run),
            ):
                result = convert_with_freecad(src, dst, timeout_seconds=30.0)

            self.assertEqual(result.input_format, ".step")
            self.assertEqual(result.output_format, ".stl")
            self.assertGreater(result.output_bytes, 0)
            self.assertEqual(result.metadata["solid_volume_mm3"], 125000.0)
            payload = result.to_dict()
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["code"], "FREECAD_CONVERSION_OK")

    def test_convert_fails_when_freecad_binary_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "part.step"
            dst = Path(tmp) / "part.stl"
            src.write_text("ISO-10303-21;\n", encoding="utf-8")
            with unittest.mock.patch("hellobluegk_cad.freecad_interop.shutil.which", return_value=None):
                payload = convert_with_freecad_safe(src, dst)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["code"], "FREECAD_NOT_FOUND")

    def test_convert_fails_on_nonzero_exit_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "part.step"
            dst = Path(tmp) / "part.fcstd"
            src.write_text("ISO-10303-21;\n", encoding="utf-8")
            completed = subprocess.CompletedProcess(
                args=["/usr/bin/freecadcmd", "convert.py"],
                returncode=1,
                stdout="",
                stderr="RuntimeError: invalid STEP",
            )
            with (
                unittest.mock.patch("hellobluegk_cad.freecad_interop.shutil.which", return_value="/usr/bin/freecadcmd"),
                unittest.mock.patch("hellobluegk_cad.freecad_interop.subprocess.run", return_value=completed),
            ):
                payload = convert_with_freecad_safe(src, dst)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["code"], "FREECAD_EXECUTION_FAILED")
            self.assertEqual(payload["details"]["returncode"], 1)

    def test_convert_fails_on_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "part.step"
            dst = Path(tmp) / "part.stl"
            src.write_text("ISO-10303-21;\n", encoding="utf-8")
            with (
                unittest.mock.patch("hellobluegk_cad.freecad_interop.shutil.which", return_value="/usr/bin/freecadcmd"),
                unittest.mock.patch(
                    "hellobluegk_cad.freecad_interop.subprocess.run",
                    side_effect=subprocess.TimeoutExpired(cmd=["/usr/bin/freecadcmd", "convert.py"], timeout=5.0),
                ),
            ):
                payload = convert_with_freecad_safe(src, dst, timeout_seconds=5.0)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["code"], "FREECAD_TIMEOUT")

    def test_convert_fails_when_output_file_not_created(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "part.step"
            dst = Path(tmp) / "part.stl"
            src.write_text("ISO-10303-21;\n", encoding="utf-8")
            completed = subprocess.CompletedProcess(
                args=["/usr/bin/freecadcmd", "convert.py"],
                returncode=0,
                stdout="",
                stderr="",
            )
            with (
                unittest.mock.patch("hellobluegk_cad.freecad_interop.shutil.which", return_value="/usr/bin/freecadcmd"),
                unittest.mock.patch("hellobluegk_cad.freecad_interop.subprocess.run", return_value=completed),
            ):
                payload = convert_with_freecad_safe(src, dst)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["code"], "FREECAD_OUTPUT_MISSING")

    def test_convert_fails_on_missing_input_or_directory_or_bad_extension(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does_not_exist.step"
            self.assertEqual(
                convert_with_freecad_safe(missing, Path(tmp) / "out.stl")["code"],
                "INPUT_NOT_FOUND",
            )
            self.assertEqual(
                convert_with_freecad_safe(tmp, Path(tmp) / "out.stl")["code"],
                "INPUT_IS_DIRECTORY",
            )
            bad_ext = Path(tmp) / "model.obj"
            bad_ext.write_text("# obj\n", encoding="utf-8")
            self.assertEqual(
                convert_with_freecad_safe(bad_ext, Path(tmp) / "out.stl")["code"],
                "UNSUPPORTED_FORMAT",
            )
            good_src = Path(tmp) / "model.step"
            good_src.write_text("ISO-10303-21;\n", encoding="utf-8")
            self.assertEqual(
                convert_with_freecad_safe(good_src, Path(tmp) / "out.obj")["code"],
                "UNSUPPORTED_FORMAT",
            )
            self.assertEqual(
                convert_with_freecad_safe(good_src, Path(tmp) / "out.stl", timeout_seconds=-1.0)["code"],
                "INVALID_TIMEOUT",
            )

    def test_cli_freecad_detect_and_convert_return_structured_json(self) -> None:
        with unittest.mock.patch("hellobluegk_cad.freecad_interop.shutil.which", return_value=None):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli_main(["freecad-detect"])
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(buf.getvalue())["code"], "FREECAD_NOT_FOUND")

        with tempfile.TemporaryDirectory() as tmp:
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                code2 = cli_main(["freecad-convert", str(Path(tmp) / "missing.step"), str(Path(tmp) / "out.stl")])
            self.assertEqual(code2, 1)
            self.assertEqual(json.loads(buf2.getvalue())["code"], "INPUT_NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
