"""Comprehensive tests for GK Guardian Phase 1 (correct, incomplete, corrupted, contradictory)."""

from __future__ import annotations

import copy
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

from gk_guardian import (
    EVIDENCE_PHYSICAL,
    EVIDENCE_SIMULATED,
    VERDICT_FAILED,
    VERDICT_INCOMPLETE,
    VERDICT_VERIFIED,
    render_json_report,
    render_markdown_report,
    verify_report_data,
    verify_report_file,
)
from gk_guardian.checks import is_ephemeral_path
from gk_guardian.report import UnsafeOutputPathError, write_report_output
from gk_guardian.__main__ import main as cli_main

GUARDIAN_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_JSON = GUARDIAN_ROOT / "examples" / "cantilever_beam_phase5_ci.json"
EXAMPLE_REPORT_MD = GUARDIAN_ROOT / "examples" / "cantilever_beam_guardian_report.md"

VALID_SHA = "e462b5a1234567890abcdef1234567890abcdef1"
VALID_CI_URL = "https://github.com/HelloblueAI/HelloblueGK/actions/runs/51993897695"
VALID_TIMESTAMP = "2026-12-26T19:01:00Z"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_complete_bundle(tmp_dir: Path) -> dict[str, object]:
    """Create a complete, verified Phase 5.1-shaped bundle with real local artifacts."""
    inp_rel = "fea_cantilever_beam/cantilever_beam.inp"
    dat_rel = "fea_cantilever_beam/cantilever_beam.dat"
    inp_bytes = b"*HEADING\nCantilever Beam Input\n"
    dat_bytes = b"displacements (vx,vy,vz) for set NALL\n"

    inp_file = tmp_dir / inp_rel
    dat_file = tmp_dir / dat_rel
    inp_file.parent.mkdir(parents=True, exist_ok=True)
    inp_file.write_bytes(inp_bytes)
    dat_file.write_bytes(dat_bytes)

    return {
        "schema_version": "1.0.0",
        "ok": True,
        "evidence_type": "simulated",
        "generated_at_utc": VALID_TIMESTAMP,
        "git": {
            "commit_sha": VALID_SHA,
            "ref": "refs/heads/main",
            "dirty": False,
        },
        "ci": {
            "is_ci": True,
            "provider": "github_actions",
            "repository": "HelloblueAI/HelloblueGK",
            "workflow": "CAD Tests",
            "run_id": "51993897695",
            "run_url": VALID_CI_URL,
            "job": "cad-tests",
        },
        "environment": {
            "os": "Linux",
            "os_release": "6.8.0",
            "machine": "x86_64",
            "python_version": "3.12.8",
        },
        "benchmarks": {
            "cantilever_beam": {
                "benchmark": "fea_cantilever_beam",
                "solver": "calculix",
                "ok": True,
                "measured": {"tip_deflection_mm": 1.5157402857142857},
                "analytical": {"tip_deflection_mm": 1.5267809523809523},
                "relative_error": {"tip_deflection_mm": 0.007231336394031659},
                "tolerance": {"tip_deflection_mm": 0.05},
                "units": {"tip_deflection_mm": "mm"},
                "details": {
                    "solver_version": "2.21",
                    "element_type": "C3D20R",
                    "node_count": 321,
                    "element_count": 40,
                    "euler_bernoulli_deflection_mm": 1.5238095238095237,
                    "shear_deflection_mm": 0.0029714285714285715,
                    "runtime_seconds": 0.0199,
                    "violations": [],
                },
            }
        },
        "artifacts": [
            {
                "benchmark": "cantilever_beam",
                "role": "solver_input",
                "path": inp_rel,
                "size_bytes": len(inp_bytes),
                "sha256": _sha256_bytes(inp_bytes),
            },
            {
                "benchmark": "cantilever_beam",
                "role": "solver_output",
                "path": dat_rel,
                "size_bytes": len(dat_bytes),
                "sha256": _sha256_bytes(dat_bytes),
            },
        ],
    }


# Fixed auditor criteria for tests whose subject is otherwise passing verification.
_CANTILEVER_CRITERIA = {
    "cantilever_beam": {
        "tip_deflection_mm": {"expected_unit": "mm", "max_relative_error": 0.05},
    }
}
_FULL_BUNDLE_CRITERIA = {
    **_CANTILEVER_CRITERIA,
    "uniaxial_tension_bar": {
        "axial_elongation_mm": {"expected_unit": "mm", "max_relative_error": 0.01},
        "lateral_contraction_y_mm": {"expected_unit": "mm", "max_relative_error": 0.01},
        "lateral_contraction_z_mm": {"expected_unit": "mm", "max_relative_error": 0.01},
    },
    "planar_poiseuille_flow": {
        "centerline_velocity_m_s": {"expected_unit": "m/s", "max_relative_error": 0.05},
        "pressure_gradient_m_s2": {"expected_unit": "m/s^2", "max_relative_error": 0.05},
        "velocity_profile_l2": {"expected_unit": "dimensionless", "max_relative_error": 0.05},
    },
}


def _auditor_policy(full: bool = False) -> dict:
    """Return a fresh, independent auditor policy for the standard test bundles."""
    return {
        "acceptance_criteria": copy.deepcopy(
            _FULL_BUNDLE_CRITERIA if full else _CANTILEVER_CRITERIA
        )
    }


class TestGuardianCorrectReports(unittest.TestCase):
    """Tests for complete, valid reports that pass all independent checks."""

    def test_complete_evidence_bundle_passes_and_requires_human_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            report = verify_report_data(bundle, artifacts_dir=tmp_path, policy=_auditor_policy())

        self.assertEqual(report.verdict, VERDICT_VERIFIED)
        self.assertTrue(report.independent_math_ok)
        self.assertEqual(len(report.failed), 0)
        self.assertEqual(len(report.missing), 0)
        self.assertEqual(report.evidence_classification.classification, EVIDENCE_SIMULATED)
        self.assertFalse(report.evidence_classification.is_physical_measurement)
        self.assertGreaterEqual(len(report.human_review), 2)
        review_codes = {f.code for f in report.human_review}
        self.assertIn("SIMULATION_NOT_PHYSICAL", review_codes)
        self.assertIn("ENGINEERING_DOMAIN_REVIEW", review_codes)

    def test_physical_measurement_report_classified_distinctly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            csv_bytes = b"time_s,thrust_n\n0.0,100.0\n"
            csv_file = tmp_path / "run01.csv"
            csv_file.write_bytes(csv_bytes)

            payload = {
                "benchmark": "static_fire_load_cell",
                "evidence_type": "physical_measurement",
                "ok": True,
                "generated_at_utc": VALID_TIMESTAMP,
                "git": {"commit_sha": VALID_SHA, "dirty": False},
                "ci": {"run_url": VALID_CI_URL},
                "environment": {
                    "os": "Linux",
                    "machine": "x86_64",
                    "python_version": "3.12.8",
                },
                "measured": {"peak_thrust_n": 1002.0},
                "analytical": {"peak_thrust_n": 1000.0},
                "relative_error": {"peak_thrust_n": 0.002},
                "tolerance": {"peak_thrust_n": 0.05},
                "units": {"peak_thrust_n": "N"},
                "details": {
                    "solver": "daq_capture",
                    "solver_version": "1.0",
                    "sensor": "LC-500",
                    "calibration_id": "CAL-2026-12",
                    "test_stand": "Stand-A",
                    "violations": [],
                },
                "artifacts": [
                    {
                        "benchmark": "static_fire_load_cell",
                        "role": "raw_telemetry",
                        "path": "run01.csv",
                        "size_bytes": len(csv_bytes),
                        "sha256": _sha256_bytes(csv_bytes),
                    }
                ],
            }
            # No simulation-only solver; hybrid because analytical + physical signals coexist
            payload["details"].pop("solver")
            payload["details"].pop("solver_version")
            payload["analytical"] = {"peak_thrust_n": 1000.0}
            report = verify_report_data(payload, artifacts_dir=tmp_path)

        # Even with analytical comparison, explicit physical_measurement with sensor metadata
        # must not be falsely flagged as contradictory when physical signals are present.
        self.assertEqual(report.evidence_classification.classification, EVIDENCE_PHYSICAL)
        self.assertTrue(report.evidence_classification.is_physical_measurement)
        self.assertIn("PHYSICAL_CALIBRATION_REVIEW", {f.code for f in report.human_review})

    def test_dirty_git_tree_triggers_human_review_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            bundle["git"]["dirty"] = True  # type: ignore[index]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)

        self.assertIn("DIRTY_WORKING_TREE", {f.code for f in report.human_review})


