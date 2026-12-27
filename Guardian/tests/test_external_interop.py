"""Regression tests for provider-neutral external CSV/JSON reports and three-axis assessment."""

from __future__ import annotations

import ast
import contextlib
import copy
import csv
import hashlib
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from typing import Any

from gk_guardian import (
    VERDICT_FAILED,
    VERDICT_INCOMPLETE,
    VERDICT_VERIFIED,
    render_json_report,
    verify_report_data,
    verify_report_file,
)
from gk_guardian.__main__ import main as cli_main
from gk_guardian.csv_adapter import parse_csv_report
from gk_guardian.report import UnsafeOutputPathError, write_report_output

GUARDIAN_ROOT = Path(__file__).resolve().parents[1]
DEMO = GUARDIAN_ROOT / "examples" / "external_steel_beam"
DEMO_REL = "Guardian/examples/external_steel_beam"


def _codes(report: Any) -> set[str]:
    return {
        f.code
        for group in (report.passed, report.failed, report.missing, report.human_review)
        for f in group
    }


def _axes(report: Any) -> tuple[str, str, str]:
    a = report.assessment
    return (
        a.evidence_integrity.status,
        a.numerical_consistency.status,
        a.evidence_completeness.status,
    )


class ExternalInteropTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.bundle = self.base / "bundle"
        shutil.copytree(DEMO, self.bundle)
        self.csv = self.bundle / "steel_beam_results.csv"
        self.meta = self.bundle / "steel_beam_metadata.json"
        self.policy = self.bundle / "steel_beam_policy.json"

    def _load(self, path: Path) -> Any:
        return json.loads(path.read_text(encoding="utf-8"))

    def _save(self, path: Path, data: Any) -> None:
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def _rows(self) -> list[dict[str, str]]:
        with self.csv.open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))

    def _write_rows(self, rows: list[dict[str, str]], rehash: bool = True) -> None:
        with self.csv.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        if rehash:
            self._rehash()

    def _rehash(self) -> None:
        meta = self._load(self.meta)
        data = self.csv.read_bytes()
        for item in meta["artifacts"]:
            if item["path"] == self.csv.name:
                item["sha256"] = hashlib.sha256(data).hexdigest()
                item["size_bytes"] = len(data)
        self._save(self.meta, meta)

    def _verify(self, **overrides: Any) -> Any:
        kwargs: dict[str, Any] = {
            "artifacts_dir": self.bundle,
            "policy_path": self.policy,
            "metadata_path": self.meta,
        }
        kwargs.update(overrides)
        return verify_report_file(self.csv, **kwargs)

    def _cli(self, args: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli_main(["verify", *args])
        return rc, out.getvalue(), err.getvalue()

    def _demo_args(self) -> list[str]:
        return [
            str(self.csv),
            "--metadata", str(self.meta),
            "--artifacts-dir", str(self.bundle),
            "--policy", str(self.policy),
        ]

    def _assert_rejected(self, code: str) -> Any:
        report = self._verify()
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn(code, {f.code for f in report.failed})
        self.assertNotEqual(report.assessment.evidence_completeness.status, "COMPLETE")
        return report


class TestValidExternalReports(ExternalInteropTestCase):
    def test_checked_in_steel_beam_demo_matches_report(self) -> None:
        before = {p.name: p.read_bytes() for p in DEMO.iterdir() if p.is_file()}
        rc, out, err = self._run_from_repo_root()
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(
            out.encode("utf-8"),
            (DEMO / "steel_beam_guardian_report.md").read_bytes(),
        )
        after = {p.name: p.read_bytes() for p in DEMO.iterdir() if p.is_file()}
        self.assertEqual(before, after)

        report = verify_report_file(
            DEMO / "steel_beam_results.csv",
            artifacts_dir=DEMO,
            policy_path=DEMO / "steel_beam_policy.json",
            metadata_path=DEMO / "steel_beam_metadata.json",
        )
        self.assertEqual(report.verdict, VERDICT_VERIFIED)
        self.assertEqual(report.input_format, "external_csv_v1")
        self.assertEqual(_axes(report), ("PASSED", "PASSED", "COMPLETE"))
        self.assertEqual(report.evidence_classification.classification, "simulated")
        self.assertFalse(report.evidence_classification.is_physical_measurement)
        data = json.loads(render_json_report(report))
        self.assertEqual(data["assessment"]["evidence_completeness"]["status"], "COMPLETE")

    def _run_from_repo_root(self) -> tuple[int, str, str]:
        with contextlib.chdir(GUARDIAN_ROOT.parent):
            return self._cli(
                [
                    f"{DEMO_REL}/steel_beam_results.csv",
                    "--metadata", f"{DEMO_REL}/steel_beam_metadata.json",
                    "--artifacts-dir", DEMO_REL,
                    "--policy", f"{DEMO_REL}/steel_beam_policy.json",
                ]
            )

    def test_steel_beam_numbers_and_hashes(self) -> None:
        length, load, modulus = 4.0, 20000.0, 200e9
        inertia = 0.125 * 0.2**3 / 12.0
        self.assertAlmostEqual(inertia, 8.333333e-5, delta=1e-11)
        deflection = load * length**3 / (48.0 * modulus * inertia) * 1000.0
        stress = (load * length / 4.0) * 0.1 / inertia / 1e6
        expected = {
            "midspan_deflection_mm": (deflection, 1.6),
            "max_bending_stress_mpa": (stress, 24.0),
            "support_reaction_kn": (load / 2.0 / 1000.0, 10.0),
        }
        for row in self._rows():
            exact, rounded = expected[row["metric"]]
            self.assertAlmostEqual(float(row["analytical"]), exact, places=10)
            self.assertAlmostEqual(float(row["analytical"]), rounded, places=10)
            measured, analytical = float(row["measured"]), float(row["analytical"])
            error = abs(measured - analytical) / abs(analytical)
            self.assertAlmostEqual(float(row["relative_error"]), error, places=12)
            self.assertLessEqual(error, 0.005)
        for item in self._load(self.meta)["artifacts"]:
            data = (self.bundle / item["path"]).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), item["sha256"])
            self.assertEqual(len(data), item["size_bytes"])

    def test_equivalent_json_report_has_same_assessment(self) -> None:
        payload, findings = parse_csv_report(
            self.csv.read_text(encoding="utf-8"), metadata=self._load(self.meta)
        )
        self.assertEqual(findings, [])
        path = self.bundle / "equivalent.json"
        self._save(path, payload)
        report = verify_report_file(path, artifacts_dir=self.bundle, policy_path=self.policy)
        self.assertEqual(report.input_format, "evidence_bundle_v1")
        self.assertEqual(report.verdict, VERDICT_VERIFIED)
        self.assertEqual(_axes(report), ("PASSED", "PASSED", "COMPLETE"))

    def test_minimal_columns_bom_and_uppercase_extension(self) -> None:
        rows = self._rows()
        required = ["benchmark", "metric", "unit", "measured", "analytical", "tolerance"]
        minimal = [{key: row[key] for key in required} for row in rows]
        self._write_rows(minimal, rehash=False)
        self.csv.write_bytes(b"\xef\xbb\xbf" + self.csv.read_bytes())
        renamed = self.bundle / "export.CSV"
        self.csv.rename(renamed)
        report = verify_report_file(renamed)
        self.assertEqual(report.input_format, "external_csv_v1")
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn("MISSING_OK_FLAG", _codes(report))
        self.assertIn("MISSING_EVIDENCE_TYPE", _codes(report))

    def test_sidecar_can_declare_evidence_type(self) -> None:
        rows = self._rows()
        for row in rows:
            del row["evidence_type"]
        self._write_rows(rows)
        meta = self._load(self.meta)
        meta["evidence_type"] = "simulated"
        self._save(self.meta, meta)
        self.assertEqual(self._verify().verdict, VERDICT_VERIFIED)

    def test_optional_provenance_is_explicit_and_never_waives_corruption(self) -> None:
        policy = self._load(self.policy)
        del policy["optional_provenance_fields"]
        report = self._verify(policy=policy)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn("MISSING_CI_RUN_URL", _codes(report))
        self.assertEqual(report.assessment.evidence_completeness.status, "INCOMPLETE")

        meta = self._load(self.meta)
        meta["ci"] = {"run_url": "not a url"}
        self._save(self.meta, meta)
        corrupted = self._verify()
        self.assertEqual(corrupted.verdict, VERDICT_FAILED)
        self.assertIn("CORRUPTED_CI_RUN_URL", _codes(corrupted))

        conflicting = self._load(self.policy)
        conflicting["optional_provenance_fields"] = ["git.commit_sha"]
        invalid = self._verify(policy=conflicting)
        self.assertIn("INVALID_POLICY", _codes(invalid))
        self.assertEqual(invalid.assessment.evidence_completeness.status, "UNVERIFIED")


