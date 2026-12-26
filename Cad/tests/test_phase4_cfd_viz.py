"""Phase 4 tests for OpenFOAM CFD and ParaView headless visualization helpers."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import unittest.mock

from hellobluegk_cad import (
    CadError,
    detect_openfoam,
    detect_paraview,
    inspect_with_paraview,
    inspect_with_paraview_safe,
    run_openfoam_smoke,
    run_openfoam_smoke_safe,
    run_paraview_smoke,
    run_paraview_smoke_safe,
    run_phase4_smoke,
    run_phase4_smoke_safe,
)
from hellobluegk_cad.__main__ import main as cli_main
from hellobluegk_cad.openfoam_cfd import (
    BLOCKMESH_ENV,
    ICOFOAM_ENV,
    OPENFOAM_DIR_ENV,
    extract_openfoam_version,
    find_openfoam_executable,
    find_openfoam_project_dir,
    parse_blockmesh_stats,
)
from hellobluegk_cad.paraview_viz import (
    PVPYTHON_ENV,
    extract_paraview_version,
)

OF = "hellobluegk_cad.openfoam_cfd"
PV = "hellobluegk_cad.paraview_viz"
P4 = "hellobluegk_cad.phase4"


class OpenFoamParsingAndDiscoveryTests(unittest.TestCase):
    def test_extract_openfoam_version_formats(self) -> None:
        self.assertEqual(
            extract_openfoam_version("Using: OpenFOAM- (1912) - visit www.openfoam.com"),
            "1912",
        )
        self.assertEqual(
            extract_openfoam_version("Using: OpenFOAM-v2406 (2406) - visit www.openfoam.com"),
            "v2406",
        )
        self.assertEqual(
            extract_openfoam_version("Build  : OPENFOAM=1912 patch=200626"),
            "1912",
        )
        self.assertIsNone(extract_openfoam_version("no version banner here"))

    def test_parse_blockmesh_stats(self) -> None:
        log = "  nPoints: 50\n  nCells:  16\n  nFaces:  88\nEnd\n"
        self.assertEqual(parse_blockmesh_stats(log), (16, 50))
        self.assertEqual(parse_blockmesh_stats("no mesh stats"), (None, None))

    def test_find_openfoam_project_dir_explicit_and_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "of_root"
            (root / "etc").mkdir(parents=True)
            (root / "etc" / "controlDict").write_text("// controlDict\n", encoding="utf-8")

            self.assertEqual(find_openfoam_project_dir(root), str(root.resolve()))
            self.assertIsNone(find_openfoam_project_dir(Path(tmp) / "missing"))

            with unittest.mock.patch.dict(os.environ, {OPENFOAM_DIR_ENV: str(root)}):
                self.assertEqual(find_openfoam_project_dir(), str(root.resolve()))

    def test_find_openfoam_executable_in_platforms_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "of_root"
            (root / "etc").mkdir(parents=True)
            (root / "etc" / "controlDict").write_text("// controlDict\n", encoding="utf-8")
            bin_dir = root / "platforms" / "linux64GccDPInt32Opt" / "bin"
            bin_dir.mkdir(parents=True)
            bm = bin_dir / "blockMesh"
            bm.write_text("#!/bin/sh\n", encoding="utf-8")

            with (
                unittest.mock.patch(f"{OF}.shutil.which", return_value=None),
                unittest.mock.patch.dict(os.environ, {}, clear=False),
            ):
                os.environ.pop(BLOCKMESH_ENV, None)
                found = find_openfoam_executable("blockMesh", project_dir=root)
            self.assertEqual(found, str(bm.resolve()))


class OpenFoamDetectionTests(unittest.TestCase):
    def test_detect_openfoam_reports_available(self) -> None:
        completed = subprocess.CompletedProcess(
            args=["blockMesh", "-help"],
            returncode=0,
            stdout="Usage: blockMesh\nUsing: OpenFOAM- (1912) - visit www.openfoam.com\n",
            stderr="",
        )
        with (
            unittest.mock.patch(f"{OF}.find_openfoam_project_dir", return_value="/usr/share/openfoam"),
            unittest.mock.patch(
                f"{OF}.find_openfoam_executable",
                side_effect=["/usr/bin/blockMesh", "/usr/bin/icoFoam"],
            ),
            unittest.mock.patch(f"{OF}.subprocess.run", return_value=completed) as run_mock,
        ):
            result = detect_openfoam()

        self.assertTrue(result["ok"])
        self.assertEqual(result["code"], "OPENFOAM_AVAILABLE")
        self.assertTrue(result["openfoam_available"])
        self.assertEqual(result["version"], "1912")
        self.assertEqual(run_mock.call_count, 2)
        for call in run_mock.call_args_list:
            self.assertFalse(call.kwargs.get("shell", False))
            self.assertEqual(call.kwargs["env"]["WM_PROJECT_DIR"], "/usr/share/openfoam")

    def test_detect_openfoam_missing_binary(self) -> None:
        with (
            unittest.mock.patch(f"{OF}.find_openfoam_project_dir", return_value=None),
            unittest.mock.patch(f"{OF}.find_openfoam_executable", side_effect=["/usr/bin/blockMesh", None]),
        ):
            result = detect_openfoam()
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "OPENFOAM_NOT_FOUND")
        self.assertFalse(result["openfoam_available"])

    def test_detect_openfoam_invalid_timeout(self) -> None:
        result = detect_openfoam(timeout_seconds=0)
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "INVALID_TIMEOUT")

    def test_detect_openfoam_timeout_and_oserror_and_fatal(self) -> None:
        with (
            unittest.mock.patch(f"{OF}.find_openfoam_project_dir", return_value="/usr/share/openfoam"),
            unittest.mock.patch(
                f"{OF}.find_openfoam_executable",
                side_effect=["/usr/bin/blockMesh", "/usr/bin/icoFoam"],
            ),
            unittest.mock.patch(
                f"{OF}.subprocess.run",
                side_effect=subprocess.TimeoutExpired(cmd=["blockMesh", "-help"], timeout=1.0),
            ),
        ):
            res_timeout = detect_openfoam(timeout_seconds=1.0)
        self.assertEqual(res_timeout["code"], "OPENFOAM_TIMEOUT")

        with (
            unittest.mock.patch(f"{OF}.find_openfoam_project_dir", return_value="/usr/share/openfoam"),
            unittest.mock.patch(
                f"{OF}.find_openfoam_executable",
                side_effect=["/usr/bin/blockMesh", "/usr/bin/icoFoam"],
            ),
            unittest.mock.patch(f"{OF}.subprocess.run", side_effect=OSError("exec format error")),
        ):
            res_os = detect_openfoam()
        self.assertEqual(res_os["code"], "OPENFOAM_EXECUTION_FAILED")

        fatal_proc = subprocess.CompletedProcess(
            args=["blockMesh", "-help"],
            returncode=0,
            stdout="",
            stderr="--> FOAM FATAL ERROR : Could not find controlDict\n",
        )
        with (
            unittest.mock.patch(f"{OF}.find_openfoam_project_dir", return_value="/usr/share/openfoam"),
            unittest.mock.patch(
                f"{OF}.find_openfoam_executable",
                side_effect=["/usr/bin/blockMesh", "/usr/bin/icoFoam"],
            ),
            unittest.mock.patch(f"{OF}.subprocess.run", return_value=fatal_proc),
        ):
            res_fatal = detect_openfoam()
        self.assertEqual(res_fatal["code"], "OPENFOAM_EXECUTION_FAILED")


class OpenFoamSmokeFailureAndMockTests(unittest.TestCase):
    def test_run_openfoam_smoke_invalid_timeout_and_missing_tools(self) -> None:
        with self.assertRaises(CadError) as ctx:
            run_openfoam_smoke(timeout_seconds=-5)
        self.assertEqual(ctx.exception.code, "INVALID_TIMEOUT")

        with (
            unittest.mock.patch(f"{OF}.find_openfoam_project_dir", return_value=None),
            unittest.mock.patch(f"{OF}.find_openfoam_executable", return_value=None),
        ):
            res = run_openfoam_smoke_safe()
        self.assertFalse(res["ok"])
        self.assertEqual(res["code"], "OPENFOAM_NOT_FOUND")

    def test_run_openfoam_smoke_blockmesh_failure_and_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_bm = subprocess.CompletedProcess(
                args=["blockMesh"],
                returncode=1,
                stdout="",
                stderr="--> FOAM FATAL ERROR : bad blockMeshDict\n",
            )
            with (
                unittest.mock.patch(f"{OF}.find_openfoam_project_dir", return_value="/usr/share/openfoam"),
                unittest.mock.patch(
                    f"{OF}.find_openfoam_executable",
                    side_effect=["/usr/bin/blockMesh", "/usr/bin/icoFoam"],
                ),
                unittest.mock.patch(f"{OF}.subprocess.run", return_value=bad_bm),
            ):
                res = run_openfoam_smoke_safe(tmp)
            self.assertEqual(res["code"], "OPENFOAM_MESH_FAILED")

            with (
                unittest.mock.patch(f"{OF}.find_openfoam_project_dir", return_value="/usr/share/openfoam"),
                unittest.mock.patch(
                    f"{OF}.find_openfoam_executable",
                    side_effect=["/usr/bin/blockMesh", "/usr/bin/icoFoam"],
                ),
                unittest.mock.patch(
                    f"{OF}.subprocess.run",
                    side_effect=subprocess.TimeoutExpired(cmd=["blockMesh"], timeout=2.0),
                ),
            ):
                res_t = run_openfoam_smoke_safe(tmp, timeout_seconds=2.0)
            self.assertEqual(res_t["code"], "OPENFOAM_TIMEOUT")

    def test_run_openfoam_smoke_solver_failure_and_missing_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            def fake_run(cmd, **kwargs):
                case_dir = Path(cmd[2])
                if cmd[0].endswith("blockMesh"):
                    pm = case_dir / "constant" / "polyMesh"
                    pm.mkdir(parents=True, exist_ok=True)
                    (pm / "points").write_text("50(\n)\n", encoding="utf-8")
                    return subprocess.CompletedProcess(
                        args=cmd, returncode=0, stdout="nPoints: 50\nnCells: 16\nEnd\n", stderr=""
                    )
                return subprocess.CompletedProcess(
                    args=cmd, returncode=0, stdout="Build : OPENFOAM=1912\nEnd\n", stderr=""
                )

            with (
                unittest.mock.patch(f"{OF}.find_openfoam_project_dir", return_value="/usr/share/openfoam"),
                unittest.mock.patch(
                    f"{OF}.find_openfoam_executable",
                    side_effect=["/usr/bin/blockMesh", "/usr/bin/icoFoam"],
                ),
                unittest.mock.patch(f"{OF}.subprocess.run", side_effect=fake_run),
            ):
                # icoFoam returned End but wrote no non-zero time directory
                res = run_openfoam_smoke_safe(tmp)
            self.assertEqual(res["code"], "OPENFOAM_OUTPUT_MISSING")

    def test_run_openfoam_smoke_mocked_happy_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            def fake_run(cmd, **kwargs):
                case_dir = Path(cmd[2])
                if cmd[0].endswith("blockMesh"):
                    pm = case_dir / "constant" / "polyMesh"
                    pm.mkdir(parents=True, exist_ok=True)
                    (pm / "points").write_text("50(\n)\n", encoding="utf-8")
                    return subprocess.CompletedProcess(
                        args=cmd, returncode=0, stdout="nPoints: 50\nnCells: 16\nEnd\n", stderr=""
                    )
                out_t = case_dir / "0.025"
                out_t.mkdir(parents=True, exist_ok=True)
                (out_t / "U").write_text("uniform (0 0 0)\n", encoding="utf-8")
                (out_t / "p").write_text("uniform 0\n", encoding="utf-8")
                return subprocess.CompletedProcess(
                    args=cmd, returncode=0, stdout="Build : OPENFOAM=1912\nEnd\n", stderr=""
                )

            with (
                unittest.mock.patch(f"{OF}.find_openfoam_project_dir", return_value="/usr/share/openfoam"),
                unittest.mock.patch(
                    f"{OF}.find_openfoam_executable",
                    side_effect=["/usr/bin/blockMesh", "/usr/bin/icoFoam"],
                ),
                unittest.mock.patch(f"{OF}.subprocess.run", side_effect=fake_run),
            ):
                res = run_openfoam_smoke(tmp)
            self.assertTrue(res["ok"])
            self.assertEqual(res["code"], "OPENFOAM_SMOKE_PASSED")
            self.assertEqual(res["version"], "1912")
            self.assertEqual(res["cell_count"], 16)
            self.assertEqual(res["point_count"], 50)
            self.assertEqual(res["final_time"], "0.025")
            self.assertIn("U", res["final_fields"])
            self.assertIn("p", res["final_fields"])


class ParaViewTests(unittest.TestCase):
    def test_extract_paraview_version(self) -> None:
        self.assertEqual(extract_paraview_version("paraview version 5.13.2\n"), "5.13.2")
        self.assertIsNone(extract_paraview_version("unknown"))

    def test_detect_paraview_available_and_failures(self) -> None:
        ok_proc = subprocess.CompletedProcess(
            args=["/usr/bin/pvpython", "--version"],
            returncode=0,
            stdout="paraview version 5.13.2\n",
            stderr="",
        )
        with (
            unittest.mock.patch(f"{PV}.find_pvpython_executable", return_value="/usr/bin/pvpython"),
            unittest.mock.patch(f"{PV}.find_paraview_executable", return_value="/usr/bin/paraview"),
            unittest.mock.patch(f"{PV}.subprocess.run", return_value=ok_proc) as run_mock,
        ):
            res = detect_paraview()
        self.assertTrue(res["ok"])
        self.assertEqual(res["code"], "PARAVIEW_AVAILABLE")
        self.assertEqual(res["version"], "5.13.2")
        self.assertEqual(run_mock.call_args.kwargs["env"]["QT_QPA_PLATFORM"], "offscreen")

        self.assertEqual(detect_paraview(timeout_seconds=0)["code"], "INVALID_TIMEOUT")

        with (
            unittest.mock.patch(f"{PV}.find_pvpython_executable", return_value=None),
            unittest.mock.patch(f"{PV}.find_paraview_executable", return_value=None),
        ):
            self.assertEqual(detect_paraview()["code"], "PARAVIEW_NOT_FOUND")

        with (
            unittest.mock.patch(f"{PV}.find_pvpython_executable", return_value="/usr/bin/pvpython"),
            unittest.mock.patch(f"{PV}.find_paraview_executable", return_value=None),
            unittest.mock.patch(
                f"{PV}.subprocess.run",
                side_effect=subprocess.TimeoutExpired(cmd=["pvpython", "--version"], timeout=1.0),
            ),
        ):
            self.assertEqual(detect_paraview(timeout_seconds=1.0)["code"], "PARAVIEW_TIMEOUT")

        with (
            unittest.mock.patch(f"{PV}.find_pvpython_executable", return_value="/usr/bin/pvpython"),
            unittest.mock.patch(f"{PV}.find_paraview_executable", return_value=None),
            unittest.mock.patch(f"{PV}.subprocess.run", side_effect=OSError("missing lib")),
        ):
            self.assertEqual(detect_paraview()["code"], "PARAVIEW_EXECUTION_FAILED")

    def test_inspect_with_paraview_validation_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope.stl"
            self.assertEqual(inspect_with_paraview_safe(missing)["code"], "INPUT_NOT_FOUND")

            empty_dir = Path(tmp) / "empty_case"
            empty_dir.mkdir()
            self.assertEqual(inspect_with_paraview_safe(empty_dir)["code"], "INPUT_NOT_FOUND")

            bad_ext = Path(tmp) / "data.txt"
            bad_ext.write_text("hi", encoding="utf-8")
            self.assertEqual(inspect_with_paraview_safe(bad_ext)["code"], "UNSUPPORTED_FORMAT")

            foam_file = Path(tmp) / "case.foam"
            foam_file.write_text("", encoding="utf-8")

            with unittest.mock.patch(f"{PV}.find_pvpython_executable", return_value=None):
                self.assertEqual(inspect_with_paraview_safe(foam_file)["code"], "PARAVIEW_NOT_FOUND")

            bad_json = subprocess.CompletedProcess(
                args=["pvpython"], returncode=0, stdout="no marker here\n", stderr=""
            )
            with (
                unittest.mock.patch(f"{PV}.find_pvpython_executable", return_value="/usr/bin/pvpython"),
                unittest.mock.patch(f"{PV}.subprocess.run", return_value=bad_json),
            ):
                self.assertEqual(
                    inspect_with_paraview_safe(foam_file)["code"], "PARAVIEW_OUTPUT_INVALID"
                )

            empty_ds = subprocess.CompletedProcess(
                args=["pvpython"],
                returncode=0,
                stdout=(
                    "HELLOBLUEGK_PARAVIEW_JSON:"
                    + json.dumps(
                        {
                            "reader_type": "OpenFOAMReader",
                            "version": "5.13",
                            "number_of_cells": 0,
                            "number_of_points": 0,
                            "bounds": [0, 1, 0, 1, 0, 1],
                            "field_names": [],
                            "timesteps": [],
                        }
                    )
                    + "\n"
                ),
                stderr="",
            )
            with (
                unittest.mock.patch(f"{PV}.find_pvpython_executable", return_value="/usr/bin/pvpython"),
                unittest.mock.patch(f"{PV}.subprocess.run", return_value=empty_ds),
            ):
                self.assertEqual(
                    inspect_with_paraview_safe(foam_file)["code"], "PARAVIEW_EMPTY_DATASET"
                )

            good_ds = subprocess.CompletedProcess(
                args=["pvpython"],
                returncode=0,
                stdout=(
                    "HELLOBLUEGK_PARAVIEW_JSON:"
                    + json.dumps(
                        {
                            "reader_type": "OpenFOAMReader",
                            "version": "5.13",
                            "number_of_cells": 16,
                            "number_of_points": 50,
                            "bounds": [0.0, 0.1, 0.0, 0.1, 0.0, 0.01],
                            "field_names": ["U", "p"],
                            "timesteps": [0.025],
                        }
                    )
                    + "\n"
                ),
                stderr="",
            )
            with (
                unittest.mock.patch(f"{PV}.find_pvpython_executable", return_value="/usr/bin/pvpython"),
                unittest.mock.patch(f"{PV}.subprocess.run", return_value=good_ds),
            ):
                res = inspect_with_paraview(foam_file)
            self.assertEqual(res.reader_type, "OpenFOAMReader")
            self.assertEqual(res.number_of_cells, 16)
            self.assertEqual(res.field_names, ("U", "p"))


class Phase4OrchestrationAndCliTests(unittest.TestCase):
    def test_phase4_smoke_reports_missing_tools(self) -> None:
        with (
            unittest.mock.patch(
                f"{P4}.detect_openfoam",
                return_value={"ok": False, "code": "OPENFOAM_NOT_FOUND"},
            ),
            unittest.mock.patch(
                f"{P4}.detect_paraview",
                return_value={"ok": False, "code": "PARAVIEW_NOT_FOUND"},
            ),
            tempfile.TemporaryDirectory() as tmp,
        ):
            res = run_phase4_smoke_safe(tmp)
        self.assertFalse(res["ok"])
        self.assertEqual(res["code"], "PHASE4_TOOLS_MISSING")
        self.assertEqual(
            res["details"]["failures"], ["OPENFOAM_NOT_FOUND", "PARAVIEW_NOT_FOUND"]
        )

    def test_cli_subcommands_wire_cleanly(self) -> None:
        buf = io.StringIO()
        with (
            unittest.mock.patch(
                "hellobluegk_cad.__main__.detect_openfoam",
                return_value={"ok": True, "code": "OPENFOAM_AVAILABLE"},
            ),
            unittest.mock.patch("sys.stdout", buf),
        ):
            rc = cli_main(["openfoam-detect"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())["code"], "OPENFOAM_AVAILABLE")

        buf2 = io.StringIO()
        with (
            unittest.mock.patch(
                "hellobluegk_cad.__main__.detect_paraview",
                return_value={"ok": False, "code": "PARAVIEW_NOT_FOUND"},
            ),
            unittest.mock.patch("sys.stdout", buf2),
        ):
            rc2 = cli_main(["paraview-detect"])
        self.assertEqual(rc2, 1)
        self.assertEqual(json.loads(buf2.getvalue())["code"], "PARAVIEW_NOT_FOUND")


class Phase4LiveIntegrationTests(unittest.TestCase):
    """Run live checks when OpenFOAM/ParaView are installed; otherwise assert missing-tool paths (0 skips)."""

    def test_openfoam_live_or_missing_path(self) -> None:
        status = detect_openfoam()
        with tempfile.TemporaryDirectory() as tmp:
            if status["ok"]:
                res = run_openfoam_smoke(tmp)
                self.assertTrue(res["ok"])
                self.assertEqual(res["code"], "OPENFOAM_SMOKE_PASSED")
                self.assertEqual(res["cell_count"], 16)
                self.assertEqual(res["point_count"], 50)
                self.assertIn("U", res["final_fields"])
                self.assertIn("p", res["final_fields"])
            else:
                self.assertEqual(status["code"], "OPENFOAM_NOT_FOUND")
                res = run_openfoam_smoke_safe(tmp)
                self.assertFalse(res["ok"])
                self.assertEqual(res["code"], "OPENFOAM_NOT_FOUND")

    def test_paraview_live_or_missing_path(self) -> None:
        status = detect_paraview()
        if status["ok"]:
            res = run_paraview_smoke()
            self.assertTrue(res["ok"])
            self.assertEqual(res["code"], "PARAVIEW_SMOKE_PASSED")
            self.assertEqual(res["number_of_cells"], 6)
            self.assertEqual(res["number_of_points"], 24)
        else:
            self.assertEqual(status["code"], "PARAVIEW_NOT_FOUND")
            res = run_paraview_smoke_safe()
            self.assertFalse(res["ok"])
            self.assertEqual(res["code"], "PARAVIEW_NOT_FOUND")

    def test_phase4_smoke_live_or_missing_path(self) -> None:
        of_ok = detect_openfoam()["ok"]
        pv_ok = detect_paraview()["ok"]
        with tempfile.TemporaryDirectory() as tmp:
            if of_ok and pv_ok:
                res = run_phase4_smoke(tmp)
                self.assertTrue(res["ok"])
                self.assertEqual(res["code"], "PHASE4_SMOKE_PASSED")
                self.assertEqual(res["paraview_openfoam_inspect"]["number_of_cells"], 16)
                self.assertIn("U", res["paraview_openfoam_inspect"]["field_names"])
                self.assertIn("p", res["paraview_openfoam_inspect"]["field_names"])
            else:
                res = run_phase4_smoke_safe(tmp)
                self.assertFalse(res["ok"])
                self.assertEqual(res["code"], "PHASE4_TOOLS_MISSING")

    def test_forced_missing_env_paths_never_skip(self) -> None:
        with (
            unittest.mock.patch(f"{OF}.shutil.which", return_value=None),
            unittest.mock.patch(f"{OF}._iter_standard_openfoam_roots", return_value=[]),
            unittest.mock.patch(f"{PV}.shutil.which", return_value=None),
            unittest.mock.patch.dict(
                os.environ,
                {
                    BLOCKMESH_ENV: "",
                    ICOFOAM_ENV: "",
                    OPENFOAM_DIR_ENV: "",
                    PVPYTHON_ENV: "",
                },
            ),
            tempfile.TemporaryDirectory() as tmp,
        ):
            self.assertEqual(detect_openfoam()["code"], "OPENFOAM_NOT_FOUND")
            self.assertEqual(detect_paraview()["code"], "PARAVIEW_NOT_FOUND")
            self.assertEqual(run_phase4_smoke_safe(tmp)["code"], "PHASE4_TOOLS_MISSING")


if __name__ == "__main__":
    unittest.main()
