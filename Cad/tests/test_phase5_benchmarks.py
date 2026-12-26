"""Tests for Phase 5 simulation validation benchmarks (CalculiX FEA + OpenFOAM/ParaView CFD)."""

from __future__ import annotations

import io
import json
import math
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from hellobluegk_cad.__main__ import main
from hellobluegk_cad.calculix_solver import CalculixRunResult, detect_calculix
from hellobluegk_cad.errors import CadError
from hellobluegk_cad.openfoam_cfd import detect_openfoam
from hellobluegk_cad.paraview_viz import detect_paraview
from hellobluegk_cad.phase5 import (
    DEFAULT_CANTILEVER_TOLERANCE,
    DEFAULT_POISEUILLE_TOLERANCE,
    DEFAULT_TENSION_TOLERANCE,
    analytical_cantilever_beam,
    analytical_poiseuille_flow,
    analytical_tension_bar,
    compute_relative_error,
    evaluate_benchmark_tolerances,
    generate_cantilever_beam_deck,
    generate_tension_bar_deck,
    parse_openfoam_scalar_field,
    parse_openfoam_vector_field,
    run_cfd_benchmarks,
    run_cfd_benchmarks_safe,
    run_cfd_poiseuille_benchmark,
    run_fea_benchmarks,
    run_fea_benchmarks_safe,
    run_fea_cantilever_benchmark,
    run_fea_tension_benchmark,
    run_phase5_benchmarks,
    run_phase5_benchmarks_safe,
    write_poiseuille_case,
)


class Phase5AnalyticalUnitTests(unittest.TestCase):
    def test_analytical_tension_bar_exact(self) -> None:
        res = analytical_tension_bar(
            force_n=10000.0,
            length_mm=100.0,
            width_mm=10.0,
            height_mm=10.0,
            youngs_modulus_mpa=210000.0,
            poisson_ratio=0.3,
        )
        self.assertAlmostEqual(res["area_mm2"], 100.0)
        self.assertAlmostEqual(res["axial_stress_mpa"], 100.0)
        self.assertAlmostEqual(res["axial_elongation_mm"], 100.0 / 2100.0, places=12)
        self.assertAlmostEqual(res["lateral_contraction_y_mm"], -1.0 / 700.0, places=12)
        self.assertAlmostEqual(res["lateral_contraction_z_mm"], -1.0 / 700.0, places=12)

    def test_analytical_tension_bar_rejects_invalid_inputs(self) -> None:
        with self.assertRaises(ValueError):
            analytical_tension_bar(force_n=0.0)
        with self.assertRaises(ValueError):
            analytical_tension_bar(poisson_ratio=0.5)
        with self.assertRaises(ValueError):
            analytical_tension_bar(poisson_ratio=-0.1)

    def test_analytical_cantilever_beam_exact(self) -> None:
        res = analytical_cantilever_beam(
            force_n=100.0,
            length_mm=200.0,
            width_mm=10.0,
            height_mm=10.0,
            youngs_modulus_mpa=210000.0,
            poisson_ratio=0.3,
        )
        expected_i = 10.0 * (10.0**3) / 12.0
        expected_eb = 100.0 * (200.0**3) / (3.0 * 210000.0 * expected_i)
        expected_g = 210000.0 / (2.0 * 1.3)
        expected_shear = 100.0 * 200.0 / ((5.0 / 6.0) * expected_g * 100.0)
        self.assertAlmostEqual(res["moment_of_inertia_mm4"], expected_i, places=10)
        self.assertAlmostEqual(res["euler_bernoulli_deflection_mm"], expected_eb, places=10)
        self.assertAlmostEqual(res["shear_deflection_mm"], expected_shear, places=10)
        self.assertAlmostEqual(
            res["tip_deflection_mm"], expected_eb + expected_shear, places=10
        )

    def test_analytical_cantilever_beam_rejects_invalid_inputs(self) -> None:
        with self.assertRaises(ValueError):
            analytical_cantilever_beam(length_mm=-10.0)
        with self.assertRaises(ValueError):
            analytical_cantilever_beam(shear_factor=0.0)

    def test_analytical_poiseuille_flow_exact(self) -> None:
        h = 0.02
        ys = [0.0, 0.25 * h, 0.5 * h, 0.75 * h, h]
        res = analytical_poiseuille_flow(
            ys, height_m=h, mean_velocity_m_s=0.5, kinematic_viscosity_m2_s=1.0e-3
        )
        self.assertAlmostEqual(res["centerline_velocity_m_s"], 0.75, places=12)
        self.assertAlmostEqual(res["pressure_gradient_m_s2"], 15.0, places=12)
        self.assertAlmostEqual(res["reynolds_number"], 10.0, places=12)
        prof = res["profile_u_m_s"]
        self.assertAlmostEqual(prof[0], 0.0, places=12)
        self.assertAlmostEqual(prof[2], 0.75, places=12)
        self.assertAlmostEqual(prof[4], 0.0, places=12)
        self.assertAlmostEqual(prof[1], prof[3], places=12)

    def test_analytical_poiseuille_rejects_invalid_inputs(self) -> None:
        with self.assertRaises(ValueError):
            analytical_poiseuille_flow([])
        with self.assertRaises(ValueError):
            analytical_poiseuille_flow([0.01], height_m=0.0)

    def test_relative_error_and_tolerance_evaluation(self) -> None:
        self.assertAlmostEqual(compute_relative_error(1.05, 1.0), 0.05, places=12)
        with self.assertRaises(ValueError):
            compute_relative_error(1.0, 0.0)
        with self.assertRaises(ValueError):
            compute_relative_error(math.nan, 1.0)

        ok_pass, errs_pass, viol_pass = evaluate_benchmark_tolerances(
            {"a": 1.25}, {"a": 1.0}, {"a": 0.25}
        )
        self.assertTrue(ok_pass)
        self.assertEqual(viol_pass, [])
        self.assertAlmostEqual(errs_pass["a"], 0.25, places=12)

        ok_fail, _, viol_fail = evaluate_benchmark_tolerances(
            {"a": 1.02}, {"a": 1.0}, {"a": 0.01}
        )
        self.assertFalse(ok_fail)
        self.assertEqual(len(viol_fail), 1)

        with self.assertRaises(ValueError):
            evaluate_benchmark_tolerances({"a": 1.0}, {"a": 1.0}, {"a": 0.0})
        with self.assertRaises(ValueError):
            evaluate_benchmark_tolerances({}, {"a": 1.0}, {"a": 0.01})


