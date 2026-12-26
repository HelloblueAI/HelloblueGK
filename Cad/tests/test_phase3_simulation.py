import io
import json
import subprocess
import tempfile
import unittest.mock
from contextlib import redirect_stdout
from pathlib import Path

from hellobluegk_cad.__main__ import main as cli_main
from hellobluegk_cad.calculix_solver import (
    SMOKE_DECK,
    detect_calculix,
    find_calculix_executable,
    parse_dat_displacements,
    run_calculix_safe,
    run_calculix_smoke_safe,
)
from hellobluegk_cad.gmsh_mesh import (
    detect_gmsh,
    find_gmsh_executable,
    generate_mesh_safe,
    parse_inp_mesh,
    parse_msh2,
    parse_quality_histogram,
)
from hellobluegk_cad.phase3 import run_phase3_smoke_safe
from hellobluegk_cad.pipeline import run_calibration_cube

GMSH = "hellobluegk_cad.gmsh_mesh"
CCX = "hellobluegk_cad.calculix_solver"

MSH2_VOLUME = """$MeshFormat
2.2 0 8
$EndMeshFormat
$Nodes
4
1 0 0 0
2 1 0 0
3 0 1 0
4 0 0 1
$EndNodes
$Elements
2
1 2 2 0 1 1 2 3
2 4 2 0 1 1 2 3 4
$EndElements
"""

MSH2_SURFACE = """$MeshFormat
2.2 0 8
$EndMeshFormat
$Nodes
3
1 0 0 0
2 1 0 0
3 0 1 0
$EndNodes
$Elements
1
1 2 2 0 1 1 2 3
$EndElements
"""

INP_VOLUME = """*Heading
 mesh
*NODE
1, 0, 0, 0
2, 1, 0, 0
3, 0, 1, 0
4, 0, 0, 1
******* E L E M E N T S *************
*ELEMENT, type=CPS3, ELSET=Surface1
1, 1, 2, 3
*ELEMENT, type=C3D4, ELSET=Volume1
2, 1, 2, 3, 4
"""

QUALITY_LOG = """Info    : 0.00 < quality < 0.10 :         3 elements
Info    : 0.90 < quality < 1.00 :         7 elements
Info    : optimizing
Info    : 0.00 < quality < 0.10 :         0 elements
Info    : 0.90 < quality < 1.00 :        10 elements
"""

DAT_TEXT = """
 displacements (vx,vy,vz) for set LOADED and time  0.1000000E+01

         2  4.333333E-04  9.285714E-05  9.285714E-05
         3  4.333333E-04 -9.285714E-05  9.285714E-05

 stresses (elem, integ.pnt.,sxx) for set EALL
"""


def _cli(argv: list[str]) -> tuple[int, dict]:
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = cli_main(argv)
    return code, json.loads(buf.getvalue())


class MeshParsingTests(unittest.TestCase):
    def test_parse_msh2_counts_volume_and_surface_elements(self) -> None:
        stats = parse_msh2(MSH2_VOLUME)
        self.assertEqual(stats["node_count"], 4)
        self.assertEqual(stats["element_count"], 2)
        self.assertEqual(stats["surface_element_count"], 1)
        self.assertEqual(stats["volume_element_count"], 1)

    def test_parse_inp_counts_calculix_element_types(self) -> None:
        stats = parse_inp_mesh(INP_VOLUME)
        self.assertEqual(stats["node_count"], 4)
        self.assertEqual(stats["surface_element_count"], 1)
        self.assertEqual(stats["volume_element_count"], 1)
        self.assertEqual(stats["element_types"], {"C3D4": 1, "CPS3": 1})

    def test_quality_histogram_uses_the_last_printed_histogram(self) -> None:
        histogram = parse_quality_histogram(QUALITY_LOG)
        self.assertEqual(len(histogram), 2)
        self.assertEqual(histogram[0]["elements"], 0)
        self.assertEqual(histogram[1]["elements"], 10)
        self.assertEqual(parse_quality_histogram("no quality here"), [])

    def test_parse_dat_displacements(self) -> None:
        rows = parse_dat_displacements(DAT_TEXT)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][0], 2)
        self.assertAlmostEqual(rows[0][1], 4.333333e-04)
        self.assertEqual(parse_dat_displacements(""), [])