class TestIncompleteExternalReports(ExternalInteropTestCase):
    def test_csv_without_metadata_does_not_invent_provenance(self) -> None:
        report = self._verify(metadata_path=None)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertEqual(_axes(report), ("UNVERIFIED", "PASSED", "INCOMPLETE"))
        self.assertIn("MISSING_ARTIFACT_MANIFEST", _codes(report))
        self.assertIn("MISSING_COMMIT_SHA", _codes(report))

        bare = verify_report_file(self.csv)
        self.assertEqual(_axes(bare), ("UNVERIFIED", "PASSED", "UNVERIFIED"))

    def test_no_policy_leaves_completeness_unverified(self) -> None:
        report = self._verify(policy_path=None)
        self.assertEqual(_axes(report), ("PASSED", "PASSED", "UNVERIFIED"))
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn("MISSING_AUDITOR_ACCEPTANCE_CRITERIA", _codes(report))
        self.assertIn(
            "NO_REQUIRED_EVIDENCE_POLICY",
            report.assessment.evidence_completeness.codes,
        )

    def test_empty_policies_never_imply_complete_evidence(self) -> None:
        policies: list[dict[str, Any]] = [
            {},
            {"policy_version": "1.0.0", "name": "empty", "description": "No requirements"},
            {
                "required_evidence_types": [],
                "required_provenance_fields": [],
                "required_benchmarks": [],
                "required_artifact_roles": [],
                "required_artifact_paths": [],
            },
            {"require_complete_directory_coverage": True},
            {"optional_provenance_fields": ["ci.run_url"]},
        ]
        for policy in policies:
            with self.subTest(policy=policy):
                self._save(self.policy, policy)
                report = self._verify()
                self.assertEqual(report.assessment.evidence_completeness.status, "UNVERIFIED")
                self.assertIn(
                    "EMPTY_REQUIRED_EVIDENCE_POLICY",
                    report.assessment.evidence_completeness.codes,
                )

    def test_unknown_policy_requirement_remains_unverified(self) -> None:
        policy = self._load(self.policy)
        policy["required_custom_certificate"] = True
        report = self._verify(policy=policy)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertEqual(report.assessment.evidence_completeness.status, "UNVERIFIED")
        self.assertIn(
            "UNVERIFIED_POLICY_REQUIREMENT",
            report.assessment.evidence_completeness.codes,
        )

    def test_invalid_policy_leaves_completeness_unverified(self) -> None:
        self.policy.write_text("{broken", encoding="utf-8")
        report = self._verify()
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertEqual(report.assessment.evidence_completeness.status, "UNVERIFIED")

    def test_omitted_required_artifact_is_incomplete(self) -> None:
        meta = self._load(self.meta)
        meta["artifacts"] = [a for a in meta["artifacts"] if a["role"] != "input_specification"]
        self._save(self.meta, meta)
        report = self._verify()
        self.assertEqual(_axes(report), ("PASSED", "PASSED", "INCOMPLETE"))
        self.assertIn("MISSING_REQUIRED_ARTIFACT_ROLE", _codes(report))

    def test_other_artifacts_do_not_cover_audited_csv(self) -> None:
        meta = self._load(self.meta)
        meta["artifacts"] = [a for a in meta["artifacts"] if a["role"] != "results_table"]
        self._save(self.meta, meta)
        report = self._verify()
        self.assertEqual(report.assessment.evidence_integrity.status, "UNVERIFIED")
        self.assertIn("CSV_INPUT_NOT_IN_MANIFEST", _codes(report))

    def test_manifest_without_artifacts_directory_is_unverified(self) -> None:
        report = self._verify(artifacts_dir=None)
        self.assertEqual(_axes(report), ("UNVERIFIED", "PASSED", "INCOMPLETE"))

    def test_missing_unit_column_and_blank_unit_are_rejected(self) -> None:
        original = self.csv.read_text(encoding="utf-8")
        rows = self._rows()
        for row in rows:
            del row["unit"]
        self._write_rows(rows)
        self._assert_rejected("INVALID_CSV_HEADER")

        self.csv.write_text(original, encoding="utf-8")
        rows = self._rows()
        rows[0]["unit"] = " "
        self._write_rows(rows)
        report = self._assert_rejected("MISSING_CSV_UNIT")
        self.assertEqual(report.assessment.numerical_consistency.status, "UNVERIFIED")

    def test_partial_evidence_type_declaration_is_missing(self) -> None:
        rows = self._rows()
        second = dict(rows[0])
        second["benchmark"] = "second_beam"
        second["evidence_type"] = ""
        rows.append(second)
        self._write_rows(rows)
        policy = self._load(self.policy)
        criteria = policy["acceptance_criteria"]
        criteria["second_beam"] = {
            metric: dict(criterion)
            for metric, criterion in criteria[rows[0]["benchmark"]].items()
        }
        report = self._verify(policy=policy)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn("MISSING_EVIDENCE_TYPE", _codes(report))
        self.assertEqual(report.assessment.evidence_completeness.status, "INCOMPLETE")

    def test_directory_requires_every_file(self) -> None:
        payload, _ = parse_csv_report(
            self.csv.read_text(encoding="utf-8"), metadata=self._load(self.meta)
        )
        directory = self.bundle / "case"
        directory.mkdir()
        (directory / "a.txt").write_text("a", encoding="utf-8")
        (directory / "b.txt").write_text("b", encoding="utf-8")
        bench = payload["benchmarks"]["simply_supported_steel_beam"]
        bench["details"] = {"case_dir": "case"}

        def add(name: str) -> None:
            data = (directory / name).read_bytes()
            payload["artifacts"].append(
                {
                    "benchmark": "simply_supported_steel_beam",
                    "role": "case_file",
                    "path": f"case/{name}",
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            )

        add("a.txt")
        policy = self._load(self.policy)
        partial = verify_report_data(payload, artifacts_dir=self.bundle, policy=policy)
        self.assertEqual(partial.assessment.evidence_completeness.status, "INCOMPLETE")
        self.assertIn("INCOMPLETE_DIRECTORY_COVERAGE", _codes(partial))

        relaxed = dict(policy, require_complete_directory_coverage=False)
        relaxed_report = verify_report_data(payload, artifacts_dir=self.bundle, policy=relaxed)
        self.assertEqual(relaxed_report.assessment.evidence_completeness.status, "INCOMPLETE")

        add("b.txt")
        full = verify_report_data(payload, artifacts_dir=self.bundle, policy=policy)
        self.assertEqual(_axes(full), ("PASSED", "PASSED", "COMPLETE"))


class TestCorruptedExternalReports(ExternalInteropTestCase):
    def test_empty_and_header_only_csv(self) -> None:
        for content in ("", "benchmark,metric,unit,measured,analytical,tolerance\n"):
            with self.subTest(content=content):
                self.csv.write_text(content, encoding="utf-8")
                report = self._assert_rejected("EMPTY_CSV")
                self.assertEqual(report.assessment.evidence_integrity.status, "FAILED")

    def test_missing_required_header(self) -> None:
        text = self.csv.read_text(encoding="utf-8")
        self.csv.write_text(text.replace(",tolerance,", ",limit,", 1), encoding="utf-8")
        self._assert_rejected("INVALID_CSV_HEADER")

    def test_duplicate_and_unknown_headers(self) -> None:
        original = self.csv.read_text(encoding="utf-8")
        for suffix in ("unit", "unexpected"):
            with self.subTest(suffix=suffix):
                lines = original.splitlines()
                lines[0] += "," + suffix
                self.csv.write_text("\n".join(lines) + "\n", encoding="utf-8")
                self._assert_rejected("INVALID_CSV_HEADER")

    def test_malformed_row_widths_and_quotes(self) -> None:
        original = self.csv.read_text(encoding="utf-8")
        lines = original.splitlines()
        variants = {
            "extra": original + lines[1] + ",extra\n",
            "short": original + "only,two\n",
            "blank": original + "\n",
        }
        for name, content in variants.items():
            with self.subTest(name=name):
                self.csv.write_text(content, encoding="utf-8")
                self._assert_rejected("MALFORMED_CSV_ROW")
        self.csv.write_text(original + '"unterminated\n', encoding="utf-8")
        self._assert_rejected("CORRUPTED_CSV")

    def test_duplicate_benchmark_metric(self) -> None:
        rows = self._rows()
        rows.append(dict(rows[0]))
        self._write_rows(rows)
        self._assert_rejected("DUPLICATE_CSV_METRIC")

    def test_non_numeric_and_non_finite_values(self) -> None:
        original = self._rows()
        for column in ("measured", "analytical", "tolerance", "relative_error"):
            for value in ("abc", "NaN", "nan", "Inf", "-inf", "1e999", "1_000", ""):
                if column == "relative_error" and value == "":
                    continue
                with self.subTest(column=column, value=value):
                    rows = copy.deepcopy(original)
                    rows[0][column] = value
                    self._write_rows(rows)
                    report = self._assert_rejected("INVALID_CSV_NUMBER")
                    self.assertEqual(report.assessment.numerical_consistency.status, "FAILED")

    def test_invalid_claimed_ok(self) -> None:
        rows = self._rows()
        rows[0]["claimed_ok"] = "yes"
        self._write_rows(rows)
        self._assert_rejected("INVALID_CSV_BOOLEAN")

    def test_invalid_encoding(self) -> None:
        self.csv.write_bytes(b"\xff\xfe\x00")
        self._assert_rejected("CORRUPTED_CSV")

    def test_corrupted_metadata(self) -> None:
        variants = [
            ("{broken", "CORRUPTED_METADATA"),
            ("[]", "CORRUPTED_METADATA"),
            ('{"git": {}, "git": {}}', "CORRUPTED_METADATA"),
            ('{"git": NaN}', "CORRUPTED_METADATA"),
            ('{"git": "bad"}', "INVALID_METADATA"),
            ('{"benchmarks": {}}', "INVALID_METADATA"),
            ('{"schema_version": "9.0.0"}', "INVALID_METADATA"),
        ]
        for content, code in variants:
            with self.subTest(content=content):
                self.meta.write_text(content, encoding="utf-8")
                report = self._assert_rejected(code)
                self.assertEqual(report.assessment.evidence_integrity.status, "FAILED")
        self.meta.unlink()
        self._assert_rejected("CORRUPTED_METADATA")

    def test_tampered_hash_fails_integrity_only(self) -> None:
        meta = self._load(self.meta)
        meta["artifacts"][0]["sha256"] = "0" * 64
        self._save(self.meta, meta)
        report = self._verify()
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertEqual(_axes(report), ("FAILED", "PASSED", "INCOMPLETE"))
        self.assertIn("ARTIFACT_SHA256_MISMATCH", _codes(report))
        self.assertIn("CSV_INPUT_SHA256_MISMATCH", _codes(report))

    def test_unsafe_artifact_path_fails_integrity(self) -> None:
        meta = self._load(self.meta)
        meta["artifacts"][1]["path"] = "../outside.txt"
        self._save(self.meta, meta)
        report = self._verify()
        self.assertEqual(report.assessment.evidence_integrity.status, "FAILED")
        self.assertIn("UNSAFE_ARTIFACT_PATH", _codes(report))

    def test_metadata_with_json_input_is_rejected(self) -> None:
        path = self.bundle / "report.json"
        self._save(path, {"benchmarks": {}})
        report = verify_report_file(path, metadata_path=self.meta)
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("UNSUPPORTED_METADATA_FOR_JSON", _codes(report))


class TestContradictoryExternalReports(ExternalInteropTestCase):
    def test_claimed_ok_when_error_exceeds_tolerance(self) -> None:
        rows = self._rows()
        rows[0]["measured"] = "2.0"
        rows[0]["relative_error"] = ""
        self._write_rows(rows)
        report = self._verify()
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertEqual(_axes(report), ("PASSED", "FAILED", "COMPLETE"))
        self.assertIn("TOLERANCE_EXCEEDED", _codes(report))
        self.assertIn("CONTRADICTORY_OK_TRUE", _codes(report))

    def test_reported_relative_error_disagrees(self) -> None:
        rows = self._rows()
        rows[0]["relative_error"] = "0.004"
        self._write_rows(rows)
        report = self._verify()
        self.assertEqual(report.assessment.numerical_consistency.status, "FAILED")
        self.assertIn("REPORTED_ERROR_MISMATCH", _codes(report))

    def test_mixed_claims_are_checked_per_metric(self) -> None:
        rows = self._rows()
        rows[0]["measured"] = "2.0"
        rows[0]["relative_error"] = ""
        rows[1]["claimed_ok"] = "false"
        self._write_rows(rows)
        report = self._verify()
        self.assertEqual(report.verdict, VERDICT_FAILED)
        subjects = {f.subject for f in report.failed if f.code == "CONTRADICTORY_OK_FALSE"}
        self.assertIn(f"simply_supported_steel_beam.{rows[1]['metric']}", subjects)
        self.assertFalse(report.independent_math_ok)

    def test_conflicting_solver_and_evidence_type_across_rows(self) -> None:
        original = self._rows()
        for column, value in (
            ("solver", "another-solver"),
            ("solver_version", "99"),
            ("evidence_type", "physical_measurement"),
        ):
            with self.subTest(column=column):
                rows = copy.deepcopy(original)
                rows[1][column] = value
                self._write_rows(rows)
                self._assert_rejected("CONFLICTING_CSV_METADATA")

    def test_sidecar_evidence_type_conflict(self) -> None:
        meta = self._load(self.meta)
        meta["evidence_type"] = "physical_measurement"
        self._save(self.meta, meta)
        self._assert_rejected("CONTRADICTORY_EVIDENCE_TYPE")

    def test_physical_measurement_claim_with_solver_signals(self) -> None:
        rows = self._rows()
        for row in rows:
            row["evidence_type"] = "physical_measurement"
        self._write_rows(rows)
        report = self._verify()
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("CONTRADICTORY_EVIDENCE_TYPE", _codes(report))
        self.assertFalse(report.evidence_classification.is_physical_measurement)

    def test_conflicting_unit_fails_numerical_consistency(self) -> None:
        rows = self._rows()
        rows[0]["unit"] = "m"
        self._write_rows(rows)
        report = self._verify()
        self.assertEqual(report.assessment.numerical_consistency.status, "FAILED")
        self.assertIn("UNIT_CONFLICT", _codes(report))


class TestExternalOverwriteProtection(ExternalInteropTestCase):
    def test_csv_and_metadata_are_protected_without_artifacts_dir(self) -> None:
        spec = self.bundle / "steel_beam_spec.txt"
        link = self.base / "metadata-link.json"
        link.symlink_to(self.meta)
        targets = [self.csv, self.meta, self.policy, spec, link]
        for target in targets:
            for flag in ("--json-out", "--md-out"):
                with self.subTest(target=target.name, flag=flag):
                    before = target.read_bytes()
                    rc, _, err = self._cli(
                        [str(self.csv), "--metadata", str(self.meta),
                         "--policy", str(self.policy), flag, str(target)]
                    )
                    self.assertEqual(rc, 1)
                    self.assertIn("Refusing to write", err)
                    self.assertEqual(target.read_bytes(), before)

    def test_corrupted_metadata_and_csv_remain_protected(self) -> None:
        self.csv.write_text("", encoding="utf-8")
        self.meta.write_text("{broken", encoding="utf-8")
        safe = self.base / "safe.md"
        rc, _, _ = self._cli(
            [str(self.csv), "--metadata", str(self.meta),
             "--json-out", str(self.meta), "--md-out", str(safe)]
        )
        self.assertEqual(rc, 1)
        self.assertFalse(safe.exists())
        self.assertEqual(self.meta.read_text(encoding="utf-8"), "{broken")
        rc, _, _ = self._cli([str(self.csv), "--md-out", str(self.csv)])
        self.assertEqual(rc, 1)
        self.assertEqual(self.csv.read_text(encoding="utf-8"), "")

    def test_python_writer_protects_metadata(self) -> None:
        before = self.meta.read_bytes()
        with self.assertRaises(UnsafeOutputPathError):
            write_report_output(
                self.meta, "overwrite", input_path=self.csv, metadata_path=self.meta
            )
        self.assertEqual(self.meta.read_bytes(), before)

    def test_safe_output_is_written(self) -> None:
        output = self.base / "audit.json"
        rc, _, err = self._cli(self._demo_args() + ["--json-out", str(output)])
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(self._load(output)["verdict"], VERDICT_VERIFIED)


class TestGuardianIndependence(unittest.TestCase):
    def test_guardian_uses_only_standard_library_and_itself(self) -> None:
        package = GUARDIAN_ROOT / "src" / "gk_guardian"
        for path in sorted(package.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module or ""]
                for name in names:
                    with self.subTest(file=path.name, module=name):
                        self.assertIn(name.split(".")[0], sys.stdlib_module_names)


if __name__ == "__main__":
    unittest.main()