class TestGuardianIncompleteReports(unittest.TestCase):
    """Tests for incomplete reports including the real Phase 5 cantilever beam CI JSON."""

    def test_real_cantilever_beam_demo_json_flags_missing_evidence(self) -> None:
        self.assertTrue(EXAMPLE_JSON.is_file(), f"Missing fixture: {EXAMPLE_JSON}")
        report = verify_report_file(EXAMPLE_JSON)

        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertTrue(report.claimed_overall_ok)
        self.assertTrue(report.independent_math_ok)
        self.assertEqual(len(report.failed), 0)
        self.assertEqual(report.evidence_classification.classification, EVIDENCE_SIMULATED)
        self.assertFalse(report.evidence_classification.is_physical_measurement)

        missing_codes = {f.code for f in report.missing}
        expected_missing = {
            "MISSING_COMMIT_SHA",
            "MISSING_CI_RUN_URL",
            "MISSING_TIMESTAMP",
            "MISSING_HOST_ENVIRONMENT",
            "MISSING_ARTIFACT_MANIFEST",
            "EPHEMERAL_SOURCE_ARTIFACT",
            "MISSING_EVIDENCE_TYPE",
            "MISSING_AUDITOR_ACCEPTANCE_CRITERIA",
        }
        self.assertTrue(expected_missing.issubset(missing_codes))

        passed_codes = {f.code for f in report.passed}
        self.assertNotIn("METRIC_VERIFIED", passed_codes)
        self.assertIn("DECOMPOSITION_CONSISTENT", passed_codes)
        self.assertIn("PROVENANCE_SOLVER_VERSION", passed_codes)

    def test_missing_units_detected_for_unitless_metric_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
            bench["measured"] = {"deflection": 1.5}
            bench["analytical"] = {"deflection": 1.5}
            bench["relative_error"] = {"deflection": 0.0}
            bench["tolerance"] = {"deflection": 0.05}
            bench["units"] = {}
            bench["details"].pop("euler_bernoulli_deflection_mm")
            bench["details"].pop("shear_deflection_mm")

            report = verify_report_data(bundle, artifacts_dir=tmp_path)

        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn("MISSING_UNIT", {f.code for f in report.missing})

    def test_short_commit_sha_flagged_as_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            bundle["git"]["commit_sha"] = "e462b5a"  # type: ignore[index]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)

        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn("SHORT_COMMIT_SHA", {f.code for f in report.missing})

    def test_artifacts_unverified_when_dir_not_supplied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            report = verify_report_data(bundle, artifacts_dir=None)

        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn("ARTIFACT_NOT_LOCALLY_VERIFIED", {f.code for f in report.missing})

    def test_missing_artifact_file_on_disk_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            (tmp_path / "fea_cantilever_beam/cantilever_beam.dat").unlink()
            report = verify_report_data(bundle, artifacts_dir=tmp_path)

        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn("UNAVAILABLE_ARTIFACT_FILE", {f.code for f in report.missing})


class TestGuardianCorruptedReports(unittest.TestCase):
    """Tests for malformed, non-numeric, tampered, and unsafe inputs."""

    def test_invalid_json_file_handled_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_file = Path(tmp) / "broken.json"
            bad_file.write_text("{not valid json", encoding="utf-8")
            report = verify_report_file(bad_file)

        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("CORRUPTED_JSON", {f.code for f in report.failed})

    def test_missing_file_handled_safely(self) -> None:
        report = verify_report_file("/nonexistent/path/to/report.json")
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("REPORT_FILE_NOT_FOUND", {f.code for f in report.failed})

    def test_non_object_json_root_rejected(self) -> None:
        report = verify_report_data([1, 2, 3])
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("CORRUPTED_JSON_ROOT", {f.code for f in report.failed})

    def test_nan_and_string_numbers_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
            bench["measured"]["tip_deflection_mm"] = float("nan")
            bench["tolerance"]["tip_deflection_mm"] = -0.05
            report = verify_report_data(bundle, artifacts_dir=tmp_path)

        failed_codes = {f.code for f in report.failed}
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("CORRUPTED_MEASURED_VALUE", failed_codes)
        self.assertIn("CORRUPTED_TOLERANCE", failed_codes)

    def test_zero_analytical_baseline_with_nonzero_measured_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
            bench["analytical"]["tip_deflection_mm"] = 0.0
            bench["details"].pop("euler_bernoulli_deflection_mm")
            bench["details"].pop("shear_deflection_mm")
            report = verify_report_data(bundle, artifacts_dir=tmp_path)

        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("ZERO_ANALYTICAL_BASELINE", {f.code for f in report.failed})

    def test_tampered_artifact_sha256_mismatch_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            # Tamper with file content keeping exact same byte length
            dat_file = tmp_path / "fea_cantilever_beam/cantilever_beam.dat"
            original = dat_file.read_bytes()
            dat_file.write_bytes(b"X" * len(original))

            report = verify_report_data(bundle, artifacts_dir=tmp_path)

        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("ARTIFACT_SHA256_MISMATCH", {f.code for f in report.failed})

    def test_artifact_path_traversal_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            bundle["artifacts"][0]["path"] = "../outside.inp"  # type: ignore[index]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)

        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("UNSAFE_ARTIFACT_PATH", {f.code for f in report.failed})

    def test_corrupted_provenance_fields_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            bundle["git"]["commit_sha"] = "not-a-valid-sha!"  # type: ignore[index]
            bundle["ci"]["run_url"] = "ftp://invalid"  # type: ignore[index]
            bundle["generated_at_utc"] = "2026-12-26T19:01:00"  # naive (no tz)
            report = verify_report_data(bundle, artifacts_dir=tmp_path)

        failed_codes = {f.code for f in report.failed}
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("CORRUPTED_COMMIT_SHA", failed_codes)
        self.assertIn("CORRUPTED_CI_RUN_URL", failed_codes)
        self.assertIn("AMBIGUOUS_TIMESTAMP_TIMEZONE", failed_codes)


class TestGuardianContradictoryReports(unittest.TestCase):
    """Tests ensuring Guardian never blindly trusts ok: true or inconsistent claims."""

    def test_ok_true_when_error_exceeds_tolerance_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
            # 15% error against 5% tolerance, yet report claims ok: true
            bench["measured"]["tip_deflection_mm"] = 1.755798095238095
            bench["relative_error"]["tip_deflection_mm"] = (
                abs(bench["measured"]["tip_deflection_mm"] - bench["analytical"]["tip_deflection_mm"])
                / abs(bench["analytical"]["tip_deflection_mm"])
            )
            bench["ok"] = True
            bundle["ok"] = True

            report = verify_report_data(bundle, artifacts_dir=tmp_path)

        failed_codes = {f.code for f in report.failed}
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertFalse(report.independent_math_ok)
        self.assertIn("TOLERANCE_EXCEEDED", failed_codes)
        self.assertIn("CONTRADICTORY_OK_TRUE", failed_codes)
        self.assertIn("CONTRADICTORY_OVERALL_OK_TRUE", failed_codes)

    def test_reported_relative_error_disagrees_with_recomputed_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
            # Fabricate a falsely tiny reported relative_error
            bench["relative_error"]["tip_deflection_mm"] = 0.0001
            report = verify_report_data(bundle, artifacts_dir=tmp_path)

        failed_codes = {f.code for f in report.failed}
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("REPORTED_ERROR_MISMATCH", failed_codes)
        self.assertIn("CONTRADICTORY_OK_TRUE", failed_codes)

    def test_ok_true_with_nonempty_violations_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
            bench["details"]["violations"] = ["mesh quality below threshold"]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)

        failed_codes = {f.code for f in report.failed}
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("REPORTED_VIOLATIONS_PRESENT", failed_codes)
        self.assertIn("CONTRADICTORY_OK_TRUE", failed_codes)

    def test_decomposition_mismatch_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
            bench["details"]["shear_deflection_mm"] = 0.500  # breaks EB + shear == analytical
            report = verify_report_data(bundle, artifacts_dir=tmp_path)

        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("DECOMPOSITION_MISMATCH", {f.code for f in report.failed})

    def test_ok_false_when_all_metrics_pass_flagged_as_contradiction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
            bench["ok"] = False
            bundle["ok"] = False
            report = verify_report_data(bundle, artifacts_dir=tmp_path)

        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("CONTRADICTORY_OK_FALSE", {f.code for f in report.failed})

    def test_unit_conflict_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
            bench["units"]["tip_deflection_mm"] = "in"
            report = verify_report_data(bundle, artifacts_dir=tmp_path)

        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("UNIT_CONFLICT", {f.code for f in report.failed})

    def test_simulated_report_claiming_physical_measurement_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            bundle["evidence_type"] = "physical_measurement"
            report = verify_report_data(bundle, artifacts_dir=tmp_path)

        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertTrue(report.evidence_classification.contradiction)
        self.assertIn("CONTRADICTORY_EVIDENCE_TYPE", {f.code for f in report.failed})