class GmshDetectionTests(unittest.TestCase):
    def test_detect_gmsh_reports_version(self) -> None:
        completed = subprocess.CompletedProcess(
            args=["gmsh", "--version"], returncode=0, stdout="", stderr="4.13.1\n"
        )
        with (
            unittest.mock.patch(f"{GMSH}.shutil.which", return_value="/usr/bin/gmsh"),
            unittest.mock.patch(
                f"{GMSH}.subprocess.run", return_value=completed
            ) as run_mock,
        ):
            result = detect_gmsh()
        self.assertTrue(result["ok"])
        self.assertEqual(result["code"], "GMSH_AVAILABLE")
        self.assertEqual(result["version"], "4.13.1")
        args, kwargs = run_mock.call_args
        self.assertEqual(args[0], ["/usr/bin/gmsh", "--version"])
        self.assertFalse(kwargs.get("shell", False))

    def test_detect_gmsh_reports_missing(self) -> None:
        with (
            unittest.mock.patch.dict("os.environ", {"HELLOBLUEGK_GMSH_CMD": ""}),
            unittest.mock.patch(f"{GMSH}.shutil.which", return_value=None),
        ):
            result = detect_gmsh()
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "GMSH_NOT_FOUND")

    def test_detect_gmsh_reports_timeout_nonzero_and_bad_timeout(self) -> None:
        with (
            unittest.mock.patch(f"{GMSH}.shutil.which", return_value="/usr/bin/gmsh"),
            unittest.mock.patch(
                f"{GMSH}.subprocess.run",
                side_effect=subprocess.TimeoutExpired(cmd=["gmsh"], timeout=1.0),
            ),
        ):
            self.assertEqual(detect_gmsh(timeout_seconds=1.0)["code"], "GMSH_TIMEOUT")
        failed = subprocess.CompletedProcess(
            args=["gmsh"], returncode=3, stdout="", stderr="boom"
        )
        with (
            unittest.mock.patch(f"{GMSH}.shutil.which", return_value="/usr/bin/gmsh"),
            unittest.mock.patch(f"{GMSH}.subprocess.run", return_value=failed),
        ):
            self.assertEqual(detect_gmsh()["code"], "GMSH_EXECUTION_FAILED")
        self.assertEqual(detect_gmsh(timeout_seconds=0)["code"], "INVALID_TIMEOUT")
        self.assertEqual(
            detect_gmsh(timeout_seconds=float("nan"))["code"], "INVALID_TIMEOUT"
        )


