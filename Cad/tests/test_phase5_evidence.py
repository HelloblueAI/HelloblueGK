"""Tests for Phase 5.1 automated benchmark evidence collection, provenance, and public reporting."""

from __future__ import annotations

import hashlib
import io
import json
import tempfile
import unittest.mock
from pathlib import Path

from hellobluegk_cad.__main__ import main
from hellobluegk_cad.calculix_solver import detect_calculix
from hellobluegk_cad.errors import CadError
from hellobluegk_cad.openfoam_cfd import detect_openfoam
from hellobluegk_cad.paraview_viz import detect_paraview
from hellobluegk_cad.phase5 import run_phase5_benchmarks, run_phase5_benchmarks_safe
from hellobluegk_cad.phase5_evidence import (
    EVIDENCE_SCHEMA_VERSION,
    audit_phase5_evidence,
    build_phase5_evidence_bundle,
    collect_benchmark_artifacts,
    collect_ci_provenance,
    collect_git_provenance,
    compute_file_sha256,
    render_phase5_markdown_report,
    verify_artifact_manifest,
    write_phase5_evidence_outputs,
)


def _make_synthetic_suite(base_dir: Path) -> dict:
    """Create a complete synthetic Phase 5 suite result backed by real files in base_dir."""
    tension_dir = base_dir / "fea_tension_bar"
    cantilever_dir = base_dir / "fea_cantilever_beam"
    cfd_dir = base_dir / "cfd_poiseuille_flow"
    for d in (
        tension_dir,
        cantilever_dir,
        cfd_dir / "system",
        cfd_dir / "constant",
        cfd_dir / "0",
        cfd_dir / "1",
    ):
        d.mkdir(parents=True, exist_ok=True)

    t_inp = tension_dir / "tension_bar.inp"
    t_dat = tension_dir / "tension_bar.dat"
    c_inp = cantilever_dir / "cantilever_beam.inp"
    c_dat = cantilever_dir / "cantilever_beam.dat"
    foam_file = cfd_dir / "case.foam"

    t_inp.write_text("*HEADING\ntension\n", encoding="utf-8")
    t_dat.write_text("displacements tension\n", encoding="utf-8")
    c_inp.write_text("*HEADING\ncantilever\n", encoding="utf-8")
    c_dat.write_text("displacements cantilever\n", encoding="utf-8")
    foam_file.write_text("", encoding="utf-8")

    for rel in (
        "system/blockMeshDict",
        "system/controlDict",
        "system/fvSchemes",
        "system/fvSolution",
        "constant/transportProperties",
        "0/U",
        "0/p",
        "1/U",
        "1/p",
        "log.blockMesh",
        "log.icoFoam",
    ):
        (cfd_dir / rel).write_text(f"synthetic {rel}\n", encoding="utf-8")

    return {
        "ok": True,
        "code": "PHASE5_BENCHMARKS_PASSED",
        "message": "Synthetic Phase 5 benchmarks passed.",
        "output_dir": str(base_dir),
        "calculix": {"ok": True, "code": "CALCULIX_AVAILABLE", "version": "2.21", "executable": "/usr/bin/ccx"},
        "openfoam": {"ok": True, "code": "OPENFOAM_AVAILABLE", "version": "1912", "blockmesh_executable": "/usr/bin/blockMesh", "icofoam_executable": "/usr/bin/icoFoam"},
        "paraview": {"ok": True, "code": "PARAVIEW_AVAILABLE", "version": "5.11.2", "pvpython_executable": "/usr/bin/pvpython"},
        "benchmarks": {
            "uniaxial_tension_bar": {
                "benchmark": "fea_uniaxial_tension_bar",
                "solver": "calculix",
                "ok": True,
                "measured": {"axial_elongation_mm": 0.04761905},
                "analytical": {"axial_elongation_mm": 0.0476190476},
                "relative_error": {"axial_elongation_mm": 5e-8},
                "tolerance": {"axial_elongation_mm": 0.01},
                "details": {
                    "solver_version": "2.21",
                    "inp_path": str(t_inp),
                    "dat_path": str(t_dat),
                },
            },
            "cantilever_beam": {
                "benchmark": "fea_cantilever_beam",
                "solver": "calculix",
                "ok": True,
                "measured": {"tip_deflection_mm": 1.51574},
                "analytical": {"tip_deflection_mm": 1.52678},
                "relative_error": {"tip_deflection_mm": 0.00723},
                "tolerance": {"tip_deflection_mm": 0.05},
                "details": {
                    "solver_version": "2.21",
                    "inp_path": str(c_inp),
                    "dat_path": str(c_dat),
                },
            },
            "planar_poiseuille_flow": {
                "benchmark": "cfd_planar_poiseuille_flow",
                "solver": "openfoam",
                "ok": True,
                "measured": {
                    "centerline_velocity_m_s": 0.746269,
                    "pressure_gradient_m_s2": 14.9254,
                    "velocity_profile_l2_error": 0.00232,
                },
                "analytical": {
                    "centerline_velocity_m_s": 0.75,
                    "pressure_gradient_m_s2": 15.0,
                },
                "relative_error": {
                    "centerline_velocity_m_s": 0.00498,
                    "pressure_gradient_m_s2": 0.00497,
                    "velocity_profile_l2": 0.00232,
                },
                "tolerance": {
                    "centerline_velocity_m_s": 0.05,
                    "pressure_gradient_m_s2": 0.05,
                    "velocity_profile_l2": 0.05,
                },
                "details": {
                    "solver_version": "1912",
                    "case_dir": str(cfd_dir),
                    "foam_file": str(foam_file),
                    "final_time": "1",
                },
            },
        },
    }