class TestGuardianCLIAndIndependence(unittest.TestCase):
    """Tests for CLI output, exit codes, read-only guarantee, and provider independence."""

    def test_cli_cantilever_demo_exit_code_readonly_and_example_sync(self) -> None:
        before_bytes = EXAMPLE_JSON.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            json_out = Path(tmp) / "out.json"
            md_out = Path(tmp) / "out.md"
            buf = io.StringIO()
            old_stdout = sys.stdout
            try:
                sys.stdout = buf
                rc = cli_main(
                    [
                        "verify",
                        str(EXAMPLE_JSON),
                        "--json-out",
                        str(json_out),
                        "--md-out",
                        str(md_out),
                    ]
                )
            finally:
                sys.stdout = old_stdout

            self.assertEqual(rc, 2)
            self.assertEqual(EXAMPLE_JSON.read_bytes(), before_bytes)

            parsed_json = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(parsed_json["verdict"], VERDICT_INCOMPLETE)
            self.assertTrue(parsed_json["independent_math_ok"])

            md_text = md_out.read_text(encoding="utf-8")
            self.assertIn("# GK Guardian Verification Report", md_text)
            self.assertIn("## What Passed", md_text)
            self.assertIn("## What Failed", md_text)
            self.assertIn("## What Is Missing", md_text)
            self.assertIn("## What Requires Human Review", md_text)
            self.assertIn("## Documented Limitations", md_text)

        # Verify checked-in example Markdown report stays in sync with relative path invocation
        rel_report = verify_report_file(
            EXAMPLE_JSON.relative_to(GUARDIAN_ROOT.parent)
        )
        expected_md = render_markdown_report(rel_report)
        self.assertEqual(EXAMPLE_REPORT_MD.read_text(encoding="utf-8"), expected_md)

    def test_cli_exit_codes_for_verified_and_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            ok_file = tmp_path / "ok.json"
            ok_file.write_text(json.dumps(bundle), encoding="utf-8")

            bad_bundle = copy.deepcopy(bundle)
            bad_bundle["benchmarks"]["cantilever_beam"]["ok"] = False  # type: ignore[index]
            bad_file = tmp_path / "bad.json"
            bad_file.write_text(json.dumps(bad_bundle), encoding="utf-8")

            policy_file = tmp_path / "auditor_policy.json"
            policy_file.write_text(json.dumps(_auditor_policy()), encoding="utf-8")

            old_stdout = sys.stdout
            try:
                sys.stdout = io.StringIO()
                rc_ok = cli_main(
                    [
                        "verify",
                        str(ok_file),
                        "--artifacts-dir",
                        str(tmp_path),
                        "--policy",
                        str(policy_file),
                        "--format",
                        "json",
                    ]
                )
                rc_bad = cli_main(
                    [
                        "verify",
                        str(bad_file),
                        "--artifacts-dir",
                        str(tmp_path),
                        "--policy",
                        str(policy_file),
                        "--format",
                        "json",
                    ]
                )
            finally:
                sys.stdout = old_stdout

        self.assertEqual(rc_ok, 0)
        self.assertEqual(rc_bad, 1)

    def test_json_and_markdown_renderers_produce_valid_output(self) -> None:
        report = verify_report_file(EXAMPLE_JSON)
        parsed = json.loads(render_json_report(report))
        self.assertEqual(parsed["verdict"], VERDICT_INCOMPLETE)
        md = render_markdown_report(report)
        self.assertIn("INCOMPLETE_EVIDENCE", md)

    def test_guardian_does_not_import_simulation_provider_package(self) -> None:
        self.assertNotIn("hellobluegk_cad", sys.modules)


if __name__ == "__main__":
    unittest.main()


class TestGuardianPhase11MalformedEntries(unittest.TestCase):
    """Phase 1.1: malformed benchmark and artifact entries must be reported, never skipped."""

    def _bundle(self, tmp_path: Path) -> dict[str, object]:
        return _make_complete_bundle(tmp_path)

    def test_malformed_entries_in_benchmarks_dict_fail(self) -> None:
        for bad in (None, "cantilever", 7, [1, 2], True, 1.5):
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                bundle = self._bundle(tmp_path)
                bundle["benchmarks"]["broken"] = bad  # type: ignore[index]
                report = verify_report_data(bundle, artifacts_dir=tmp_path)
                self.assertEqual(report.verdict, VERDICT_FAILED)
                self.assertIn("MALFORMED_BENCHMARK_ENTRY", {f.code for f in report.failed})

    def test_malformed_entries_in_benchmarks_list_fail(self) -> None:
        for bad in (None, "cantilever", 3, [], False):
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                bundle = self._bundle(tmp_path)
                valid = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
                bundle["benchmarks"] = [copy.deepcopy(valid), bad]
                report = verify_report_data(bundle, artifacts_dir=tmp_path)
                self.assertEqual(report.verdict, VERDICT_FAILED)
                failed = [f for f in report.failed if f.code == "MALFORMED_BENCHMARK_ENTRY"]
                self.assertEqual(len(failed), 1)
                self.assertEqual(failed[0].subject, "benchmarks[1]")

    def test_non_container_benchmarks_value_fails(self) -> None:
        for bad in ("cantilever_beam", 42, None, True):
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                bundle = self._bundle(tmp_path)
                bundle["benchmarks"] = bad
                report = verify_report_data(bundle, artifacts_dir=tmp_path)
                self.assertEqual(report.verdict, VERDICT_FAILED)
                self.assertIn("MALFORMED_BENCHMARKS_CONTAINER", {f.code for f in report.failed})

    def test_empty_benchmark_entry_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = self._bundle(tmp_path)
            bundle["benchmarks"]["empty"] = {}  # type: ignore[index]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("MALFORMED_BENCHMARK_ENTRY", {f.code for f in report.failed})

    def test_malformed_artifact_entries_fail(self) -> None:
        for bad in (None, "fea_cantilever_beam/cantilever_beam.inp", 1, ["x"]):
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                bundle = self._bundle(tmp_path)
                bundle["artifacts"].append(bad)  # type: ignore[union-attr]
                report = verify_report_data(bundle, artifacts_dir=tmp_path)
                self.assertEqual(report.verdict, VERDICT_FAILED)
                self.assertIn("MALFORMED_ARTIFACT_ENTRY", {f.code for f in report.failed})

    def test_malformed_artifacts_container_fails(self) -> None:
        for bad in ({"path": "x"}, "artifacts", 5):
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                bundle = self._bundle(tmp_path)
                bundle["artifacts"] = bad
                report = verify_report_data(bundle, artifacts_dir=tmp_path)
                self.assertEqual(report.verdict, VERDICT_FAILED)
                self.assertIn("MALFORMED_ARTIFACTS_CONTAINER", {f.code for f in report.failed})


def _with_source_refs(bundle: dict[str, object]) -> dict[str, object]:
    bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
    bench["details"]["inp_path"] = "fea_cantilever_beam/cantilever_beam.inp"
    bench["details"]["dat_path"] = "fea_cantilever_beam/cantilever_beam.dat"
    return bundle


