"""Regression tests for mandatory auditor criteria, exact unit suffixes, and full scans."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import copy
import csv
from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
import unittest.mock
from typing import Any

from gk_guardian import checks
from gk_guardian.__main__ import main
from gk_guardian.assessment import has_concrete_requirements
from gk_guardian.policy import parse_evidence_policy
from gk_guardian.report import render_markdown_report
from gk_guardian.units import infer_unit_from_key, suffix_problem
from gk_guardian.verifier import verify_report_data, verify_report_file

VERIFIED = "VERIFIED_REQUIRES_HUMAN_REVIEW"
INCOMPLETE = "INCOMPLETE_EVIDENCE"
FAILED = "FAILED"
MISSING = "MISSING_AUDITOR_ACCEPTANCE_CRITERIA"
DEFAULT = object()


class FollowupFixture(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()
        self.add_file("spec.txt")
        self.payload: dict[str, Any] = {
            "schema_version": "1.0.0",
            "evidence_type": "simulated",
            "generated_at_utc": "2026-12-26T00:00:00Z",
            "git": {"commit_sha": "a" * 40},
            "ci": {"run_url": "https://ci.example/run/1"},
            "environment": {"os": "Linux", "machine": "x86_64", "python_version": "3.12.0"},
            "benchmarks": {},
            "artifacts": [self.entry("spec.txt")],
        }
        self.set_metric("deflection_mm", "mm")

    @property
    def bench(self) -> dict[str, Any]:
        return self.payload["benchmarks"]["beam"]

    def add_file(self, name: str, content: str = "evidence\n") -> Path:
        path = self.artifacts / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def entry(self, name: str) -> dict[str, Any]:
        data = (self.artifacts / name).read_bytes()
        return {
            "benchmark": "beam",
            "role": "input_specification",
            "path": name,
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    def set_metric(self, metric: str, unit: str | None) -> None:
        self.metric_name = metric
        self.unit = unit
        self.payload["benchmarks"]["beam"] = {
            "ok": True,
            "solver": "calculix",
            "solver_version": "2.21",
            "measured": {metric: 1.0},
            "analytical": {metric: 1.0},
            "relative_error": {metric: 0.0},
            "tolerance": {metric: 0.01},
            "units": {} if unit is None else {metric: unit},
        }

    def policy(self, **extra: Any) -> dict[str, Any]:
        policy: dict[str, Any] = {
            "acceptance_criteria": {
                "beam": {
                    self.metric_name: {
                        "expected_unit": self.unit or "mm",
                        "max_relative_error": 0.01,
                    }
                }
            }
        }
        policy.update(extra)
        return policy

    def verify(self, policy: Any = DEFAULT, *, directory: bool = True) -> Any:
        return verify_report_data(
            self.payload,
            artifacts_dir=self.artifacts if directory else None,
            policy=self.policy() if policy is DEFAULT else policy,
        )

    def cli(self, policy: Any = DEFAULT, *, directory: bool = True) -> tuple[int, dict[str, Any]]:
        report_path = self.root / "report.json"
        report_path.write_text(json.dumps(self.payload), encoding="utf-8")
        args = ["verify", str(report_path), "--format", "json"]
        if directory:
            args.extend(["--artifacts-dir", str(self.artifacts)])
        if policy is not None:
            policy_path = self.root / "policy.json"
            selected = self.policy() if policy is DEFAULT else policy
            policy_path.write_text(json.dumps(selected), encoding="utf-8")
            args.extend(["--policy", str(policy_path)])
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(args)
        self.assertEqual(err.getvalue(), "")
        return code, json.loads(out.getvalue())

    def codes(self, report: Any) -> set[str]:
        return {
            f.code
            for f in report.passed + report.failed + report.missing + report.human_review
        }

    def assert_verified(self, report: Any) -> None:
        details = [(f.code, f.message) for f in report.failed + report.missing]
        self.assertEqual(report.verdict, VERIFIED, details)
        self.assertEqual(report.assessment.evidence_completeness.status, "COMPLETE")
        for bench in report.benchmarks:
            for metric in bench.metrics:
                self.assertTrue(metric.passed)
                self.assertEqual(metric.acceptance_source, "auditor")

    def assert_incomplete(self, report: Any, completeness: str, code: str) -> None:
        details = [(f.code, f.message) for f in report.failed + report.missing]
        self.assertEqual(report.verdict, INCOMPLETE, details)
        self.assertEqual(report.assessment.evidence_completeness.status, completeness)
        self.assertIn(code, {f.code for f in report.missing})

    def csv_verify(self, policy: Any) -> Any:
        stream = io.StringIO()
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow([
            "benchmark", "metric", "unit", "measured", "analytical",
            "relative_error", "tolerance", "claimed_ok", "solver",
            "solver_version", "evidence_type",
        ])
        writer.writerow([
            "beam", self.metric_name, self.unit, "1.0", "1.0", "0.0", "0.01",
            "true", "calculix", "2.21", "simulated",
        ])
        path = self.add_file("results.csv", stream.getvalue())
        metadata = {
            key: copy.deepcopy(self.payload[key])
            for key in ("schema_version", "generated_at_utc", "git", "ci", "environment")
        }
        metadata["artifacts"] = [self.entry("spec.txt"), self.entry("results.csv")]
        meta_path = self.root / "metadata.json"
        meta_path.write_text(json.dumps(metadata), encoding="utf-8")
        return verify_report_file(
            path, artifacts_dir=self.artifacts, metadata_path=meta_path, policy=policy
        )


class TestMandatoryAuditorCriteria(FollowupFixture):
    def test_explicit_auditor_criteria_verify_json_csv_and_cli(self) -> None:
        self.assert_verified(self.verify())
        self.assert_verified(self.verify(parse_evidence_policy(self.policy())))
        code, report = self.cli()
        self.assertEqual(code, 0)
        self.assertEqual(report["verdict"], VERIFIED)
        self.assert_verified(self.csv_verify(self.policy()))

    def test_no_policy_and_empty_policies_are_unverified(self) -> None:
        policies = [None, {}, {"name": "empty"}, {"policy_version": "1"}, {"required_metrics": {}}]
        for policy in policies:
            with self.subTest(policy=policy):
                report = self.verify(policy)
                self.assert_incomplete(report, "UNVERIFIED", MISSING)
                metric = report.benchmarks[0].metrics[0]
                self.assertFalse(metric.passed)
                self.assertEqual(metric.acceptance_source, "missing")
                self.assertNotIn("METRIC_VERIFIED", self.codes(report))
                self.assertIn("**UNVERIFIED**", render_markdown_report(report))
                code, data = self.cli(policy)
                self.assertEqual(code, 2)
                self.assertEqual(data["verdict"], INCOMPLETE)

    def test_active_policy_without_criteria_is_incomplete(self) -> None:
        policies = [
            {"required_benchmarks": ["beam"]},
            {"required_artifact_paths": ["spec.txt"]},
            {"require_full_artifacts_scan": True},
            {"required_metrics": {"beam": ["deflection_mm"]}},
        ]
        for policy in policies:
            with self.subTest(policy=policy):
                self.assert_incomplete(self.verify(policy), "INCOMPLETE", MISSING)
                code, _ = self.cli(policy)
                self.assertEqual(code, 2)

    def test_partial_criteria_do_not_fall_back_to_exporter(self) -> None:
        for field, value in (
            ("measured", 2.0), ("analytical", 2.0), ("relative_error", 0.0),
            ("tolerance", 0.01), ("units", "mm"),
        ):
            self.bench[field]["extra_mm"] = value
        report = self.verify()
        self.assert_incomplete(report, "INCOMPLETE", MISSING)
        metrics = {m.metric: m for m in report.benchmarks[0].metrics}
        self.assertTrue(metrics["deflection_mm"].passed)
        self.assertFalse(metrics["extra_mm"].passed)
        self.assertEqual(
            [f.subject for f in report.missing if f.code == MISSING], ["beam.extra_mm"]
        )
        code, _ = self.cli()
        self.assertEqual(code, 2)

    def test_criteria_for_another_benchmark_do_not_apply(self) -> None:
        self.payload["benchmarks"]["other"] = copy.deepcopy(self.bench)
        report = self.verify()
        self.assert_incomplete(report, "INCOMPLETE", MISSING)
        self.assertIn("other.deflection_mm", {f.subject for f in report.missing})

    def test_csv_without_criteria_is_incomplete(self) -> None:
        self.assert_incomplete(self.csv_verify(None), "UNVERIFIED", MISSING)
        self.assert_incomplete(
            self.csv_verify({"required_benchmarks": ["beam"]}), "INCOMPLETE", MISSING
        )

    def test_direct_error_metric_requires_auditor_criteria(self) -> None:
        self.set_metric("residual", None)
        self.bench.update(
            measured={"residual_error": 0.001},
            analytical={},
            relative_error={"residual": 0.001},
            tolerance={"residual": 0.01},
            units={},
        )
        report = self.verify(None)
        self.assert_incomplete(report, "UNVERIFIED", MISSING)
        self.assertNotIn("DIRECT_ERROR_METRIC_VERIFIED", self.codes(report))
        self.unit = "dimensionless"
        controlled = self.verify()
        self.assert_verified(controlled)
        self.assertIn("DIRECT_ERROR_METRIC_VERIFIED", self.codes(controlled))

    def test_actual_failure_takes_precedence_over_missing_criteria(self) -> None:
        self.bench["measured"]["deflection_mm"] = 2.0
        self.bench["relative_error"]["deflection_mm"] = 1.0
        self.bench["ok"] = False
        report = self.verify(None)
        self.assertEqual(report.verdict, FAILED)
        self.assertIn("TOLERANCE_EXCEEDED", {f.code for f in report.failed})
        self.assertIn(MISSING, {f.code for f in report.missing})
        tick = chr(96)
        prefix = f"| {tick}beam{tick} | {tick}deflection_mm{tick}"
        rows = [
            line for line in render_markdown_report(report).splitlines()
            if line.startswith(prefix)
        ]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].endswith("**FAIL** |"))
        code, _ = self.cli(None)
        self.assertEqual(code, 1)

    def test_invalid_criteria_fail(self) -> None:
        for criteria in ({}, None, {"beam": {}}, {"beam": {"deflection_mm": {"expected_unit": "mm"}}}):
            with self.subTest(criteria=criteria):
                report = self.verify({"acceptance_criteria": criteria})
                self.assertEqual(report.verdict, FAILED)
                self.assertIn("INVALID_POLICY", self.codes(report))
                self.assertEqual(report.assessment.evidence_completeness.status, "UNVERIFIED")

    def test_report_supplied_criteria_are_not_trusted(self) -> None:
        self.bench["acceptance_criteria"] = self.policy()["acceptance_criteria"]["beam"]
        report = self.verify(None)
        self.assertEqual(report.verdict, FAILED)
        self.assertIn("UNTRUSTED_ACCEPTANCE_CRITERIA", self.codes(report))
        self.assertIn(MISSING, {f.code for f in report.missing})


class TestExactUnitSuffixes(FollowupFixture):
    def test_nanometers_and_newton_meters_are_distinct(self) -> None:
        cases = [
            ("length_nm", "nm"),
            ("moment_Nm", "N*m"),
            ("moment_Nm", "N.m"),
            ("moment_Nm", "N·m"),
            ("torque_N_m", "N*m"),
            ("torque_N_m", "N.m"),
            ("torque_N_m", "N·m"),
        ]
        for metric, unit in cases:
            with self.subTest(metric=metric, unit=unit):
                self.set_metric(metric, unit)
                self.assertIsNone(suffix_problem(metric))
                self.assert_verified(self.verify())
                self.assert_verified(self.csv_verify(self.policy()))
        self.assertEqual(infer_unit_from_key("length_nm"), "nm")
        self.assertEqual(infer_unit_from_key("moment_Nm"), "N*m")
        self.assertEqual(infer_unit_from_key("torque_N_m"), "N*m")

    def test_conflicting_nanometer_and_torque_units_fail(self) -> None:
        cases = [
            ("length_nm", "N*m"),
            ("moment_Nm", "nm"),
            ("torque_N_m", "nm"),
            ("torque_N_m", "m"),
            ("moment_nm", "N*m"),
        ]
        for metric, unit in cases:
            with self.subTest(metric=metric, unit=unit):
                self.set_metric(metric, unit)
                report = self.verify(None)
                self.assertEqual(report.verdict, FAILED)
                self.assertIn("UNIT_CONFLICT", {f.code for f in report.failed})
                self.assertFalse(report.benchmarks[0].metrics[0].passed)
                controlled = self.verify()
                self.assertEqual(controlled.verdict, FAILED)
                self.assertIn("INVALID_POLICY", self.codes(controlled))
                self.assertEqual(self.csv_verify(None).verdict, FAILED)

    def test_exact_si_suffixes(self) -> None:
        cases = {
            "ms": "ms", "mm": "mm", "mN": "mN", "MN": "MN", "km": "km",
            "Pa": "Pa", "kN": "kN", "MPa": "MPa", "GPa": "GPa",
            "mW": "mW", "MW": "MW", "MJ": "MJ", "kJ": "kJ", "mg": "mg",
            "ns": "ns", "us": "us", "mm_s": "mm/s", "km_h": "km/h",
            "Pa_s": "Pa*s", "kNm": "kN*m", "m_s": "m/s",
            # Established lowercase metric-name conventions.
            "pa": "Pa", "kn": "kN", "mpa": "MPa", "gpa": "GPa",
        }
        for suffix, unit in cases.items():
            metric = "value_" + suffix
            with self.subTest(suffix=suffix):
                self.assertEqual(infer_unit_from_key(metric), unit)
                self.assertIsNone(suffix_problem(metric))
                self.set_metric(metric, unit)
                self.assert_verified(self.verify())

    def test_ambiguous_and_miscased_suffixes_are_rejected(self) -> None:
        suffixes = [
            "NM", "nM", "mn", "Mn", "n_m", "N_M", "Ms", "MS", "mS",
            "Mm", "MM", "mM", "Km", "KM", "PA", "pA", "KN", "Kn",
            "mPa", "MPA", "GPA", "mw", "Mw", "mj", "mJ", "Mj",
            "M", "S", "N_s", "kg_m", "kN_m", "N_mm",
        ]
        for suffix in suffixes:
            metric = "value_" + suffix
            with self.subTest(suffix=suffix):
                self.assertIsNone(infer_unit_from_key(metric))
                problem = suffix_problem(metric)
                self.assertIsNotNone(problem)
                self.assertIn(metric, problem or "")
                self.set_metric(metric, "mm")
                report = self.verify(None)
                self.assertEqual(report.verdict, FAILED)
                self.assertIn("UNIT_CONFLICT", {f.code for f in report.failed})
                self.assertFalse(report.benchmarks[0].metrics[0].passed)
                controlled = self.verify()
                self.assertEqual(controlled.verdict, FAILED)
                self.assertIn("INVALID_POLICY", self.codes(controlled))

    def test_distinct_valid_suffixes_reject_other_units(self) -> None:
        cases = [
            ("power_mW", "MW"), ("power_MW", "mW"),
            ("force_mN", "MN"), ("force_MN", "mN"),
            ("distance_km", "m"), ("energy_MJ", "kJ"),
            ("velocity_mm_s", "s"),
        ]
        for metric, unit in cases:
            with self.subTest(metric=metric, unit=unit):
                self.set_metric(metric, unit)
                report = self.verify(None)
                self.assertEqual(report.verdict, FAILED)
                self.assertIn("UNIT_CONFLICT", self.codes(report))

    def test_custom_metric_names_still_use_explicit_units(self) -> None:
        self.assertIsNone(infer_unit_from_key("custom_value"))
        self.assertIsNone(suffix_problem("custom_value"))
        self.set_metric("custom_value", "nm")
        self.assert_verified(self.verify())


class TestFullArtifactsScanCompleteness(FollowupFixture):
    def scan_policy(self, **extra: Any) -> dict[str, Any]:
        return self.policy(require_full_artifacts_scan=True, **extra)

    def test_all_files_including_hidden_files_are_complete_without_case_dir(self) -> None:
        for name in (".hidden", ".private/nested.txt", "nested/data.txt"):
            self.add_file(name)
            self.payload["artifacts"].append(self.entry(name))
        self.assertNotIn("case_dir", json.dumps(self.payload))
        report = self.verify(self.scan_policy())
        self.assert_verified(report)
        self.assertEqual(report.assessment.evidence_integrity.status, "PASSED")
        self.assertEqual(report.assessment.numerical_consistency.status, "PASSED")
        code, _ = self.cli(self.scan_policy())
        self.assertEqual(code, 0)

    def test_extra_ordinary_and_hidden_files_are_incomplete(self) -> None:
        for name in ("extra.txt", ".hidden", ".private/nested.txt"):
            with self.subTest(name=name):
                path = self.add_file(name)
                try:
                    report = self.verify(self.scan_policy())
                    self.assert_incomplete(report, "INCOMPLETE", "INCOMPLETE_DIRECTORY_COVERAGE")
                    code, _ = self.cli(self.scan_policy())
                    self.assertEqual(code, 2)
                finally:
                    path.unlink()

    def test_unreadable_subdirectory_is_incomplete(self) -> None:
        sub = self.artifacts / "locked"
        sub.mkdir()
        real_walk = os.walk

        def failing_walk(top: Any, *args: Any, **kwargs: Any) -> Any:
            yield from real_walk(top, *args, **kwargs)
            onerror = kwargs.get("onerror")
            self.assertIsNotNone(onerror)
            onerror(PermissionError(13, "Permission denied", str(sub)))

        with unittest.mock.patch.object(checks.os, "walk", side_effect=failing_walk):
            report = self.verify(self.scan_policy())
            code, _ = self.cli(self.scan_policy())
        self.assert_incomplete(report, "INCOMPLETE", "DIRECTORY_TRAVERSAL_ERROR")
        self.assertIn("INCOMPLETE_DIRECTORY_COVERAGE", self.codes(report))
        self.assertEqual(code, 2)

    def test_actual_permission_error_is_incomplete(self) -> None:
        sub = self.artifacts / "locked"
        sub.mkdir()
        os.chmod(sub, 0)
        try:
            # Root can still read mode-000 directories; simulate the OS error there.
            if os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0:
                real_scandir = os.scandir

                def denied(path: Any = ".") -> Any:
                    if os.fspath(path) == str(sub.resolve()):
                        raise PermissionError(13, "Permission denied", str(sub))
                    return real_scandir(path)

                with unittest.mock.patch("os.scandir", side_effect=denied):
                    report = self.verify(self.scan_policy())
            else:
                report = self.verify(self.scan_policy())
        finally:
            os.chmod(sub, 0o755)
        self.assert_incomplete(report, "INCOMPLETE", "DIRECTORY_TRAVERSAL_ERROR")

    def test_missing_artifacts_directory_is_incomplete(self) -> None:
        report = self.verify(self.scan_policy(), directory=False)
        self.assert_incomplete(report, "INCOMPLETE", "UNVERIFIED_DIRECTORY_CONTENTS")
        code, _ = self.cli(self.scan_policy(), directory=False)
        self.assertEqual(code, 2)
        missing = verify_report_data(
            self.payload,
            artifacts_dir=self.root / "does-not-exist",
            policy=self.scan_policy(),
        )
        self.assert_incomplete(missing, "INCOMPLETE", "UNVERIFIED_DIRECTORY_CONTENTS")

    def test_contradictory_directory_policy_is_invalid(self) -> None:
        policy = self.scan_policy(require_complete_directory_coverage=False)
        direct = replace(
            parse_evidence_policy(self.scan_policy()),
            require_complete_directory_coverage=False,
        )
        for candidate in (policy, direct):
            with self.subTest(candidate=type(candidate).__name__):
                report = self.verify(candidate)
                self.assertEqual(report.verdict, FAILED)
                self.assertIn("INVALID_POLICY", {f.code for f in report.failed})
                self.assertEqual(report.assessment.evidence_completeness.status, "UNVERIFIED")
        code, _ = self.cli(policy)
        self.assertEqual(code, 1)

    def test_invalid_direct_directory_flags_fail(self) -> None:
        direct = replace(
            parse_evidence_policy(self.policy()),
            require_full_artifacts_scan="yes",  # type: ignore[arg-type]
        )
        report = self.verify(direct)
        self.assertEqual(report.verdict, FAILED)
        self.assertIn("INVALID_POLICY", self.codes(report))

    def test_full_scan_flag_alone_is_an_active_requirement(self) -> None:
        parsed = parse_evidence_policy({"require_full_artifacts_scan": True})
        self.assertTrue(has_concrete_requirements(parsed))
        self.assertFalse(
            has_concrete_requirements(
                parse_evidence_policy({"require_full_artifacts_scan": False})
            )
        )
        self.assert_verified(self.verify(self.scan_policy()))
        self.assert_incomplete(
            self.verify({"require_full_artifacts_scan": True}), "INCOMPLETE", MISSING
        )
        self.add_file("extra.txt")
        report = self.verify({"require_full_artifacts_scan": True})
        self.assert_incomplete(report, "INCOMPLETE", "INCOMPLETE_DIRECTORY_COVERAGE")
        self.assertNotIn(
            "EMPTY_REQUIRED_EVIDENCE_POLICY", report.assessment.evidence_completeness.codes
        )

    def test_changed_or_missing_manifest_file_is_not_complete(self) -> None:
        self.add_file("spec.txt", "changed\n")
        changed = self.verify(self.scan_policy())
        self.assertEqual(changed.verdict, FAILED)
        self.assertNotEqual(changed.assessment.evidence_completeness.status, "COMPLETE")
        (self.artifacts / "spec.txt").unlink()
        self.add_file("other.txt")
        self.payload["artifacts"].append(self.entry("other.txt"))
        missing = self.verify(self.scan_policy())
        self.assert_incomplete(missing, "INCOMPLETE", "UNAVAILABLE_ARTIFACT_FILE")

    def test_unlisted_internal_symlinks_are_incomplete(self) -> None:
        for name, target in (("alias.txt", self.artifacts / "spec.txt"), (".alias", self.artifacts)):
            with self.subTest(name=name):
                link = self.artifacts / name
                link.symlink_to(target)
                try:
                    report = self.verify(self.scan_policy())
                    self.assert_incomplete(report, "INCOMPLETE", "INCOMPLETE_DIRECTORY_COVERAGE")
                finally:
                    link.unlink()

    def test_full_scan_remains_optional(self) -> None:
        self.add_file("extra.txt")
        self.assert_verified(self.verify(self.policy(require_full_artifacts_scan=False)))


if __name__ == "__main__":
    unittest.main()