class Phase5GeneratorsAndParsersTests(unittest.TestCase):
    def test_generate_tension_bar_deck_force_balance(self) -> None:
        deck, meta = generate_tension_bar_deck(force_n=10000.0, nx=4, ny=2, nz=2)
        self.assertEqual(meta["element_type"], "C3D8")
        self.assertEqual(meta["element_count"], 16)
        self.assertEqual(meta["node_count"], 5 * 3 * 3)
        self.assertIn("*ELEMENT, TYPE=C3D8", deck)

        # Sum nodal forces in *CLOAD section
        in_cload = False
        total_force = 0.0
        for line in deck.splitlines():
            if line.startswith("*CLOAD"):
                in_cload = True
                continue
            if in_cload and line.startswith("*"):
                break
            if in_cload:
                total_force += float(line.split(",")[2])
        self.assertAlmostEqual(total_force, 10000.0, places=6)

        with self.assertRaises(ValueError):
            generate_tension_bar_deck(nx=0)

    def test_generate_cantilever_beam_deck_force_balance_and_line_width(self) -> None:
        deck, meta = generate_cantilever_beam_deck(force_n=100.0, nx=4, ny=2, nz=2)
        self.assertEqual(meta["element_type"], "C3D20R")
        self.assertEqual(meta["element_count"], 16)
        self.assertIn("*ELEMENT, TYPE=C3D20R", deck)

        # Verify no *ELEMENT line exceeds 16 comma-separated entries
        in_elem = False
        for line in deck.splitlines():
            if line.startswith("*ELEMENT"):
                in_elem = True
                continue
            if in_elem and line.startswith("*"):
                in_elem = False
            elif in_elem:
                entries = [p.strip() for p in line.split(",") if p.strip()]
                self.assertLessEqual(len(entries), 16)

        in_cload = False
        total_force = 0.0
        for line in deck.splitlines():
            if line.startswith("*CLOAD"):
                in_cload = True
                continue
            if in_cload and line.startswith("*"):
                break
            if in_cload:
                total_force += float(line.split(",")[2])
        self.assertAlmostEqual(total_force, -100.0, places=6)

        with self.assertRaises(ValueError):
            generate_cantilever_beam_deck(ny=0)

    def test_write_poiseuille_case_creates_expected_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            case_dir = Path(tmp) / "poiseuille"
            foam_file, meta = write_poiseuille_case(case_dir, nx=8, ny=6)
            self.assertTrue(foam_file.is_file())
            self.assertEqual(meta["cell_count"], 48)
            for rel in (
                "0/U",
                "0/p",
                "constant/transportProperties",
                "system/blockMeshDict",
                "system/controlDict",
                "system/fvSchemes",
                "system/fvSolution",
            ):
                self.assertTrue((case_dir / rel).is_file(), f"Missing {rel}")

            with self.assertRaises(ValueError):
                write_poiseuille_case(case_dir, nx=2, ny=6)

    def test_openfoam_field_parsers(self) -> None:
        vec_txt = """
internalField   nonuniform List<vector>
2
(
(0.5 0.0 0.0)
(0.75 -1e-5 0)
)
;
"""
        vecs = parse_openfoam_vector_field(vec_txt)
        self.assertEqual(len(vecs), 2)
        self.assertAlmostEqual(vecs[1][0], 0.75)

        sca_txt = """
internalField   nonuniform List<scalar>
3
(
1.5
0.75
0.0
)
;
"""
        scas = parse_openfoam_scalar_field(sca_txt)
        self.assertEqual(scas, [1.5, 0.75, 0.0])

        with self.assertRaises(ValueError):
            parse_openfoam_vector_field("internalField uniform (0 0 0);")
        with self.assertRaises(ValueError):
            parse_openfoam_vector_field(
                "internalField nonuniform List<vector> 3 ((1 0 0));"
            )
        with self.assertRaises(ValueError):
            parse_openfoam_scalar_field("internalField uniform 0;")
        with self.assertRaises(ValueError):
            parse_openfoam_scalar_field(
                "internalField nonuniform List<scalar> 3 (1.0 2.0);"
            )