class TestGuardianPhase11SourceArtifactCoverage(unittest.TestCase):
    """Phase 1.1: missing or unaccounted referenced source files block a verified verdict."""

    def test_referenced_sources_covered_by_verified_manifest_still_verify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _with_source_refs(_make_complete_bundle(tmp_path))
            report = verify_report_data(bundle, artifacts_dir=tmp_path, policy=_auditor_policy())
        self.assertEqual(report.verdict, VERDICT_VERIFIED)
        self.assertIn("SOURCE_ARTIFACT_ACCOUNTED", {f.code for f in report.passed})

    def test_omitted_referenced_source_blocks_verified_with_artifacts_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _with_source_refs(_make_complete_bundle(tmp_path))
            bundle["artifacts"] = bundle["artifacts"][:1]  # type: ignore[index]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertNotEqual(report.verdict, VERDICT_VERIFIED)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        unaccounted = [f for f in report.missing if f.code == "UNACCOUNTED_SOURCE_ARTIFACT"]
        self.assertEqual(len(unaccounted), 1)
        self.assertEqual(unaccounted[0].subject, "cantilever_beam.dat_path")
        self.assertIn("ARTIFACT_SHA256_VERIFIED", {f.code for f in report.passed})

    def test_omitted_referenced_source_blocks_verified_without_artifacts_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _with_source_refs(_make_complete_bundle(tmp_path))
            bundle["artifacts"] = bundle["artifacts"][:1]  # type: ignore[index]
            report = verify_report_data(bundle, artifacts_dir=None)
        self.assertNotEqual(report.verdict, VERDICT_VERIFIED)
        self.assertIn("UNACCOUNTED_SOURCE_ARTIFACT", {f.code for f in report.missing})

    def test_referenced_source_missing_on_disk_blocks_verified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _with_source_refs(_make_complete_bundle(tmp_path))
            (tmp_path / "fea_cantilever_beam/cantilever_beam.dat").unlink()
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertNotEqual(report.verdict, VERDICT_VERIFIED)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        missing_codes = {f.code for f in report.missing}
        self.assertIn("UNAVAILABLE_ARTIFACT_FILE", missing_codes)
        self.assertIn("SOURCE_ARTIFACT_NOT_VERIFIED", missing_codes)

    def test_ephemeral_referenced_source_not_hidden_by_valid_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _with_source_refs(_make_complete_bundle(tmp_path))
            bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
            bench["details"]["dat_path"] = (
                "/home/runner/work/_temp/cad-phase5/fea_cantilever_beam/cantilever_beam.dat"
            )
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertNotEqual(report.verdict, VERDICT_VERIFIED)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn("EPHEMERAL_SOURCE_ARTIFACT", {f.code for f in report.missing})

    def test_similar_basename_artifact_does_not_cover_different_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _with_source_refs(_make_complete_bundle(tmp_path))
            bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
            # Same basename as the verified manifest artifact, but a different directory.
            bench["details"]["dat_path"] = "other_case/cantilever_beam.dat"
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertNotEqual(report.verdict, VERDICT_VERIFIED)
        self.assertIn("UNACCOUNTED_SOURCE_ARTIFACT", {f.code for f in report.missing})

    def test_unaccounted_source_artifacts_list_blocks_verified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
            bench["details"]["source_artifacts"] = ["fea_cantilever_beam/mesh.msh"]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertNotEqual(report.verdict, VERDICT_VERIFIED)
        self.assertIn("UNACCOUNTED_SOURCE_ARTIFACT", {f.code for f in report.missing})

    def test_tampered_referenced_source_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _with_source_refs(_make_complete_bundle(tmp_path))
            dat_file = tmp_path / "fea_cantilever_beam/cantilever_beam.dat"
            dat_file.write_bytes(b"X" * len(dat_file.read_bytes()))
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("SOURCE_ARTIFACT_INTEGRITY_FAILED", {f.code for f in report.failed})

    def test_traversal_referenced_source_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _with_source_refs(_make_complete_bundle(tmp_path))
            bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
            bench["details"]["dat_path"] = "../cantilever_beam.dat"
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("UNSAFE_SOURCE_ARTIFACT_PATH", {f.code for f in report.failed})


class TestGuardianPhase11OverwriteProtection(unittest.TestCase):
    """Phase 1.1: Guardian outputs must never overwrite inputs or evidence files."""

    def _run_cli(self, argv: list[str]) -> tuple[int, str]:
        old_stdout, old_stderr = sys.stdout, sys.stderr
        err = io.StringIO()
        try:
            sys.stdout = io.StringIO()
            sys.stderr = err
            rc = cli_main(argv)
        finally:
            sys.stdout, sys.stderr = old_stdout, old_stderr
        return rc, err.getvalue()

    def _snapshot(self, path: Path) -> tuple[bytes, int]:
        return path.read_bytes(), path.stat().st_mtime_ns

    def test_cli_refuses_to_overwrite_input_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            report_file = tmp_path / "report.json"
            report_file.write_bytes(EXAMPLE_JSON.read_bytes())
            before = self._snapshot(report_file)
            for flag in ("--json-out", "--md-out"):
                rc, err = self._run_cli(["verify", str(report_file), flag, str(report_file)])
                self.assertEqual(rc, 1)
                self.assertIn("Refusing to write", err)
                rc, err = self._run_cli(
                    ["verify", str(report_file), flag, str(tmp_path / "." / "report.json")]
                )
                self.assertEqual(rc, 1)
            link = tmp_path / "link.json"
            link.symlink_to(report_file)
            rc, err = self._run_cli(["verify", str(report_file), "--json-out", str(link)])
            self.assertEqual(rc, 1)
            self.assertEqual(self._snapshot(report_file), before)

    def test_cli_refuses_outputs_inside_artifacts_dir_and_evidence_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            artifacts_dir = tmp_path / "artifacts"
            artifacts_dir.mkdir()
            bundle = _make_complete_bundle(artifacts_dir)
            report_file = tmp_path / "bundle.json"
            report_file.write_text(json.dumps(bundle), encoding="utf-8")
            dat_file = artifacts_dir / "fea_cantilever_beam/cantilever_beam.dat"
            before_dat = self._snapshot(dat_file)
            before_report = self._snapshot(report_file)

            rc, _ = self._run_cli(
                [
                    "verify",
                    str(report_file),
                    "--artifacts-dir",
                    str(artifacts_dir),
                    "--md-out",
                    str(dat_file),
                ]
            )
            self.assertEqual(rc, 1)
            rc, _ = self._run_cli(
                [
                    "verify",
                    str(report_file),
                    "--artifacts-dir",
                    str(artifacts_dir),
                    "--json-out",
                    str(artifacts_dir / "guardian.json"),
                ]
            )
            self.assertEqual(rc, 1)
            self.assertFalse((artifacts_dir / "guardian.json").exists())
            self.assertEqual(self._snapshot(dat_file), before_dat)
            self.assertEqual(self._snapshot(report_file), before_report)

    def test_cli_refuses_referenced_evidence_file_outside_artifacts_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            evidence = tmp_path / "evidence"
            evidence.mkdir()
            payload = json.loads(EXAMPLE_JSON.read_text(encoding="utf-8"))
            source = evidence / "cantilever_beam.inp"
            source.write_text("*HEADING\n", encoding="utf-8")
            payload["details"]["inp_path"] = "evidence/cantilever_beam.inp"
            report_file = tmp_path / "report.json"
            report_file.write_text(json.dumps(payload), encoding="utf-8")
            before = self._snapshot(source)
            rc, err = self._run_cli(["verify", str(report_file), "--md-out", str(source)])
            self.assertEqual(rc, 1)
            self.assertIn("evidence file", err)
            self.assertEqual(self._snapshot(source), before)

    def test_cli_refuses_identical_json_and_md_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            same = tmp_path / "same.out"
            rc, err = self._run_cli(
                ["verify", str(EXAMPLE_JSON), "--json-out", str(same), "--md-out", str(same)]
            )
            self.assertEqual(rc, 1)
            self.assertIn("same path", err)
            self.assertFalse(same.exists())

            alias = tmp_path / "alias.out"
            target = tmp_path / "target.out"
            target.write_text("keep", encoding="utf-8")
            alias.symlink_to(target)
            rc, _ = self._run_cli(
                ["verify", str(EXAMPLE_JSON), "--json-out", str(target), "--md-out", str(alias)]
            )
            self.assertEqual(rc, 1)
            self.assertEqual(target.read_text(encoding="utf-8"), "keep")

    def test_unsafe_output_prevents_writing_the_other_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            safe = tmp_path / "safe.json"
            rc, _ = self._run_cli(
                [
                    "verify",
                    str(EXAMPLE_JSON),
                    "--json-out",
                    str(safe),
                    "--md-out",
                    str(EXAMPLE_JSON),
                ]
            )
            self.assertEqual(rc, 1)
            self.assertFalse(safe.exists())

    def test_python_api_write_guard_refuses_input_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            report_file = tmp_path / "report.json"
            report_file.write_bytes(EXAMPLE_JSON.read_bytes())
            before = self._snapshot(report_file)
            with self.assertRaises(UnsafeOutputPathError):
                write_report_output(report_file, "overwrite", input_path=report_file)
            link = tmp_path / "alias.json"
            link.symlink_to(report_file)
            with self.assertRaises(UnsafeOutputPathError):
                write_report_output(link, "overwrite", input_path=report_file)
            self.assertEqual(self._snapshot(report_file), before)

            out = tmp_path / "guardian.md"
            write_report_output(out, "ok\n", input_path=report_file)
            self.assertEqual(out.read_text(encoding="utf-8"), "ok\n")
            self.assertEqual(self._snapshot(report_file), before)