_CI_ENV = {
    "GITHUB_ACTIONS": "true",
    "GITHUB_REPOSITORY": "HelloblueAI/HelloblueGK",
    "GITHUB_WORKFLOW": "CAD Tests",
    "GITHUB_RUN_ID": "999999999",
    "GITHUB_RUN_ATTEMPT": "1",
    "GITHUB_JOB": "cad-tests",
    "GITHUB_SERVER_URL": "https://github.com",
    "GITHUB_SHA": "0123456789abcdef0123456789abcdef01234567",
    "GITHUB_REF": "refs/heads/main",
}


class Phase5EvidenceUnitTests(unittest.TestCase):
    def test_compute_file_sha256_and_missing_file_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "sample.txt"
            payload = b"hellobluegk-phase5-1-evidence\n"
            sample.write_bytes(payload)
            expected = hashlib.sha256(payload).hexdigest()
            self.assertEqual(compute_file_sha256(sample), expected)

            with self.assertRaises(CadError) as ctx:
                compute_file_sha256(Path(tmp) / "does-not-exist.dat")
            self.assertEqual(ctx.exception.code, "EVIDENCE_ARTIFACT_MISSING")

    def test_collect_ci_provenance_github_actions_and_local(self) -> None:
        ci = collect_ci_provenance(env=_CI_ENV)
        self.assertTrue(ci["is_ci"])
        self.assertEqual(ci["provider"], "github_actions")
        self.assertEqual(ci["repository"], "HelloblueAI/HelloblueGK")
        self.assertEqual(ci["run_id"], "999999999")
        self.assertEqual(
            ci["run_url"],
            "https://github.com/HelloblueAI/HelloblueGK/actions/runs/999999999",
        )

        local = collect_ci_provenance(env={})
        self.assertFalse(local["is_ci"])
        self.assertIsNone(local["provider"])
        self.assertIsNone(local["run_id"])
        self.assertIsNone(local["run_url"])

    def test_collect_git_provenance_without_git_repo_does_not_fabricate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            git_info = collect_git_provenance(repo_root=tmp, env={})
            self.assertIsNone(git_info["commit_sha"])
            self.assertIsNone(git_info["ref"])
            self.assertIsNone(git_info["dirty"])

            git_env = collect_git_provenance(repo_root=tmp, env=_CI_ENV)
            self.assertEqual(git_env["commit_sha"], _CI_ENV["GITHUB_SHA"])
            self.assertEqual(git_env["ref"], _CI_ENV["GITHUB_REF"])
            self.assertIsNone(git_env["dirty"])

    def test_build_bundle_complete_and_verify_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            suite = _make_synthetic_suite(base_dir)
            with unittest.mock.patch(
                "hellobluegk_cad.phase5_evidence._run_git_command",
                return_value="",
            ):
                bundle = build_phase5_evidence_bundle(
                    suite,
                    output_dir=base_dir,
                    repo_root=base_dir,
                    env=_CI_ENV,
                    generated_at_utc="2026-12-26T19:30:00Z",
                )
            self.assertEqual(bundle["schema_version"], EVIDENCE_SCHEMA_VERSION)
            self.assertTrue(bundle["ok"])
            self.assertEqual(bundle["generated_at_utc"], "2026-12-26T19:30:00Z")
            self.assertTrue(bundle["evidence_audit"]["complete"])
            self.assertEqual(bundle["evidence_audit"]["missing_evidence"], [])
            self.assertEqual(len(bundle["artifacts"]), 16)
            for art in bundle["artifacts"]:
                self.assertFalse(Path(art["relative_path"]).is_absolute())
                self.assertEqual(len(art["sha256"]), 64)

            check = verify_artifact_manifest(bundle["artifacts"], base_dir)
            self.assertTrue(check["ok"])
            self.assertEqual(check["verified_count"], 16)

            # Tamper with one file and verify mismatch detection
            tampered = base_dir / "fea_cantilever_beam" / "cantilever_beam.dat"
            tampered.write_text("tampered output\n", encoding="utf-8")
            bad_check = verify_artifact_manifest(bundle["artifacts"], base_dir)
            self.assertFalse(bad_check["ok"])
            self.assertEqual(len(bad_check["mismatched_files"]), 1)

            # Delete another file and verify missing file detection
            (base_dir / "fea_tension_bar" / "tension_bar.inp").unlink()
            missing_check = verify_artifact_manifest(bundle["artifacts"], base_dir)
            self.assertFalse(missing_check["ok"])
            self.assertIn("fea_tension_bar/tension_bar.inp", missing_check["missing_files"])

            # Path traversal entry is rejected
            escape_check = verify_artifact_manifest(
                [{"relative_path": "../escape.txt", "sha256": "0" * 64}],
                base_dir,
            )
            self.assertFalse(escape_check["ok"])
            self.assertEqual(
                escape_check["mismatched_files"][0]["reason"],
                "path_escapes_base_dir",
            )

            # A symlink must not satisfy a manifest entry for a different pathname
            target = base_dir / "fea_tension_bar" / "tension_bar.dat"
            target.write_text("real tension output\n", encoding="utf-8")
            alias = base_dir / "fea_tension_bar" / "alias.dat"
            alias.symlink_to(target.name)
            symlink_check = verify_artifact_manifest(
                [
                    {
                        "relative_path": "fea_tension_bar/alias.dat",
                        "sha256": compute_file_sha256(target),
                    }
                ],
                base_dir,
            )
            self.assertFalse(symlink_check["ok"])
            self.assertEqual(
                symlink_check["mismatched_files"][0]["reason"],
                "symlink_rejected",
            )

    def test_audit_flags_missing_evidence_and_dirty_tree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            suite = _make_synthetic_suite(base_dir)
            # Remove one expected artifact so collector flags it
            (base_dir / "fea_cantilever_beam" / "cantilever_beam.dat").unlink()
            with unittest.mock.patch(
                "hellobluegk_cad.phase5_evidence._run_git_command",
                side_effect=["deadbeef", "refs/heads/feat", " M Cad/src/phase5.py"],
            ):
                bundle = build_phase5_evidence_bundle(
                    suite,
                    output_dir=base_dir,
                    repo_root=base_dir,
                    env={},
                )
            audit = bundle["evidence_audit"]
            self.assertFalse(audit["complete"])
            missing = audit["missing_evidence"]
            self.assertIn("ci.run_id", missing)
            self.assertIn("ci.run_url", missing)
            self.assertIn("git.working_tree_dirty", missing)
            self.assertIn("artifacts.cantilever_beam.solver_output", missing)

        # Raw pre-5.1 benchmark JSON should flag all missing provenance fields
        raw_audit = audit_phase5_evidence({"benchmark": "fea_cantilever_beam", "ok": True})
        self.assertFalse(raw_audit["complete"])
        for key in ("generated_at_utc", "git.commit_sha", "ci.run_url", "environment", "benchmarks", "artifacts"):
            self.assertIn(key, raw_audit["missing_evidence"])

    def test_collect_benchmark_artifacts_handles_missing_benchmarks(self) -> None:
        artifacts, missing = collect_benchmark_artifacts({"ok": False})
        self.assertEqual(artifacts, [])
        self.assertEqual(missing, ["benchmarks"])

    def test_render_markdown_report_and_write_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            suite = _make_synthetic_suite(base_dir)
            with unittest.mock.patch(
                "hellobluegk_cad.phase5_evidence._run_git_command",
                return_value="",
            ):
                bundle = build_phase5_evidence_bundle(
                    suite,
                    output_dir=base_dir,
                    repo_root=base_dir,
                    env=_CI_ENV,
                    generated_at_utc="2026-12-26T19:30:00Z",
                )
            report = render_phase5_markdown_report(bundle)
            self.assertIn("# HelloblueGK Phase 5 Simulation Validation Report", report)
            self.assertIn("`cantilever_beam`", report)
            self.assertIn("https://github.com/HelloblueAI/HelloblueGK/actions/runs/999999999", report)
            self.assertIn("`COMPLETE`", report)
            self.assertIn("Artifact SHA-256 Checksums", report)

            json_path = base_dir / "nested" / "phase5-evidence.json"
            md_path = base_dir / "nested" / "phase5-benchmark-report.md"
            written = write_phase5_evidence_outputs(
                bundle,
                evidence_json_path=json_path,
                report_md_path=md_path,
            )
            self.assertEqual(Path(written["evidence_json"]), json_path)
            self.assertEqual(Path(written["report_md"]), md_path)
            loaded = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["schema_version"], EVIDENCE_SCHEMA_VERSION)
            self.assertIn("HelloblueGK Phase 5", md_path.read_text(encoding="utf-8"))