class Phase5FailurePathTests(unittest.TestCase):
    def test_fea_tension_tolerance_violation_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dat_path = Path(tmp) / "fake.dat"
            # Write bad displacement values (10x too large) for all 99 nodes
            lines = ["displacements (vx,vy,vz) for set NALL and time 0.1000000E+01", ""]
            for nid in range(1, 100):
                lines.append(f" {nid:6d}  5.000000E-01 -1.000000E-02 -1.000000E-02")
            dat_path.write_text("\n".join(lines), encoding="utf-8")

            fake_run = CalculixRunResult(
                input_path=str(Path(tmp) / "tension_bar.inp"),
                job_name="tension_bar",
                output_dir=tmp,
                executable="/fake/ccx",
                returncode=0,
                job_finished=True,
                dat_path=str(dat_path),
                frd_path=str(Path(tmp) / "tension_bar.frd"),
                dat_bytes=128,
                frd_bytes=128,
                frd_version="2.23",
                displacement_count=99,
                max_displacement_magnitude=0.5,
            )
            with unittest.mock.patch(
                "hellobluegk_cad.phase5.run_calculix", return_value=fake_run
            ):
                with self.assertRaises(CadError) as ctx:
                    run_fea_tension_benchmark(tmp)
                self.assertEqual(ctx.exception.code, "BENCHMARK_TOLERANCE_EXCEEDED")

    def test_fea_tension_missing_displacements_raises_parse_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dat_path = Path(tmp) / "empty.dat"
            dat_path.write_text("no displacements here\n", encoding="utf-8")
            fake_run = CalculixRunResult(
                input_path=str(Path(tmp) / "tension_bar.inp"),
                job_name="tension_bar",
                output_dir=tmp,
                executable="/fake/ccx",
                returncode=0,
                job_finished=True,
                dat_path=str(dat_path),
                frd_path=str(Path(tmp) / "tension_bar.frd"),
                dat_bytes=128,
                frd_bytes=128,
                frd_version="2.23",
                displacement_count=0,
                max_displacement_magnitude=0,
            )
            with unittest.mock.patch(
                "hellobluegk_cad.phase5.run_calculix", return_value=fake_run
            ):
                with self.assertRaises(CadError) as ctx:
                    run_fea_tension_benchmark(tmp)
                self.assertEqual(ctx.exception.code, "BENCHMARK_PARSE_FAILED")

    def test_fea_cantilever_tolerance_violation_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dat_path = Path(tmp) / "fake_cant.dat"
            lines = ["displacements (vx,vy,vz) for set TIP and time 0.1000000E+01", ""]
            for nid in range(1, 400):
                lines.append(f" {nid:6d}  0.000000E+00 -9.900000E+00  0.000000E+00")
            dat_path.write_text("\n".join(lines), encoding="utf-8")

            fake_run = CalculixRunResult(
                input_path=str(Path(tmp) / "cantilever_beam.inp"),
                job_name="cantilever_beam",
                output_dir=tmp,
                executable="/fake/ccx",
                returncode=0,
                job_finished=True,
                dat_path=str(dat_path),
                frd_path=str(Path(tmp) / "cantilever_beam.frd"),
                dat_bytes=128,
                frd_bytes=128,
                frd_version="2.23",
                displacement_count=21,
                max_displacement_magnitude=9.9,
            )
            with unittest.mock.patch(
                "hellobluegk_cad.phase5.run_calculix", return_value=fake_run
            ):
                with self.assertRaises(CadError) as ctx:
                    run_fea_cantilever_benchmark(tmp)
                self.assertEqual(ctx.exception.code, "BENCHMARK_TOLERANCE_EXCEEDED")

    def test_cfd_benchmark_missing_tools_and_subprocess_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with unittest.mock.patch(
                "hellobluegk_cad.phase5.find_openfoam_executable", return_value=None
            ):
                with self.assertRaises(CadError) as ctx:
                    run_cfd_poiseuille_benchmark(tmp)
                self.assertEqual(ctx.exception.code, "OPENFOAM_NOT_FOUND")

            with (
                unittest.mock.patch(
                    "hellobluegk_cad.phase5.find_openfoam_executable",
                    side_effect=["/fake/blockMesh", "/fake/icoFoam"],
                ),
                unittest.mock.patch(
                    "hellobluegk_cad.phase5.detect_openfoam",
                    return_value={"ok": True, "version": "1912"},
                ),
                unittest.mock.patch(
                    "hellobluegk_cad.phase5.subprocess.run",
                    side_effect=subprocess.TimeoutExpired(cmd="blockMesh", timeout=1),
                ),
            ):
                with self.assertRaises(CadError) as ctx:
                    run_cfd_poiseuille_benchmark(tmp, timeout_seconds=1.0)
                self.assertEqual(ctx.exception.code, "OPENFOAM_TIMEOUT")

            bm_ok = subprocess.CompletedProcess(
                args=["blockMesh"], returncode=0, stdout="nCells: 800\nEnd\n", stderr=""
            )
            ico_fail = subprocess.CompletedProcess(
                args=["icoFoam"],
                returncode=1,
                stdout="--> FOAM FATAL ERROR: test divergence\n",
                stderr="",
            )
            with (
                unittest.mock.patch(
                    "hellobluegk_cad.phase5.find_openfoam_executable",
                    side_effect=["/fake/blockMesh", "/fake/icoFoam"],
                ),
                unittest.mock.patch(
                    "hellobluegk_cad.phase5.detect_openfoam",
                    return_value={"ok": True, "version": "1912"},
                ),
                unittest.mock.patch(
                    "hellobluegk_cad.phase5.subprocess.run",
                    side_effect=[bm_ok, ico_fail],
                ),
            ):
                with self.assertRaises(CadError) as ctx:
                    run_cfd_poiseuille_benchmark(tmp)
                self.assertEqual(ctx.exception.code, "OPENFOAM_SOLVE_FAILED")

    def test_safe_wrappers_report_missing_tools_cleanly(self) -> None:
        missing_ccx = {"ok": False, "code": "CALCULIX_NOT_FOUND"}
        missing_of = {"ok": False, "code": "OPENFOAM_NOT_FOUND"}
        missing_pv = {"ok": False, "code": "PARAVIEW_NOT_FOUND"}

        with unittest.mock.patch(
            "hellobluegk_cad.phase5.detect_calculix", return_value=missing_ccx
        ):
            res_fea = run_fea_benchmarks_safe()
            self.assertFalse(res_fea["ok"])
            self.assertEqual(res_fea["code"], "CALCULIX_NOT_FOUND")

        with (
            unittest.mock.patch(
                "hellobluegk_cad.phase5.detect_openfoam", return_value=missing_of
            ),
            unittest.mock.patch(
                "hellobluegk_cad.phase5.detect_paraview", return_value=missing_pv
            ),
        ):
            res_cfd = run_cfd_benchmarks_safe()
            self.assertFalse(res_cfd["ok"])
            self.assertEqual(res_cfd["code"], "PHASE5_CFD_TOOLS_MISSING")

        with (
            unittest.mock.patch(
                "hellobluegk_cad.phase5.detect_calculix", return_value=missing_ccx
            ),
            unittest.mock.patch(
                "hellobluegk_cad.phase5.detect_openfoam", return_value=missing_of
            ),
            unittest.mock.patch(
                "hellobluegk_cad.phase5.detect_paraview", return_value=missing_pv
            ),
        ):
            res_all = run_phase5_benchmarks_safe()
            self.assertFalse(res_all["ok"])
            self.assertEqual(res_all["code"], "PHASE5_TOOLS_MISSING")