def _use_relative_path_keys(bundle: dict[str, object]) -> dict[str, object]:
    """Rewrite manifest entries to the Phase 5.1 'relative_path' key."""
    for item in bundle["artifacts"]:  # type: ignore[union-attr]
        item["relative_path"] = item.pop("path")
    return bundle


def _make_phase51_bundle(tmp_dir: Path) -> dict[str, object]:
    """Build a full Phase 5.1 multi-benchmark bundle using the real emitted keys."""
    files = {
        "fea_tension_bar/tension_bar.inp": b"*HEADING\nTension Bar\n",
        "fea_tension_bar/tension_bar.dat": b"tension displacements\n",
        "fea_cantilever_beam/cantilever_beam.inp": b"*HEADING\nCantilever Beam\n",
        "fea_cantilever_beam/cantilever_beam.dat": b"cantilever displacements\n",
        "cfd_poiseuille/case.foam": b"",
        "cfd_poiseuille/0/U": b"initial U\n",
        "cfd_poiseuille/1/U": b"final U\n",
        "cfd_poiseuille/system/controlDict": b"controlDict\n",
    }
    roles = {
        "fea_tension_bar/tension_bar.inp": ("uniaxial_tension_bar", "solver_input"),
        "fea_tension_bar/tension_bar.dat": ("uniaxial_tension_bar", "solver_output"),
        "fea_cantilever_beam/cantilever_beam.inp": ("cantilever_beam", "solver_input"),
        "fea_cantilever_beam/cantilever_beam.dat": ("cantilever_beam", "solver_output"),
        "cfd_poiseuille/case.foam": ("planar_poiseuille_flow", "paraview_case_marker"),
        "cfd_poiseuille/0/U": ("planar_poiseuille_flow", "initial_velocity_field"),
        "cfd_poiseuille/1/U": ("planar_poiseuille_flow", "final_velocity_field"),
        "cfd_poiseuille/system/controlDict": ("planar_poiseuille_flow", "solver_control"),
    }
    artifacts = []
    for rel, data in files.items():
        target = tmp_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        bench, role = roles[rel]
        artifacts.append(
            {
                "benchmark": bench,
                "role": role,
                "relative_path": rel,
                "size_bytes": len(data),
                "sha256": _sha256_bytes(data),
            }
        )
    root = str(tmp_dir.resolve())
    return {
        "schema_version": "1.0.0",
        "ok": True,
        "code": "PHASE5_BENCHMARKS_PASSED",
        "generated_at_utc": VALID_TIMESTAMP,
        "git": {"commit_sha": VALID_SHA, "ref": "refs/heads/main", "dirty": False},
        "ci": {"is_ci": True, "run_id": "51993897695", "run_url": VALID_CI_URL},
        "environment": {
            "os": "Linux",
            "os_release": "6.8.0",
            "machine": "x86_64",
            "python_version": "3.12.8",
            "solvers": {
                "calculix": {"ok": True, "version": "2.23"},
                "openfoam": {"ok": True, "version": "1912"},
            },
        },
        "benchmarks": {
            "uniaxial_tension_bar": {
                "benchmark": "fea_uniaxial_tension_bar",
                "solver": "calculix",
                "ok": True,
                "measured": {
                    "axial_elongation_mm": 0.04761905,
                    "lateral_contraction_y_mm": -0.001428571,
                    "lateral_contraction_z_mm": -0.001428571,
                },
                "analytical": {
                    "axial_elongation_mm": 0.047619047619047616,
                    "lateral_contraction_y_mm": -0.0014285714285714284,
                    "lateral_contraction_z_mm": -0.0014285714285714284,
                },
                "relative_error": {
                    "axial_elongation_mm": 5.000000011939898e-08,
                    "lateral_contraction_y_mm": 2.999999998420933e-07,
                    "lateral_contraction_z_mm": 2.999999998420933e-07,
                },
                "tolerance": {
                    "axial_elongation_mm": 0.01,
                    "lateral_contraction_y_mm": 0.01,
                    "lateral_contraction_z_mm": 0.01,
                },
                "details": {
                    "solver_version": "2.23",
                    "node_count": 99,
                    "element_count": 40,
                    "runtime_seconds": 0.1531,
                    "inp_path": f"{root}/fea_tension_bar/tension_bar.inp",
                    "dat_path": f"{root}/fea_tension_bar/tension_bar.dat",
                    "violations": [],
                },
            },
            "cantilever_beam": {
                "benchmark": "fea_cantilever_beam",
                "solver": "calculix",
                "ok": True,
                "measured": {"tip_deflection_mm": 1.5157402857142857},
                "analytical": {"tip_deflection_mm": 1.5267809523809523},
                "relative_error": {"tip_deflection_mm": 0.007231336394031659},
                "tolerance": {"tip_deflection_mm": 0.05},
                "details": {
                    "solver_version": "2.23",
                    "node_count": 321,
                    "element_count": 40,
                    "euler_bernoulli_deflection_mm": 1.5238095238095237,
                    "shear_deflection_mm": 0.0029714285714285715,
                    "runtime_seconds": 0.1735,
                    "inp_path": f"{root}/fea_cantilever_beam/cantilever_beam.inp",
                    "dat_path": f"{root}/fea_cantilever_beam/cantilever_beam.dat",
                    "violations": [],
                },
            },
            "planar_poiseuille_flow": {
                "benchmark": "cfd_planar_poiseuille_flow",
                "solver": "openfoam",
                "ok": True,
                "measured": {
                    "centerline_velocity_m_s": 0.74626862,
                    "pressure_gradient_m_s2": 14.925431240000004,
                    "velocity_profile_l2_error": 0.002318642695477653,
                },
                "analytical": {
                    "centerline_velocity_m_s": 0.75,
                    "pressure_gradient_m_s2": 15.0,
                },
                "relative_error": {
                    "centerline_velocity_m_s": 0.0049751733333332675,
                    "pressure_gradient_m_s2": 0.00497125066666643,
                    "velocity_profile_l2": 0.002318642695477653,
                },
                "tolerance": {
                    "centerline_velocity_m_s": 0.05,
                    "pressure_gradient_m_s2": 0.05,
                    "velocity_profile_l2": 0.05,
                },
                "details": {
                    "solver_version": "1912",
                    "cell_count": 800,
                    "final_time": "1",
                    "runtime_seconds": 2.64,
                    "case_dir": f"{root}/cfd_poiseuille",
                    "foam_file": f"{root}/cfd_poiseuille/case.foam",
                    "violations": [],
                },
            },
        },
        "artifacts": artifacts,
    }


