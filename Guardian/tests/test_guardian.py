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


class TestGuardianCorrectReports(unittest.TestCase):
    """Tests for complete, valid reports that pass all independent checks."""

    def test_complete_evidence_bundle_passes_and_requires_human_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle = _make_complete_bundle(tmp_path)
            report = verify_report_data(bundle, artifacts_dir=tmp_path)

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
        }
        self.assertTrue(expected_missing.issubset(missing_codes))

        passed_codes = {f.code for f in report.passed}
        self.assertIn("METRIC_VERIFIED", passed_codes)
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

            old_stdout = sys.stdout
            try:
                sys.stdout = io.StringIO()
                rc_ok = cli_main(
                    [
                        "verify",
                        str(ok_file),
                        "--artifacts-dir",
                        str(tmp_path),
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