class Phase5LiveBenchmarksTests(unittest.TestCase):
    def test_live_fea_benchmarks_or_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            if detect_calculix()["ok"]:
                res = run_fea_benchmarks(tmp)
                self.assertTrue(res["ok"])
                self.assertEqual(res["code"], "FEA_BENCHMARKS_PASSED")
                tension = res["benchmarks"]["uniaxial_tension_bar"]
                cantilever = res["benchmarks"]["cantilever_beam"]
                self.assertTrue(tension["ok"])
                self.assertTrue(cantilever["ok"])
                for err in tension["relative_error"].values():
                    self.assertLessEqual(err, DEFAULT_TENSION_TOLERANCE)
                self.assertLessEqual(
                    cantilever["relative_error"]["tip_deflection_mm"],
                    DEFAULT_CANTILEVER_TOLERANCE,
                )
            else:
                with self.assertRaises(CadError) as ctx:
                    run_fea_benchmarks(tmp)
                self.assertEqual(ctx.exception.code, "CALCULIX_NOT_FOUND")

    def test_live_cfd_benchmark_or_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            if detect_openfoam()["ok"] and detect_paraview()["ok"]:
                res = run_cfd_benchmarks(tmp)
                self.assertTrue(res["ok"])
                self.assertEqual(res["code"], "CFD_BENCHMARKS_PASSED")
                poiseuille = res["benchmarks"]["planar_poiseuille_flow"]
                self.assertTrue(poiseuille["ok"])
                for err in poiseuille["relative_error"].values():
                    self.assertLessEqual(err, DEFAULT_POISEUILLE_TOLERANCE)
                pv = poiseuille["details"]["paraview_inspect"]
                self.assertTrue(pv["ok"])
                self.assertEqual(pv["number_of_cells"], 800)
                self.assertIn("U", pv["field_names"])
                self.assertIn("p", pv["field_names"])
            else:
                with self.assertRaises(CadError) as ctx:
                    run_cfd_benchmarks(tmp)
                self.assertEqual(ctx.exception.code, "PHASE5_CFD_TOOLS_MISSING")

    def test_live_phase5_cli_or_missing(self) -> None:
        all_present = (
            detect_calculix()["ok"]
            and detect_openfoam()["ok"]
            and detect_paraview()["ok"]
        )
        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with unittest.mock.patch("sys.stdout", buf):
                exit_code = main(["phase5-benchmarks", "--output", tmp])
            payload = json.loads(buf.getvalue())
            if all_present:
                self.assertEqual(exit_code, 0)
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["code"], "PHASE5_BENCHMARKS_PASSED")
                self.assertEqual(
                    set(payload["benchmarks"].keys()),
                    {
                        "uniaxial_tension_bar",
                        "cantilever_beam",
                        "planar_poiseuille_flow",
                    },
                )
            else:
                self.assertEqual(exit_code, 1)
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["code"], "PHASE5_TOOLS_MISSING")


if __name__ == "__main__":
    unittest.main()
