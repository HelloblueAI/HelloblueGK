"""Regression tests for required metrics per benchmark in evidence policies."""

from __future__ import annotations

import contextlib
import copy
import csv
import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from typing import Any

from gk_guardian import (
    VERDICT_FAILED,
    VERDICT_INCOMPLETE,
    VERDICT_VERIFIED,
    render_json_report,
    render_markdown_report,
    verify_report_file,
)
from gk_guardian.__main__ import main as cli_main
from gk_guardian.assessment import has_concrete_requirements
from gk_guardian.csv_adapter import parse_csv_report
from gk_guardian.policy import parse_evidence_policy

DEMO = Path(__file__).resolve().parents[1] / "examples" / "external_steel_beam"
BENCH = "simply_supported_steel_beam"
METRICS = ["midspan_deflection_mm", "max_bending_stress_mpa", "support_reaction_kn"]
METRIC_FIELDS = ("measured", "analytical", "relative_error", "tolerance", "units")


def _axes(report: Any) -> tuple[str, str, str]:
    a = report.assessment
    return (
        a.evidence_integrity.status,
        a.numerical_consistency.status,
        a.evidence_completeness.status,
    )


class TestRequiredMetricsPolicy(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.bundle = self.base / "bundle"
        shutil.copytree(DEMO, self.bundle)
        self.csv = self.bundle / "steel_beam_results.csv"
        self.meta = self.bundle / "steel_beam_metadata.json"
        self.policy_path = self.bundle / "steel_beam_policy.json"
        self.json_path = self.base / "report.json"
        self.policy = self._load(self.policy_path)

    def _load(self, path: Path) -> Any:
        return json.loads(path.read_text(encoding="utf-8"))

    def _save(self, path: Path, data: Any) -> None:
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def _csv_verify(self, policy: Any = None, *, no_policy: bool = False) -> Any:
        kwargs: dict[str, Any] = {
            "artifacts_dir": self.bundle,
            "metadata_path": self.meta,
        }
        if not no_policy:
            kwargs["policy"] = self.policy if policy is None else policy
        return verify_report_file(self.csv, **kwargs)

    def _json_payload(self) -> dict[str, Any]:
        payload, findings = parse_csv_report(
            self.csv.read_text(encoding="utf-8"), metadata=self._load(self.meta)
        )
        self.assertEqual(findings, [])
        return payload

    def _json_verify(self, payload: dict[str, Any], policy: Any = None) -> Any:
        self._save(self.json_path, payload)
        return verify_report_file(
            self.json_path,
            artifacts_dir=self.bundle,
            policy=self.policy if policy is None else policy,
        )

    def _remove_csv_metric(self, metric: str, rehash: bool = True) -> None:
        with self.csv.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            fields = list(reader.fieldnames or [])
            rows = [row for row in reader if row["metric"] != metric]
        with self.csv.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        if rehash:
            meta = self._load(self.meta)
            data = self.csv.read_bytes()
            for item in meta["artifacts"]:
                if item["path"] == self.csv.name:
                    item["sha256"] = hashlib.sha256(data).hexdigest()
                    item["size_bytes"] = len(data)
            self._save(self.meta, meta)

    def _remove_json_metric(self, payload: dict[str, Any], metric: str) -> None:
        bench = payload["benchmarks"][BENCH]
        for name in METRIC_FIELDS:
            bench[name].pop(metric, None)

    def _legacy_policy(self) -> dict[str, Any]:
        policy = copy.deepcopy(self.policy)
        policy.pop("required_metrics")
        return policy

    def _metrics_only(self) -> dict[str, Any]:
        return {
            "required_metrics": {BENCH: list(METRICS)},
            "optional_provenance_fields": ["ci.run_url"],
        }

    def _assert_complete(self, report: Any) -> None:
        self.assertEqual(report.verdict, VERDICT_VERIFIED)
        self.assertEqual(_axes(report), ("PASSED", "PASSED", "COMPLETE"))

    def _assert_missing_metric(self, report: Any, metric: str) -> None:
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertEqual(_axes(report), ("PASSED", "PASSED", "INCOMPLETE"))
        missing = [f for f in report.missing if f.code == "MISSING_REQUIRED_METRIC"]
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0].subject, f"policy.metric.{BENCH}.{metric}")
        self.assertIn(metric, missing[0].message)
        self.assertIn(
            "MISSING_REQUIRED_METRIC",
            report.assessment.evidence_completeness.codes,
        )

    def test_demo_policy_declares_all_three_metrics(self) -> None:
        self.assertEqual(self.policy["required_metrics"], {BENCH: METRICS})

    def test_all_required_metrics_present_in_csv_and_json(self) -> None:
        for report in (self._csv_verify(), self._json_verify(self._json_payload())):
            with self.subTest(format=report.input_format):
                self._assert_complete(report)
                present = [f for f in report.passed if f.code == "POLICY_METRIC_PRESENT"]
                self.assertEqual(
                    [f.subject for f in present],
                    [f"policy.metric.{BENCH}.{metric}" for metric in METRICS],
                )

    def test_csv_removed_metric_with_updated_hash_is_incomplete(self) -> None:
        original = self.csv.read_bytes()
        original_meta = self.meta.read_bytes()
        for metric in METRICS:
            with self.subTest(metric=metric):
                self.csv.write_bytes(original)
                self.meta.write_bytes(original_meta)
                self._remove_csv_metric(metric)
                report = self._csv_verify()
                self._assert_missing_metric(report, metric)
                self.assertEqual(report.failed, [])
                data = json.loads(render_json_report(report))
                self.assertEqual(
                    data["assessment"]["evidence_completeness"]["status"], "INCOMPLETE"
                )
                self.assertIn("MISSING_REQUIRED_METRIC", render_markdown_report(report))

    def test_csv_removed_metric_without_updated_hash_fails_integrity(self) -> None:
        self._remove_csv_metric("support_reaction_kn", rehash=False)
        report = self._csv_verify()
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertEqual(report.assessment.evidence_integrity.status, "FAILED")
        self.assertEqual(report.assessment.evidence_completeness.status, "INCOMPLETE")

    def test_json_removed_metric_with_updated_hash_is_incomplete(self) -> None:
        original = self._json_payload()
        export = self.bundle / "exported_results.json"
        for metric in METRICS:
            with self.subTest(metric=metric):
                payload = copy.deepcopy(original)
                self._save(export, payload["benchmarks"])
                entry = {
                    "benchmark": BENCH,
                    "role": "json_results",
                    "path": export.name,
                    "sha256": hashlib.sha256(export.read_bytes()).hexdigest(),
                }
                payload["artifacts"].append(entry)
                self._assert_complete(self._json_verify(payload))

                self._remove_json_metric(payload, metric)
                self._save(export, payload["benchmarks"])
                entry["sha256"] = hashlib.sha256(export.read_bytes()).hexdigest()
                self._assert_missing_metric(self._json_verify(payload), metric)

    def test_partial_or_null_json_metric_is_missing(self) -> None:
        metric = "support_reaction_kn"
        for mode in ("removed", "null"):
            with self.subTest(mode=mode):
                payload = self._json_payload()
                measured = payload["benchmarks"][BENCH]["measured"]
                if mode == "removed":
                    del measured[metric]
                else:
                    measured[metric] = None
                report = self._json_verify(payload)
                self.assertNotEqual(report.verdict, VERDICT_VERIFIED)
                self.assertEqual(
                    report.assessment.evidence_completeness.status, "INCOMPLETE"
                )
                self.assertIn(
                    "MISSING_REQUIRED_METRIC", {f.code for f in report.missing}
                )

    def test_absent_benchmark_is_incomplete(self) -> None:
        for include_required_benchmarks in (False, True):
            with self.subTest(required_benchmarks=include_required_benchmarks):
                policy = self._metrics_only()
                policy["required_metrics"]["absent_case"] = ["support_reaction_kn"]
                if include_required_benchmarks:
                    policy["required_benchmarks"] = ["absent_case"]
                for report in (
                    self._csv_verify(policy),
                    self._json_verify(self._json_payload(), policy),
                ):
                    self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
                    self.assertEqual(_axes(report), ("PASSED", "PASSED", "INCOMPLETE"))
                    missing = [
                        f for f in report.missing
                        if f.code == "MISSING_REQUIRED_BENCHMARK"
                        and f.subject == "policy.benchmark.absent_case"
                    ]
                    self.assertEqual(len(missing), 1)

    def test_metrics_are_scoped_to_their_own_benchmark(self) -> None:
        payload = self._json_payload()
        first = payload["benchmarks"][BENCH]
        second = copy.deepcopy(first)
        self._remove_json_metric(payload, "support_reaction_kn")
        payload["benchmarks"]["another_case"] = second
        report = self._json_verify(payload, self._metrics_only())
        self._assert_missing_metric(report, "support_reaction_kn")

        policy = {
            "required_metrics": {
                "another_case": ["support_reaction_kn"],
                BENCH: ["midspan_deflection_mm"],
            },
            "optional_provenance_fields": ["ci.run_url"],
        }
        criteria = self.policy["acceptance_criteria"][BENCH]
        policy["acceptance_criteria"] = {
            BENCH: {
                name: copy.deepcopy(criteria[name])
                for name in ("midspan_deflection_mm", "max_bending_stress_mpa")
            },
            "another_case": copy.deepcopy(criteria),
        }
        self._assert_complete(self._json_verify(payload, policy))

        duplicate = copy.deepcopy(first)
        complete = copy.deepcopy(second)
        payload["benchmarks"] = [complete, duplicate]
        complete["benchmark"] = BENCH
        duplicate["benchmark"] = BENCH
        report = self._json_verify(payload, self._metrics_only())
        self.assertEqual(report.assessment.evidence_completeness.status, "INCOMPLETE")
        self.assertIn("MISSING_REQUIRED_METRIC", {f.code for f in report.missing})

    def test_legacy_json_formats_and_benchmark_aliases(self) -> None:
        payload = self._json_payload()
        bench = payload["benchmarks"][BENCH]
        listed = copy.deepcopy(payload)
        listed["benchmarks"] = [dict(copy.deepcopy(bench), benchmark=BENCH)]
        self._assert_complete(self._json_verify(listed))

        aliased = copy.deepcopy(payload)
        aliased["benchmarks"] = {
            "internal_key": dict(copy.deepcopy(bench), benchmark=BENCH)
        }
        self._assert_complete(self._json_verify(aliased))

        single = {k: v for k, v in payload.items() if k != "benchmarks"}
        single.update(copy.deepcopy(bench))
        single["benchmark"] = BENCH
        self._assert_complete(self._json_verify(single))
        for name in METRIC_FIELDS:
            single[name].pop("support_reaction_kn", None)
        self._assert_missing_metric(
            self._json_verify(single), "support_reaction_kn"
        )

    def test_zero_is_present_and_extra_metrics_are_allowed(self) -> None:
        payload = self._json_payload()
        bench = payload["benchmarks"][BENCH]
        bench["measured"]["custom_value"] = 0
        bench["analytical"]["custom_value"] = 0
        bench["tolerance"]["custom_value"] = 0.005
        bench["units"]["custom_value"] = "dimensionless"
        policy = {
            "required_metrics": {BENCH: ["custom_value"]},
            "optional_provenance_fields": ["ci.run_url"],
        }
        report = self._json_verify(payload, policy)
        self.assertIn("POLICY_METRIC_PRESENT", {f.code for f in report.passed})
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn(
            "MISSING_AUDITOR_ACCEPTANCE_CRITERIA", {f.code for f in report.missing}
        )
        auditor_policy = copy.deepcopy(self.policy)
        auditor_policy["acceptance_criteria"][BENCH]["custom_value"] = {
            "max_relative_error": 0.005,
            "expected_unit": "dimensionless",
        }
        self._assert_complete(self._json_verify(payload, auditor_policy))
        policy["acceptance_criteria"] = copy.deepcopy(auditor_policy["acceptance_criteria"])
        self._assert_complete(self._json_verify(payload, policy))

    def test_metrics_only_policy_is_active(self) -> None:
        bare = {"required_metrics": {BENCH: list(METRICS)}}
        self.assertTrue(has_concrete_requirements(parse_evidence_policy(bare)))
        report = self._csv_verify(bare)
        self.assertNotIn(
            "EMPTY_REQUIRED_EVIDENCE_POLICY",
            report.assessment.evidence_completeness.codes,
        )
        self.assertEqual(
            sum(f.code == "POLICY_METRIC_PRESENT" for f in report.passed), 3
        )
        without_criteria = self._csv_verify(self._metrics_only())
        self.assertEqual(without_criteria.verdict, VERDICT_INCOMPLETE)
        self.assertEqual(
            without_criteria.assessment.evidence_completeness.status, "INCOMPLETE"
        )
        controlled = self._metrics_only()
        controlled["acceptance_criteria"] = copy.deepcopy(self.policy["acceptance_criteria"])
        self._assert_complete(self._csv_verify(controlled))
        self._assert_complete(
            self._json_verify(self._json_payload(), controlled)
        )
        self._remove_csv_metric("max_bending_stress_mpa")
        self._assert_missing_metric(
            self._csv_verify(self._metrics_only()), "max_bending_stress_mpa"
        )

    def test_malformed_required_metrics_are_invalid(self) -> None:
        malformed: list[Any] = [
            None,
            [],
            ["midspan_deflection_mm"],
            "midspan_deflection_mm",
            3,
            True,
            {"": ["midspan_deflection_mm"]},
            {"   ": ["midspan_deflection_mm"]},
            {BENCH: "midspan_deflection_mm"},
            {BENCH: {"midspan_deflection_mm": True}},
            {BENCH: None},
            {BENCH: []},
            {BENCH: [""]},
            {BENCH: ["  "]},
            {BENCH: [1]},
            {BENCH: [None]},
            {BENCH: [True]},
            {BENCH: [["midspan_deflection_mm"]]},
            {BENCH: ["midspan_deflection_mm", 2]},
            {BENCH: ["midspan_deflection_mm"], f" {BENCH} ": ["support_reaction_kn"]},
        ]
        for value in malformed:
            for with_other_requirements in (False, True):
                with self.subTest(value=value, combined=with_other_requirements):
                    policy = self._legacy_policy() if with_other_requirements else {}
                    policy["required_metrics"] = value
                    parsed = parse_evidence_policy(policy)
                    self.assertTrue(parsed.parse_errors)
                    report = self._csv_verify(policy)
                    self.assertEqual(report.verdict, VERDICT_FAILED)
                    self.assertEqual(
                        report.assessment.evidence_completeness.status, "UNVERIFIED"
                    )
                    self.assertIn("INVALID_POLICY", {f.code for f in report.failed})

        parsed = parse_evidence_policy({"required_metrics": {1: ["metric"]}})
        self.assertTrue(parsed.parse_errors)
        self._save(self.policy_path, {"required_metrics": []})
        report = verify_report_file(
            self.csv,
            artifacts_dir=self.bundle,
            metadata_path=self.meta,
            policy_path=self.policy_path,
        )
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertEqual(report.assessment.evidence_completeness.status, "UNVERIFIED")

    def test_duplicate_metric_requirements_in_policy_file_are_invalid(self) -> None:
        policies = [
            '{"required_benchmarks": ["simply_supported_steel_beam"], ' +
            '"required_metrics": {"simply_supported_steel_beam": ["support_reaction_kn"]}, ' +
            '"required_metrics": {}}',
            '{"required_metrics": {' +
            '"simply_supported_steel_beam": ["support_reaction_kn"], ' +
            '"simply_supported_steel_beam": ["midspan_deflection_mm"]}}',
        ]
        for text in policies:
            with self.subTest(policy=text):
                self.policy_path.write_text(text, encoding="utf-8")
                report = verify_report_file(
                    self.csv,
                    artifacts_dir=self.bundle,
                    metadata_path=self.meta,
                    policy_path=self.policy_path,
                )
                self.assertEqual(report.verdict, VERDICT_FAILED)
                self.assertEqual(
                    report.assessment.evidence_completeness.status, "UNVERIFIED"
                )
                self.assertIn("INVALID_POLICY", {f.code for f in report.failed})

    def test_unknown_metric_policy_requirement_is_unverified(self) -> None:
        policy = self._metrics_only()
        policy["acceptance_criteria"] = copy.deepcopy(self.policy["acceptance_criteria"])
        policy["required_metric_groups"] = {BENCH: list(METRICS)}
        report = self._csv_verify(policy)
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertEqual(report.assessment.evidence_completeness.status, "UNVERIFIED")
        self.assertIn(
            "UNVERIFIED_POLICY_REQUIREMENT",
            report.assessment.evidence_completeness.codes,
        )

    def test_legacy_policy_without_required_metrics_is_unchanged(self) -> None:
        legacy = self._legacy_policy()
        self.assertEqual(parse_evidence_policy(legacy).required_metrics, ())
        for policy in (legacy, dict(legacy, required_metrics={})):
            with self.subTest(policy=policy):
                report = self._csv_verify(policy)
                self._assert_complete(report)
                self.assertFalse(
                    any(
                        f.code in ("POLICY_METRIC_PRESENT", "MISSING_REQUIRED_METRIC")
                        for f in report.passed + report.missing
                    )
                )
                self._assert_complete(self._json_verify(self._json_payload(), policy))

    def test_missing_and_empty_policies_remain_unverified(self) -> None:
        report = self._csv_verify(no_policy=True)
        self.assertEqual(_axes(report), ("PASSED", "PASSED", "UNVERIFIED"))
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertIn(
            "MISSING_AUDITOR_ACCEPTANCE_CRITERIA", {f.code for f in report.missing}
        )
        self.assertEqual(
            report.assessment.evidence_completeness.codes,
            ["NO_REQUIRED_EVIDENCE_POLICY"],
        )
        for policy in ({}, {"required_metrics": {}}, {"name": "empty", "required_metrics": {}}):
            with self.subTest(policy=policy):
                self.assertFalse(
                    has_concrete_requirements(parse_evidence_policy(policy))
                )
                report = self._csv_verify(policy)
                self.assertEqual(
                    report.assessment.evidence_completeness.status, "UNVERIFIED"
                )
                self.assertEqual(
                    report.assessment.evidence_completeness.codes,
                    ["EMPTY_REQUIRED_EVIDENCE_POLICY"],
                )

    def test_cli_returns_incomplete_exit_code_for_missing_metric(self) -> None:
        self._remove_csv_metric("support_reaction_kn")
        before = {p.name: p.read_bytes() for p in self.bundle.iterdir() if p.is_file()}
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli_main([
                "verify", str(self.csv),
                "--metadata", str(self.meta),
                "--artifacts-dir", str(self.bundle),
                "--policy", str(self.policy_path),
                "--format", "json",
            ])
        self.assertEqual(rc, 2, err.getvalue())
        data = json.loads(out.getvalue())
        self.assertEqual(data["verdict"], VERDICT_INCOMPLETE)
        self.assertEqual(
            data["assessment"]["evidence_completeness"]["status"], "INCOMPLETE"
        )
        after = {p.name: p.read_bytes() for p in self.bundle.iterdir() if p.is_file()}
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