class TestGuardianPhase51RelativePathArtifacts(unittest.TestCase):
    """Phase 5.1 manifests use 'relative_path' instead of 'path'."""

    def test_relative_path_manifest_verifies_and_covers_sources(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _use_relative_path_keys(_with_source_refs(_make_complete_bundle(tmp_path)))
            report = verify_report_data(bundle, artifacts_dir=tmp_path, policy=_auditor_policy())
        self.assertEqual(report.verdict, VERDICT_VERIFIED)
        codes = {f.code for f in report.failed}
        self.assertNotIn("CORRUPTED_ARTIFACT_ENTRY", codes)
        self.assertEqual(
            sum(1 for f in report.passed if f.code == "ARTIFACT_SHA256_VERIFIED"), 2
        )
        self.assertEqual(
            sum(1 for f in report.passed if f.code == "SOURCE_ARTIFACT_ACCOUNTED"), 2
        )

    def test_relative_path_tampered_hash_still_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _use_relative_path_keys(_with_source_refs(_make_complete_bundle(tmp_path)))
            dat_file = tmp_path / "fea_cantilever_beam/cantilever_beam.dat"
            dat_file.write_bytes(b"Y" * len(dat_file.read_bytes()))
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("ARTIFACT_SHA256_MISMATCH", {f.code for f in report.failed})

    def test_conflicting_path_and_relative_path_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _with_source_refs(_make_complete_bundle(tmp_path))
            bundle["artifacts"][1]["relative_path"] = "fea_cantilever_beam/cantilever_beam.inp"  # type: ignore[index]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("CONTRADICTORY_ARTIFACT_PATH", {f.code for f in report.failed})

    def test_agreeing_path_and_relative_path_verifies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _with_source_refs(_make_complete_bundle(tmp_path))
            for item in bundle["artifacts"]:  # type: ignore[union-attr]
                item["relative_path"] = item["path"]
            report = verify_report_data(bundle, artifacts_dir=tmp_path, policy=_auditor_policy())
        self.assertEqual(report.verdict, VERDICT_VERIFIED)

    def test_relative_path_missing_referenced_source_still_caught(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _use_relative_path_keys(_with_source_refs(_make_complete_bundle(tmp_path)))
            bundle["artifacts"] = bundle["artifacts"][:1]  # type: ignore[index]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        unaccounted = [f for f in report.missing if f.code == "UNACCOUNTED_SOURCE_ARTIFACT"]
        self.assertEqual([f.subject for f in unaccounted], ["cantilever_beam.dat_path"])

    def test_relative_path_similar_basename_does_not_cover_other_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _use_relative_path_keys(_with_source_refs(_make_complete_bundle(tmp_path)))
            bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
            bench["details"]["dat_path"] = "other_case/cantilever_beam.dat"
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertNotEqual(report.verdict, VERDICT_VERIFIED)
        self.assertIn("UNACCOUNTED_SOURCE_ARTIFACT", {f.code for f in report.missing})

    def test_relative_path_traversal_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _use_relative_path_keys(_make_complete_bundle(tmp_path))
            bundle["artifacts"][0]["relative_path"] = "../outside.inp"  # type: ignore[index]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("UNSAFE_ARTIFACT_PATH", {f.code for f in report.failed})

    def test_absolute_temp_source_matching_same_local_file_is_accounted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _use_relative_path_keys(_make_complete_bundle(tmp_path))
            bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
            bench["details"]["inp_path"] = str(tmp_path / "fea_cantilever_beam/cantilever_beam.inp")
            bench["details"]["dat_path"] = str(tmp_path / "fea_cantilever_beam/cantilever_beam.dat")
            report = verify_report_data(bundle, artifacts_dir=tmp_path, policy=_auditor_policy())
        self.assertTrue(
            is_ephemeral_path(str(tmp_path.resolve())),
            "test requires the temp dir to be under an ephemeral path marker",
        )
        self.assertEqual(report.verdict, VERDICT_VERIFIED)
        self.assertEqual(
            sum(1 for f in report.passed if f.code == "SOURCE_ARTIFACT_ACCOUNTED"), 2
        )

    def test_absolute_temp_source_outside_artifacts_dir_stays_ephemeral(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as other:
            tmp_path = Path(tmp)
            other_path = Path(other)
            bundle = _use_relative_path_keys(_make_complete_bundle(tmp_path))
            elsewhere = other_path / "fea_cantilever_beam"
            elsewhere.mkdir()
            (elsewhere / "cantilever_beam.dat").write_bytes(
                b"displacements (vx,vy,vz) for set NALL\n"
            )
            bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
            bench["details"]["dat_path"] = str(elsewhere / "cantilever_beam.dat")
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertNotEqual(report.verdict, VERDICT_VERIFIED)
        self.assertIn("EPHEMERAL_SOURCE_ARTIFACT", {f.code for f in report.missing})


class TestGuardianDirectErrorMetrics(unittest.TestCase):
    """Direct dimensionless error metrics such as velocity_profile_l2."""

    def _bundle(self, tmp_path: Path) -> dict[str, object]:
        bundle = _make_phase51_bundle(tmp_path)
        bundle["evidence_type"] = "simulated"
        return bundle

    def _poiseuille(self, bundle: dict[str, object]) -> dict[str, object]:
        return bundle["benchmarks"]["planar_poiseuille_flow"]  # type: ignore[index]

    def test_valid_direct_l2_error_metric_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            report = verify_report_data(
                self._bundle(tmp_path), artifacts_dir=tmp_path, policy=_auditor_policy(full=True)
            )
        self.assertIn("DIRECT_ERROR_METRIC_VERIFIED", {f.code for f in report.passed})
        l2 = [
            m
            for b in report.benchmarks
            for m in b.metrics
            if m.metric == "velocity_profile_l2"
        ]
        self.assertEqual(len(l2), 1)
        self.assertTrue(l2[0].passed)
        self.assertEqual(l2[0].unit, "dimensionless")
        subjects = {f.subject for f in report.missing}
        self.assertNotIn("planar_poiseuille_flow.velocity_profile_l2", subjects)
        self.assertNotIn("planar_poiseuille_flow.velocity_profile_l2_error", subjects)

    def test_direct_l2_tolerance_exceeded_fails_even_if_ok_true(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = self._bundle(tmp_path)
            flow = self._poiseuille(bundle)
            flow["measured"]["velocity_profile_l2_error"] = 0.2  # type: ignore[index]
            flow["relative_error"]["velocity_profile_l2"] = 0.2  # type: ignore[index]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_FAILED)
        codes = {f.code for f in report.failed}
        self.assertIn("TOLERANCE_EXCEEDED", codes)
        self.assertIn("CONTRADICTORY_OK_TRUE", codes)

    def test_direct_l2_measured_reported_mismatch_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = self._bundle(tmp_path)
            flow = self._poiseuille(bundle)
            flow["relative_error"]["velocity_profile_l2"] = 0.02  # type: ignore[index]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("REPORTED_ERROR_MISMATCH", {f.code for f in report.failed})

    def test_direct_l2_negative_error_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = self._bundle(tmp_path)
            flow = self._poiseuille(bundle)
            flow["measured"]["velocity_profile_l2_error"] = -0.002  # type: ignore[index]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("CORRUPTED_MEASURED_VALUE", {f.code for f in report.failed})

    def test_direct_l2_nan_error_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = self._bundle(tmp_path)
            flow = self._poiseuille(bundle)
            flow["measured"]["velocity_profile_l2_error"] = float("nan")  # type: ignore[index]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("CORRUPTED_MEASURED_VALUE", {f.code for f in report.failed})

    def test_direct_l2_missing_tolerance_is_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = self._bundle(tmp_path)
            flow = self._poiseuille(bundle)
            del flow["tolerance"]["velocity_profile_l2"]  # type: ignore[index]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertNotEqual(report.verdict, VERDICT_VERIFIED)
        self.assertIn("MISSING_TOLERANCE", {f.code for f in report.missing})

    def test_unitless_physical_quantity_still_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = self._bundle(tmp_path)
            flow = self._poiseuille(bundle)
            flow["measured"]["wall_shear"] = 1.0  # type: ignore[index]
            flow["analytical"]["wall_shear"] = 1.0  # type: ignore[index]
            flow["relative_error"]["wall_shear"] = 0.0  # type: ignore[index]
            flow["tolerance"]["wall_shear"] = 0.05  # type: ignore[index]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn(
            "planar_poiseuille_flow.wall_shear",
            {f.subject for f in report.missing if f.code == "MISSING_UNIT"},
        )


class TestGuardianPhase51FullBundle(unittest.TestCase):
    """Full Phase 5.1 bundle: tension bar + cantilever beam + planar Poiseuille flow."""

    def test_full_bundle_with_declared_evidence_type_verifies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_phase51_bundle(tmp_path)
            bundle["evidence_type"] = "simulated"
            report = verify_report_data(bundle, artifacts_dir=tmp_path, policy=_auditor_policy(full=True))
        self.assertEqual(report.failed, [])
        self.assertEqual(report.missing, [])
        self.assertEqual(report.verdict, VERDICT_VERIFIED)
        self.assertEqual(
            sum(1 for f in report.passed if f.code == "ARTIFACT_SHA256_VERIFIED"), 8
        )

    def test_full_bundle_without_evidence_type_is_incomplete_not_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_phase51_bundle(tmp_path)
            bundle["ci"]["run_url"] = None  # type: ignore[index]
            report = verify_report_data(bundle, artifacts_dir=tmp_path, policy=_auditor_policy(full=True))
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertEqual(report.failed, [])
        self.assertEqual(
            {f.code for f in report.missing},
            {"MISSING_EVIDENCE_TYPE", "MISSING_CI_RUN_URL"},
        )
        self.assertIsNone(report.evidence_classification.declared_type)

    def test_full_bundle_missing_source_file_blocks_verified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_phase51_bundle(tmp_path)
            bundle["evidence_type"] = "simulated"
            bundle["artifacts"] = [  # type: ignore[index]
                item
                for item in bundle["artifacts"]  # type: ignore[union-attr]
                if item["relative_path"] != "fea_cantilever_beam/cantilever_beam.dat"
            ]
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertNotEqual(report.verdict, VERDICT_VERIFIED)
        self.assertIn(
            "cantilever_beam.dat_path",
            {
                f.subject
                for f in report.missing
                if f.code in ("UNACCOUNTED_SOURCE_ARTIFACT", "EPHEMERAL_SOURCE_ARTIFACT")
            },
        )


class TestGuardianRequiredEvidencePolicy(unittest.TestCase):
    """Explicit, configurable, provider-neutral required-evidence policy checks."""

    def test_policy_detects_omitted_required_artifact_role_when_both_manifest_and_reference_omitted(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            # Omit BOTH the solver_output manifest entry AND any benchmark details reference to it.
            bundle["artifacts"] = [  # type: ignore[index]
                item
                for item in bundle["artifacts"]  # type: ignore[union-attr]
                if item["role"] != "solver_output"
            ]
            policy = {
                "policy_version": "1.0.0",
                "name": "two-artifact-role-policy",
                "required_artifact_roles": ["solver_input", "solver_output"],
            }
            report = verify_report_data(bundle, artifacts_dir=tmp_path, policy=policy)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        missing_codes = {f.code for f in report.missing}
        self.assertIn("MISSING_REQUIRED_ARTIFACT_ROLE", missing_codes)
        self.assertIn(
            "policy.artifact_role.solver_output",
            {f.subject for f in report.missing if f.code == "MISSING_REQUIRED_ARTIFACT_ROLE"},
        )

    def test_policy_detects_omitted_required_artifact_path_when_both_manifest_and_reference_omitted(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            # Omit BOTH the manifest entry and any reference to cantilever_beam.dat.
            bundle["artifacts"] = [  # type: ignore[index]
                item
                for item in bundle["artifacts"]  # type: ignore[union-attr]
                if item["path"] != "fea_cantilever_beam/cantilever_beam.dat"
            ]
            policy = {
                "required_artifact_paths": [
                    "fea_cantilever_beam/cantilever_beam.inp",
                    "fea_cantilever_beam/cantilever_beam.dat",
                ],
            }
            report = verify_report_data(bundle, artifacts_dir=tmp_path, policy=policy)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn(
            "policy.artifact_path.fea_cantilever_beam/cantilever_beam.dat",
            {f.subject for f in report.missing if f.code == "MISSING_REQUIRED_ARTIFACT_PATH"},
        )

    def test_policy_detects_omitted_required_benchmark(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            policy = {
                "required_benchmarks": ["cantilever_beam", "omitted_benchmark"],
            }
            report = verify_report_data(bundle, artifacts_dir=tmp_path, policy=policy)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn(
            "policy.benchmark.omitted_benchmark",
            {f.subject for f in report.missing if f.code == "MISSING_REQUIRED_BENCHMARK"},
        )

    def test_policy_complete_report_verifies_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            policy = {
                "policy_version": "1.0.0",
                "name": "complete-evidence-policy",
                "required_evidence_types": ["simulated"],
                "required_provenance_fields": [
                    "commit_sha",
                    "ci_run_url",
                    "timestamp",
                    "host_environment",
                    "solver_version",
                ],
                "required_benchmarks": ["cantilever_beam"],
                "required_artifact_roles": {
                    "cantilever_beam": ["solver_input", "solver_output"],
                },
                "required_artifact_paths": [
                    "fea_cantilever_beam/cantilever_beam.inp",
                    "fea_cantilever_beam/cantilever_beam.dat",
                ],
                "require_complete_directory_coverage": True,
                **_auditor_policy(),
            }
            report = verify_report_data(bundle, artifacts_dir=tmp_path, policy=policy)
        self.assertEqual(report.verdict, VERDICT_VERIFIED)
        self.assertEqual(report.failed, [])
        self.assertEqual(report.missing, [])
        self.assertNotIn("NO_REQUIRED_EVIDENCE_POLICY", {f.code for f in report.human_review})

    def test_policy_unknown_top_level_requirement_key_remains_unverified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            policy = {
                "required_benchmarks": ["cantilever_beam"],
                "required_wind_tunnel_calibration": True,
            }
            report = verify_report_data(bundle, artifacts_dir=tmp_path, policy=policy)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn("UNVERIFIED_POLICY_REQUIREMENT", {f.code for f in report.missing})
        self.assertIn(
            "HUMAN_REVIEW_UNVERIFIED_POLICY_REQUIREMENT",
            {f.code for f in report.human_review},
        )

    def test_policy_unknown_custom_requirements_list_remains_unverified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            policy = {
                "requirements": [
                    {"kind": "external_lab_attestation", "authority": "ISO-17025"},
                ],
            }
            report = verify_report_data(bundle, artifacts_dir=tmp_path, policy=policy)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn("UNVERIFIED_POLICY_REQUIREMENT", {f.code for f in report.missing})

    def test_policy_unknown_provenance_and_evidence_type_remain_unverified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            policy = {
                "required_evidence_types": ["simulated", "flight_qualified"],
                "required_provenance_fields": ["commit_sha", "calibration_certificate_id"],
            }
            report = verify_report_data(bundle, artifacts_dir=tmp_path, policy=policy)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        unverified = [f for f in report.missing if f.code == "UNVERIFIED_POLICY_REQUIREMENT"]
        self.assertEqual(len(unverified), 2)

    def test_policy_evidence_type_mismatch_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            policy = {"required_evidence_types": ["physical_measurement"]}
            report = verify_report_data(bundle, artifacts_dir=tmp_path, policy=policy)
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("POLICY_EVIDENCE_TYPE_MISMATCH", {f.code for f in report.failed})

    def test_corrupted_or_missing_policy_file_fails_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            report_file = tmp_path / "report.json"
            report_file.write_text(json.dumps(bundle), encoding="utf-8")

            bad_policy = tmp_path / "bad_policy.json"
            bad_policy.write_text("{not valid json", encoding="utf-8")
            bad_report = verify_report_file(
                report_file,
                artifacts_dir=tmp_path,
                policy_path=bad_policy,
            )
            missing_report = verify_report_file(
                report_file,
                artifacts_dir=tmp_path,
                policy_path=tmp_path / "does_not_exist.json",
            )
        self.assertEqual(bad_report.verdict, VERDICT_FAILED)
        self.assertIn("INVALID_POLICY", {f.code for f in bad_report.failed})
        self.assertEqual(missing_report.verdict, VERDICT_FAILED)
        self.assertIn("INVALID_POLICY", {f.code for f in missing_report.failed})

    def test_no_policy_emits_human_review_note(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertEqual(report.assessment.evidence_completeness.status, "UNVERIFIED")
        self.assertIn("MISSING_AUDITOR_ACCEPTANCE_CRITERIA", {f.code for f in report.missing})
        self.assertIn("NO_REQUIRED_EVIDENCE_POLICY", {f.code for f in report.human_review})

    def test_cli_policy_flag_end_to_end_and_overwrite_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            artifacts_dir = tmp_path / "artifacts"
            artifacts_dir.mkdir()
            bundle = _make_complete_bundle(artifacts_dir)
            report_file = tmp_path / "report.json"
            report_file.write_text(json.dumps(bundle), encoding="utf-8")
            policy_file = tmp_path / "policy.json"
            policy_bytes = json.dumps(
                {
                    "required_benchmarks": ["cantilever_beam"],
                    "required_artifact_roles": ["solver_input", "solver_output"],
                    **_auditor_policy(),
                }
            ).encode("utf-8")
            policy_file.write_bytes(policy_bytes)
            out_json = tmp_path / "out" / "guardian.json"

            old_stdout = sys.stdout
            old_stderr = sys.stderr
            try:
                sys.stdout = io.StringIO()
                sys.stderr = io.StringIO()
                rc_ok = cli_main(
                    [
                        "verify",
                        str(report_file),
                        "--artifacts-dir",
                        str(artifacts_dir),
                        "--policy",
                        str(policy_file),
                        "--format",
                        "json",
                        "--json-out",
                        str(out_json),
                    ]
                )
                sys.stdout = io.StringIO()
                err_buf = io.StringIO()
                sys.stderr = err_buf
                rc_overwrite = cli_main(
                    [
                        "verify",
                        str(report_file),
                        "--artifacts-dir",
                        str(artifacts_dir),
                        "--policy",
                        str(policy_file),
                        "--json-out",
                        str(policy_file),
                    ]
                )
            finally:
                sys.stdout = old_stdout
                sys.stderr = old_stderr

            self.assertEqual(rc_ok, 0)
            self.assertTrue(out_json.is_file())
            self.assertEqual(rc_overwrite, 1)
            self.assertIn("policy file", err_buf.getvalue())
            self.assertEqual(policy_file.read_bytes(), policy_bytes)

    def test_guardian_core_policy_module_has_no_hardcoded_provider_requirements(self) -> None:
        policy_src = (GUARDIAN_ROOT / "src" / "gk_guardian" / "policy.py").read_text(
            encoding="utf-8"
        ).lower()
        for provider_token in ("calculix", "openfoam", "paraview", "gmsh", "hellobluegk"):
            self.assertNotIn(provider_token, policy_src)


class TestGuardianWholeDirectoryCompleteness(unittest.TestCase):
    """A single verified file inside a directory must never establish whole-directory completeness."""

    def _make_dir_bundle(
        self,
        tmp_path: Path,
        *,
        verified_files: dict[str, bytes],
        unlisted_files: dict[str, bytes] | None = None,
        dir_ref_key: str = "case_dir",
        dir_ref_value: str = "case_data",
    ) -> dict[str, object]:
        bundle = _make_complete_bundle(tmp_path)
        artifacts = list(bundle["artifacts"])  # type: ignore[arg-type]
        for rel, content in verified_files.items():
            target = tmp_path / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            artifacts.append(
                {
                    "benchmark": "cantilever_beam",
                    "role": "case_file",
                    "path": rel,
                    "sha256": _sha256_bytes(content),
                }
            )
        for rel, content in (unlisted_files or {}).items():
            target = tmp_path / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        bundle["artifacts"] = artifacts
        bench = bundle["benchmarks"]["cantilever_beam"]  # type: ignore[index]
        bench["details"][dir_ref_key] = dir_ref_value
        return bundle

    def test_single_verified_file_in_directory_does_not_establish_completeness(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = self._make_dir_bundle(
                tmp_path,
                verified_files={"case_data/verified.txt": b"verified content\n"},
                unlisted_files={"case_data/unlisted.txt": b"extra unhashed file\n"},
            )
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        incomplete = [f for f in report.missing if f.code == "INCOMPLETE_DIRECTORY_COVERAGE"]
        self.assertEqual(len(incomplete), 1)
        self.assertIn("case_data/unlisted.txt", incomplete[0].message)
        self.assertNotIn(
            "cantilever_beam.case_dir",
            {f.subject for f in report.passed if f.code == "SOURCE_ARTIFACT_ACCOUNTED"},
        )

    def test_nested_unlisted_file_in_phase51_case_dir_blocks_verified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_phase51_bundle(tmp_path)
            bundle["evidence_type"] = "simulated"
            # Add one unlisted nested file inside cfd_poiseuille/
            extra = tmp_path / "cfd_poiseuille" / "1" / "p"
            extra.write_bytes(b"unlisted pressure field\n")
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        incomplete = [f for f in report.missing if f.code == "INCOMPLETE_DIRECTORY_COVERAGE"]
        self.assertEqual(len(incomplete), 1)
        self.assertIn("cfd_poiseuille/1/p", incomplete[0].message)

    def test_directory_with_all_files_verified_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = self._make_dir_bundle(
                tmp_path,
                verified_files={
                    "case_data/a.txt": b"file a\n",
                    "case_data/sub/b.txt": b"file b\n",
                },
            )
            report = verify_report_data(bundle, artifacts_dir=tmp_path, policy=_auditor_policy())
        self.assertEqual(report.verdict, VERDICT_VERIFIED)
        self.assertIn(
            "cantilever_beam.case_dir",
            {f.subject for f in report.passed if f.code == "SOURCE_ARTIFACT_ACCOUNTED"},
        )

    def test_empty_referenced_directory_blocks_verified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "empty_case").mkdir()
            bundle = self._make_dir_bundle(
                tmp_path,
                verified_files={},
                dir_ref_value="empty_case",
            )
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn("EMPTY_SOURCE_DIRECTORY", {f.code for f in report.missing})

    def test_referenced_directory_without_artifacts_dir_blocks_verified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = self._make_dir_bundle(
                tmp_path,
                verified_files={"case_data/a.txt": b"file a\n"},
            )
            report = verify_report_data(bundle, artifacts_dir=None)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn("UNVERIFIED_DIRECTORY_CONTENTS", {f.code for f in report.missing})

    def test_referenced_directory_with_tampered_file_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = self._make_dir_bundle(
                tmp_path,
                verified_files={
                    "case_data/a.txt": b"file a\n",
                    "case_data/b.txt": b"file b\n",
                },
            )
            (tmp_path / "case_data" / "b.txt").write_bytes(b"TAMPERED\n")
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_FAILED)
        failed_codes = {f.code for f in report.failed}
        self.assertIn("ARTIFACT_SHA256_MISMATCH", failed_codes)
        self.assertIn("SOURCE_ARTIFACT_INTEGRITY_FAILED", failed_codes)

    def test_referenced_directory_with_escaping_symlink_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            outside_file = tmp_path / "secret.txt"
            outside_file.write_bytes(b"outside\n")
            artifacts_dir = tmp_path / "artifacts"
            artifacts_dir.mkdir()
            bundle = self._make_dir_bundle(
                artifacts_dir,
                verified_files={"case_data/a.txt": b"file a\n"},
            )
            (artifacts_dir / "case_data" / "escape.txt").symlink_to(outside_file)
            report = verify_report_data(bundle, artifacts_dir=artifacts_dir)
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("UNSAFE_SOURCE_ARTIFACT_PATH", {f.code for f in report.failed})

    def test_directory_in_source_artifacts_list_enforces_completeness(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = self._make_dir_bundle(
                tmp_path,
                verified_files={"case_data/a.txt": b"file a\n"},
                unlisted_files={"case_data/extra.txt": b"extra\n"},
                dir_ref_key="source_artifacts",
                dir_ref_value=["case_data"],  # type: ignore[arg-type]
            )
            report = verify_report_data(bundle, artifacts_dir=tmp_path)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn("INCOMPLETE_DIRECTORY_COVERAGE", {f.code for f in report.missing})