class Phase5EvidenceCliTests(unittest.TestCase):
    def test_cli_phase5_benchmarks_writes_evidence_and_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            suite = _make_synthetic_suite(base_dir)
            evidence_json = base_dir / "phase5-evidence.json"
            report_md = base_dir / "phase5-benchmark-report.md"
            buf = io.StringIO()
            with (
                unittest.mock.patch(
                    "hellobluegk_cad.__main__.run_phase5_benchmarks_safe",
                    return_value=suite,
                ),
                unittest.mock.patch("sys.stdout", buf),
            ):
                rc = main(
                    [
                        "phase5-benchmarks",
                        "--output",
                        str(base_dir),
                        "--evidence-json",
                        str(evidence_json),
                        "--report-md",
                        str(report_md),
                    ]
                )
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["artifact_count"], 16)
            self.assertTrue(evidence_json.is_file())
            self.assertTrue(report_md.is_file())

            # Now run phase5-report against the written evidence JSON and verify artifacts
            report_buf = io.StringIO()
            with unittest.mock.patch("sys.stdout", report_buf):
                rc2 = main(
                    [
                        "phase5-report",
                        "--evidence-json",
                        str(evidence_json),
                        "--verify-dir",
                        str(base_dir),
                    ]
                )
            self.assertEqual(rc2, 0)
            report_payload = json.loads(report_buf.getvalue())
            self.assertTrue(report_payload["ok"])
            self.assertTrue(report_payload["artifact_verification"]["ok"])

    def test_cli_phase5_report_missing_and_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with unittest.mock.patch("sys.stdout", buf):
                rc = main(
                    [
                        "phase5-report",
                        "--evidence-json",
                        str(Path(tmp) / "missing.json"),
                        "--verify-dir",
                        tmp,
                    ]
                )
            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(buf.getvalue())["code"], "EVIDENCE_FILE_NOT_FOUND")

            bad = Path(tmp) / "bad.json"
            bad.write_text("{not valid json", encoding="utf-8")
            buf2 = io.StringIO()
            with unittest.mock.patch("sys.stdout", buf2):
                rc2 = main(
                    [
                        "phase5-report",
                        "--evidence-json",
                        str(bad),
                        "--verify-dir",
                        tmp,
                    ]
                )
            self.assertEqual(rc2, 1)
            self.assertEqual(json.loads(buf2.getvalue())["code"], "EVIDENCE_JSON_INVALID")

    def test_cli_phase5_report_requires_verify_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            evidence = Path(tmp) / "phase5-evidence.json"
            evidence.write_text("{}", encoding="utf-8")
            with self.assertRaises(SystemExit) as raised:
                main(["phase5-report", "--evidence-json", str(evidence)])
            self.assertEqual(raised.exception.code, 2)

    def test_cli_phase5_report_fails_when_artifact_hash_mismatches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            suite = _make_synthetic_suite(base_dir)
            bundle = build_phase5_evidence_bundle(
                suite,
                output_dir=base_dir,
                repo_root=base_dir,
                env=_CI_ENV,
                generated_at_utc="2026-12-26T19:30:00Z",
            )
            evidence_json = base_dir / "phase5-evidence.json"
            write_phase5_evidence_outputs(bundle, evidence_json_path=evidence_json)
            (base_dir / "fea_cantilever_beam" / "cantilever_beam.dat").write_text(
                "tampered output\n",
                encoding="utf-8",
            )
            buf = io.StringIO()
            with unittest.mock.patch("sys.stdout", buf):
                rc = main(
                    [
                        "phase5-report",
                        "--evidence-json",
                        str(evidence_json),
                        "--verify-dir",
                        str(base_dir),
                    ]
                )
            self.assertEqual(rc, 1)
            payload = json.loads(buf.getvalue())
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["code"], "PHASE5_REPORT_FAILED")
            self.assertFalse(payload["artifact_verification"]["ok"])