class GmshMeshTests(unittest.TestCase):
    def _step(self, tmp: str) -> Path:
        src = Path(tmp) / "cube.step"
        src.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")
        return src

    def test_mesh_step_to_msh_succeeds_with_stubbed_gmsh(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = self._step(tmp)
            dst = Path(tmp) / "out" / "cube.msh"

            def fake_run(cmd, **kwargs):
                self.assertIsInstance(cmd, list)
                self.assertFalse(kwargs.get("shell", False))
                self.assertIn("-3", cmd)
                self.assertIn("msh2", cmd)
                Path(cmd[cmd.index("-o") + 1]).write_text(MSH2_VOLUME, encoding="utf-8")
                return subprocess.CompletedProcess(
                    args=cmd, returncode=0, stdout=QUALITY_LOG, stderr=""
                )

            with (
                unittest.mock.patch(
                    f"{GMSH}.shutil.which", return_value="/usr/bin/gmsh"
                ),
                unittest.mock.patch(f"{GMSH}.subprocess.run", side_effect=fake_run),
            ):
                payload = generate_mesh_safe(src, dst)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["code"], "GMSH_MESH_OK")
            self.assertEqual(payload["mesh_kind"], "volume")
            self.assertEqual(payload["volume_element_count"], 1)
            self.assertEqual(len(payload["quality_histogram"]), 2)

    def test_mesh_fails_when_gmsh_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = self._step(tmp)
            with (
                unittest.mock.patch.dict("os.environ", {"HELLOBLUEGK_GMSH_CMD": ""}),
                unittest.mock.patch(f"{GMSH}.shutil.which", return_value=None),
            ):
                payload = generate_mesh_safe(src, Path(tmp) / "cube.msh")
            self.assertEqual(payload["code"], "GMSH_NOT_FOUND")

    def test_mesh_rejects_bad_inputs_before_running_gmsh(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = self._step(tmp)
            with unittest.mock.patch(f"{GMSH}.subprocess.run") as run_mock:
                self.assertEqual(
                    generate_mesh_safe(Path(tmp) / "missing.step", Path(tmp) / "a.msh")[
                        "code"
                    ],
                    "INPUT_NOT_FOUND",
                )
                self.assertEqual(
                    generate_mesh_safe(tmp, Path(tmp) / "a.msh")["code"],
                    "INPUT_IS_DIRECTORY",
                )
                bad = Path(tmp) / "model.obj"
                bad.write_text("o\n", encoding="utf-8")
                self.assertEqual(
                    generate_mesh_safe(bad, Path(tmp) / "a.msh")["code"],
                    "UNSUPPORTED_FORMAT",
                )
                self.assertEqual(
                    generate_mesh_safe(src, Path(tmp) / "a.vtk")["code"],
                    "UNSUPPORTED_FORMAT",
                )
                self.assertEqual(
                    generate_mesh_safe(src, Path(tmp) / "a.msh", dimension=1)["code"],
                    "INVALID_MESH_DIMENSION",
                )
                self.assertEqual(
                    generate_mesh_safe(src, Path(tmp) / "a.msh", mesh_size_max=-2.0)[
                        "code"
                    ],
                    "INVALID_MESH_SIZE",
                )
                self.assertEqual(
                    generate_mesh_safe(src, Path(tmp) / "a.msh", timeout_seconds=-1)[
                        "code"
                    ],
                    "INVALID_TIMEOUT",
                )
                self.assertEqual(
                    generate_mesh_safe(src, tmp)["code"], "UNSUPPORTED_FORMAT"
                )
                run_mock.assert_not_called()

    def test_mesh_reports_nonzero_exit_timeout_and_missing_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = self._step(tmp)
            failed = subprocess.CompletedProcess(
                args=["gmsh"],
                returncode=1,
                stdout="",
                stderr="Error: Could not read file",
            )
            with (
                unittest.mock.patch(
                    f"{GMSH}.shutil.which", return_value="/usr/bin/gmsh"
                ),
                unittest.mock.patch(f"{GMSH}.subprocess.run", return_value=failed),
            ):
                payload = generate_mesh_safe(src, Path(tmp) / "a.msh")
            self.assertEqual(payload["code"], "GMSH_EXECUTION_FAILED")
            self.assertEqual(payload["details"]["returncode"], 1)

            with (
                unittest.mock.patch(
                    f"{GMSH}.shutil.which", return_value="/usr/bin/gmsh"
                ),
                unittest.mock.patch(
                    f"{GMSH}.subprocess.run",
                    side_effect=subprocess.TimeoutExpired(cmd=["gmsh"], timeout=2.0),
                ),
            ):
                self.assertEqual(
                    generate_mesh_safe(src, Path(tmp) / "a.msh", timeout_seconds=2.0)[
                        "code"
                    ],
                    "GMSH_TIMEOUT",
                )

            ok = subprocess.CompletedProcess(
                args=["gmsh"], returncode=0, stdout="", stderr=""
            )
            with (
                unittest.mock.patch(
                    f"{GMSH}.shutil.which", return_value="/usr/bin/gmsh"
                ),
                unittest.mock.patch(f"{GMSH}.subprocess.run", return_value=ok),
            ):
                self.assertEqual(
                    generate_mesh_safe(src, Path(tmp) / "a.msh")["code"],
                    "GMSH_OUTPUT_MISSING",
                )

    def test_mesh_rejects_empty_mesh_and_missing_volume_elements(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = self._step(tmp)

            def writer(content):
                def fake_run(cmd, **kwargs):
                    Path(cmd[cmd.index("-o") + 1]).write_text(content, encoding="utf-8")
                    return subprocess.CompletedProcess(
                        args=cmd, returncode=0, stdout="", stderr=""
                    )

                return fake_run

            empty = "$MeshFormat\n2.2 0 8\n$EndMeshFormat\n$Nodes\n0\n$EndNodes\n$Elements\n0\n$EndElements\n"
            with (
                unittest.mock.patch(
                    f"{GMSH}.shutil.which", return_value="/usr/bin/gmsh"
                ),
                unittest.mock.patch(
                    f"{GMSH}.subprocess.run", side_effect=writer(empty)
                ),
            ):
                self.assertEqual(
                    generate_mesh_safe(src, Path(tmp) / "a.msh")["code"],
                    "GMSH_MESH_EMPTY",
                )
            with (
                unittest.mock.patch(
                    f"{GMSH}.shutil.which", return_value="/usr/bin/gmsh"
                ),
                unittest.mock.patch(
                    f"{GMSH}.subprocess.run", side_effect=writer(MSH2_SURFACE)
                ),
            ):
                self.assertEqual(
                    generate_mesh_safe(src, Path(tmp) / "b.msh", dimension=3)["code"],
                    "GMSH_VOLUME_MESH_MISSING",
                )
                surface = generate_mesh_safe(src, Path(tmp) / "c.msh", dimension=2)
            self.assertTrue(surface["ok"])
            self.assertEqual(surface["mesh_kind"], "surface")


class CalculixTests(unittest.TestCase):
    def test_detect_calculix_accepts_version_despite_nonzero_exit(self) -> None:
        completed = subprocess.CompletedProcess(
            args=["ccx", "-v"],
            returncode=201,
            stdout="\nThis is Version 2.21\n\n",
            stderr="",
        )
        with (
            unittest.mock.patch(f"{CCX}.shutil.which", return_value="/usr/bin/ccx"),
            unittest.mock.patch(
                f"{CCX}.subprocess.run", return_value=completed
            ) as run_mock,
        ):
            result = detect_calculix()
        self.assertTrue(result["ok"])
        self.assertEqual(result["code"], "CALCULIX_AVAILABLE")
        self.assertEqual(result["version"], "2.21")
        self.assertEqual(run_mock.call_args[0][0], ["/usr/bin/ccx", "-v"])

    def test_detect_calculix_missing_timeout_and_no_version(self) -> None:
        with (
            unittest.mock.patch.dict("os.environ", {"HELLOBLUEGK_CCX_CMD": ""}),
            unittest.mock.patch(f"{CCX}.shutil.which", return_value=None),
        ):
            self.assertEqual(detect_calculix()["code"], "CALCULIX_NOT_FOUND")
        with (
            unittest.mock.patch(f"{CCX}.shutil.which", return_value="/usr/bin/ccx"),
            unittest.mock.patch(
                f"{CCX}.subprocess.run",
                side_effect=subprocess.TimeoutExpired(cmd=["ccx"], timeout=1),
            ),
        ):
            self.assertEqual(
                detect_calculix(timeout_seconds=1)["code"], "CALCULIX_TIMEOUT"
            )
        no_version = subprocess.CompletedProcess(
            args=["ccx"], returncode=127, stdout="", stderr="not found"
        )
        with (
            unittest.mock.patch(f"{CCX}.shutil.which", return_value="/usr/bin/ccx"),
            unittest.mock.patch(f"{CCX}.subprocess.run", return_value=no_version),
        ):
            self.assertEqual(detect_calculix()["code"], "CALCULIX_EXECUTION_FAILED")
        self.assertEqual(detect_calculix(timeout_seconds=-5)["code"], "INVALID_TIMEOUT")

    def _deck(self, tmp: str, name: str = "job.inp") -> Path:
        deck = Path(tmp) / name
        deck.write_text(SMOKE_DECK, encoding="utf-8")
        return deck

    def test_solve_succeeds_with_stubbed_calculix_and_copies_deck(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            deck = self._deck(tmp)
            out = Path(tmp) / "run"

            def fake_run(cmd, **kwargs):
                self.assertEqual(cmd, ["/usr/bin/ccx", "-i", "job"])
                cwd = Path(kwargs["cwd"])
                self.assertTrue((cwd / "job.inp").is_file())
                (cwd / "job.dat").write_text(DAT_TEXT, encoding="utf-8")
                (cwd / "job.frd").write_text(
                    "    1UVERSION           Version 2.21\n", encoding="utf-8"
                )
                return subprocess.CompletedProcess(
                    args=cmd, returncode=0, stdout="Job finished\n", stderr=""
                )

            with (
                unittest.mock.patch(f"{CCX}.shutil.which", return_value="/usr/bin/ccx"),
                unittest.mock.patch(f"{CCX}.subprocess.run", side_effect=fake_run),
            ):
                payload = run_calculix_safe(deck, output_dir=out)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["code"], "CALCULIX_RUN_OK")
            self.assertEqual(payload["displacement_count"], 2)
            self.assertEqual(payload["frd_version"], "2.21")
            self.assertGreater(payload["max_displacement_magnitude"], 0)

    def test_solve_treats_error_text_with_zero_exit_as_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            deck = self._deck(tmp)
            completed = subprocess.CompletedProcess(
                args=["ccx"],
                returncode=0,
                stdout=" *ERROR reading *NODE. Card image:\nJob finished\n",
                stderr="",
            )
            with (
                unittest.mock.patch(f"{CCX}.shutil.which", return_value="/usr/bin/ccx"),
                unittest.mock.patch(f"{CCX}.subprocess.run", return_value=completed),
            ):
                payload = run_calculix_safe(deck)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["code"], "CALCULIX_EXECUTION_FAILED")
            self.assertTrue(payload["details"]["errors"])

    def test_solve_failure_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            deck = self._deck(tmp)
            with (
                unittest.mock.patch.dict("os.environ", {"HELLOBLUEGK_CCX_CMD": ""}),
                unittest.mock.patch(f"{CCX}.shutil.which", return_value=None),
            ):
                self.assertEqual(run_calculix_safe(deck)["code"], "CALCULIX_NOT_FOUND")
            with (
                unittest.mock.patch(f"{CCX}.shutil.which", return_value="/usr/bin/ccx"),
                unittest.mock.patch(
                    f"{CCX}.subprocess.run",
                    side_effect=subprocess.TimeoutExpired(cmd=["ccx"], timeout=1),
                ),
            ):
                self.assertEqual(
                    run_calculix_safe(deck, timeout_seconds=1)["code"],
                    "CALCULIX_TIMEOUT",
                )
            nonzero = subprocess.CompletedProcess(
                args=["ccx"], returncode=201, stdout="*ERROR in readinput", stderr=""
            )
            with (
                unittest.mock.patch(f"{CCX}.shutil.which", return_value="/usr/bin/ccx"),
                unittest.mock.patch(f"{CCX}.subprocess.run", return_value=nonzero),
            ):
                self.assertEqual(
                    run_calculix_safe(deck)["code"], "CALCULIX_EXECUTION_FAILED"
                )
            finished = subprocess.CompletedProcess(
                args=["ccx"], returncode=0, stdout="Job finished\n", stderr=""
            )
            with (
                unittest.mock.patch(f"{CCX}.shutil.which", return_value="/usr/bin/ccx"),
                unittest.mock.patch(f"{CCX}.subprocess.run", return_value=finished),
            ):
                self.assertEqual(
                    run_calculix_safe(deck)["code"], "CALCULIX_OUTPUT_MISSING"
                )

            self.assertEqual(
                run_calculix_safe(Path(tmp) / "missing.inp")["code"], "INPUT_NOT_FOUND"
            )
            self.assertEqual(run_calculix_safe(tmp)["code"], "INPUT_IS_DIRECTORY")
            other = Path(tmp) / "mesh.msh"
            other.write_text("x", encoding="utf-8")
            self.assertEqual(run_calculix_safe(other)["code"], "UNSUPPORTED_FORMAT")
            spaced = self._deck(tmp, "bad name.inp")
            self.assertEqual(run_calculix_safe(spaced)["code"], "INVALID_JOB_NAME")
            self.assertEqual(
                run_calculix_safe(deck, timeout_seconds=0)["code"], "INVALID_TIMEOUT"
            )

    def test_smoke_fails_when_no_displacement_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:

            def fake_run(cmd, **kwargs):
                cwd = Path(kwargs["cwd"])
                (cwd / "calculix_smoke_cube.dat").write_text(
                    "no displacements\n", encoding="utf-8"
                )
                (cwd / "calculix_smoke_cube.frd").write_text("frd\n", encoding="utf-8")
                return subprocess.CompletedProcess(
                    args=cmd, returncode=0, stdout="Job finished\n", stderr=""
                )

            with (
                unittest.mock.patch(f"{CCX}.shutil.which", return_value="/usr/bin/ccx"),
                unittest.mock.patch(f"{CCX}.subprocess.run", side_effect=fake_run),
            ):
                payload = run_calculix_smoke_safe(tmp)
            self.assertEqual(payload["code"], "CALCULIX_SMOKE_FAILED")


class Phase3CliAndLiveTests(unittest.TestCase):
    def test_cli_reports_missing_tools_as_json(self) -> None:
        with (
            unittest.mock.patch.dict(
                "os.environ", {"HELLOBLUEGK_GMSH_CMD": "", "HELLOBLUEGK_CCX_CMD": ""}
            ),
            unittest.mock.patch(f"{GMSH}.shutil.which", return_value=None),
            unittest.mock.patch(f"{CCX}.shutil.which", return_value=None),
        ):
            code, payload = _cli(["gmsh-detect"])
            self.assertEqual(code, 1)
            self.assertEqual(payload["code"], "GMSH_NOT_FOUND")
            code, payload = _cli(["calculix-detect"])
            self.assertEqual(code, 1)
            self.assertEqual(payload["code"], "CALCULIX_NOT_FOUND")
            with tempfile.TemporaryDirectory() as tmp:
                code, payload = _cli(["phase3-smoke", "--output", tmp])
                self.assertEqual(code, 1)
                self.assertEqual(payload["code"], "PHASE3_TOOLS_MISSING")
                code, payload = _cli(["calculix-smoke", "--output", tmp])
                self.assertEqual(code, 1)
                self.assertEqual(payload["code"], "CALCULIX_NOT_FOUND")

    def test_live_gmsh_meshes_calibration_geometry_or_reports_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            if find_gmsh_executable() is None:
                src = Path(tmp) / "cube.step"
                src.write_text("ISO-10303-21;\n", encoding="utf-8")
                self.assertEqual(
                    generate_mesh_safe(src, Path(tmp) / "cube.msh")["code"],
                    "GMSH_NOT_FOUND",
                )
                self.assertEqual(detect_gmsh()["code"], "GMSH_NOT_FOUND")
                return
            self.assertTrue(detect_gmsh()["ok"])
            calibration = run_calibration_cube(output_dir=Path(tmp) / "cal")
            code, payload = _cli(
                ["gmsh-mesh", calibration["step_path"], str(Path(tmp) / "cube.msh")]
            )
            self.assertEqual(code, 0, payload)
            self.assertEqual(payload["mesh_kind"], "volume")
            self.assertGreater(payload["volume_element_count"], 0)
            inp = generate_mesh_safe(calibration["step_path"], Path(tmp) / "cube.inp")
            self.assertTrue(inp["ok"], inp)
            self.assertIn("C3D4", inp["element_types"])
            surface = generate_mesh_safe(
                calibration["stl_path"], Path(tmp) / "surface.msh"
            )
            self.assertTrue(surface["ok"], surface)
            self.assertEqual(surface["dimension"], 2)
            self.assertEqual(surface["mesh_kind"], "surface")
            bad = Path(tmp) / "bad.step"
            bad.write_text("not a step file\n", encoding="utf-8")
            failed = generate_mesh_safe(bad, Path(tmp) / "bad.msh")
            self.assertFalse(failed["ok"])
            self.assertIn(failed["code"], {"GMSH_EXECUTION_FAILED", "GMSH_MESH_EMPTY"})

    def test_live_calculix_smoke_or_reports_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            if find_calculix_executable() is None:
                self.assertEqual(detect_calculix()["code"], "CALCULIX_NOT_FOUND")
                self.assertEqual(
                    run_calculix_smoke_safe(tmp)["code"], "CALCULIX_NOT_FOUND"
                )
                return
            detected = detect_calculix()
            self.assertTrue(detected["ok"], detected)
            code, payload = _cli(["calculix-smoke", "--output", tmp])
            self.assertEqual(code, 0, payload)
            self.assertEqual(payload["code"], "CALCULIX_SMOKE_PASSED")
            self.assertEqual(payload["displacement_count"], 4)
            self.assertGreater(payload["max_displacement_magnitude"], 0)
            self.assertTrue(Path(payload["frd_path"]).is_file())
            bad = Path(tmp) / "bad.inp"
            bad.write_text("garbage\n*NODE\n1, a, b\n", encoding="utf-8")
            failed = run_calculix_safe(bad, output_dir=Path(tmp) / "bad")
            self.assertFalse(failed["ok"])
            self.assertEqual(failed["code"], "CALCULIX_EXECUTION_FAILED")

    def test_live_phase3_smoke_or_reports_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            payload = run_phase3_smoke_safe(tmp)
            if find_gmsh_executable() is None or find_calculix_executable() is None:
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["code"], "PHASE3_TOOLS_MISSING")
                return
            self.assertTrue(payload["ok"], payload)
            self.assertEqual(payload["code"], "PHASE3_SMOKE_PASSED")
            self.assertGreater(payload["volume_mesh_inp"]["volume_element_count"], 0)


if __name__ == "__main__":
    unittest.main()