class Phase5EvidenceLiveIntegrationTests(unittest.TestCase):
    def test_live_evidence_bundle_or_missing_tools_failure_path(self) -> None:
        """Run live Phase 5.1 evidence collection when solvers exist, or verify failure bundle when missing (never skipped)."""
        has_all = (
            detect_calculix().get("ok")
            and detect_openfoam().get("ok")
            and detect_paraview().get("ok")
        )
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            if has_all:
                suite = run_phase5_benchmarks(out_dir)
                bundle = build_phase5_evidence_bundle(suite, output_dir=out_dir)
                self.assertTrue(bundle["ok"])
                self.assertGreaterEqual(len(bundle["artifacts"]), 16)
                verify = verify_artifact_manifest(bundle["artifacts"], out_dir)
                self.assertTrue(verify["ok"])
                self.assertEqual(verify["verified_count"], len(bundle["artifacts"]))
                report = render_phase5_markdown_report(bundle)
                self.assertIn("`uniaxial_tension_bar`", report)
                self.assertIn("`cantilever_beam`", report)
                self.assertIn("`planar_poiseuille_flow`", report)
            else:
                suite = run_phase5_benchmarks_safe(out_dir)
                self.assertFalse(suite["ok"])
                bundle = build_phase5_evidence_bundle(suite, output_dir=out_dir)
                self.assertFalse(bundle["ok"])
                self.assertFalse(bundle["evidence_audit"]["complete"])
                self.assertIn("benchmarks", bundle["evidence_audit"]["missing_evidence"])


if __name__ == "__main__":
    unittest.main()
