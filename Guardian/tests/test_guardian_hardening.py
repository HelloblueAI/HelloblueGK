"""Regression tests for verification consistency, bounded inputs, and grounded explanations."""

from __future__ import annotations

import copy
from dataclasses import replace
import json
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gk_guardian import mesh_studies
from gk_guardian.explainer import DeterministicOfflineExplainer, explain_verification_report
from gk_guardian.explanation_models import extract_evidence_catalog
from gk_guardian.explanation_recorded import recorded_text_unsafe
from gk_guardian.explanation_safety import WITHHELD, unsafe_text
from gk_guardian.grounding import required_descriptive_coverage, validate_explanation_grounding
from gk_guardian.io_safety import InputSafetyError, parse_finite_float, parse_json
from gk_guardian.numeric_precision import exact_decimal
from gk_guardian.policy import load_evidence_policy, parse_evidence_policy
from gk_guardian.report import render_json_report
from gk_guardian.verifier import verify_report_data, verify_report_file

import test_typed_comparisons_pr5 as typed
import test_vv_traceability_pr4 as vv

FORMATS = ("json", "csv")


class TestSolverResidualLimits(vv.TraceabilityFixture):
    def test_small_residuals_remain_verified(self) -> None:
        for fmt in FORMATS:
            for residual in (0, 1e-12, 1e-6, 1e-4, 0.01):
                with self.subTest(fmt=fmt, residual=residual):
                    self.bench["details"] = {"converged": True, "residual_norm": residual}
                    self.assert_verified(self.verify(fmt, require_solver_convergence=True))

    def test_large_residuals_contradict_convergence(self) -> None:
        cases = [
            {"converged": True, "residual_norm": 1e12},
            {"converged": True, "residual_norm": 1.0},
            {"converged": True, "residual": 2},
            {"converged": True, "final_residual": 1.5},
            {"converged": True, "residuals": [1e-6, 3.0]},
            {"converged": True, "residuals": {"continuity": 1e-6, "velocity": 4.0}},
            {"convergence": {"converged": True, "residual_norm": 1e12}},
            {"solver_status": "converged", "residual_norm": 10},
        ]
        for fmt in FORMATS:
            for case in cases:
                with self.subTest(fmt=fmt, case=case):
                    self.bench["details"] = copy.deepcopy(case)
                    self.assert_blocked(
                        self.verify(fmt, require_solver_convergence=True),
                        "SOLVER_RESIDUAL_EXCEEDED",
                        vv.FAILED,
                    )

    def test_report_level_residual_is_checked(self) -> None:
        self.payload["converged"] = True
        self.payload["residual_norm"] = 100
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_blocked(self.verify(fmt), "SOLVER_RESIDUAL_EXCEEDED", vv.FAILED)

    def test_auditor_residual_limit(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.bench["details"] = {"converged": True, "residual_norm": 1e-5}
                self.assert_verified(self.verify(fmt, max_residual=1e-5))
                self.assert_blocked(
                    self.verify(fmt, max_residual=1e-6), "SOLVER_RESIDUAL_EXCEEDED", vv.FAILED
                )
                # A trusted auditor may allow larger, unnormalized residuals.
                self.bench["details"] = {"converged": True, "residual_norm": 5.0}
                self.assert_verified(self.verify(fmt, max_residual=10.0))
                self.bench["details"] = {"converged": True, "residual_norm": 0}
                self.assert_verified(self.verify(fmt, max_residual=0))

    def test_submitted_limit_cannot_override_auditor(self) -> None:
        self.bench["details"] = {
            "converged": True, "residual_norm": 0.1, "max_residual": 100,
        }
        self.assert_blocked(
            self.verify(max_residual=0.01), "SOLVER_RESIDUAL_EXCEEDED", vv.FAILED
        )
        self.bench["details"] = {"converged": True, "residual_norm": 100, "max_residual": 1000}
        self.assert_blocked(self.verify(), "SOLVER_RESIDUAL_EXCEEDED", vv.FAILED)

    def test_invalid_residuals_and_policy_limits_fail(self) -> None:
        for value in (-1, float("nan"), float("inf"), float("-inf"), True, "small", None):
            with self.subTest(residual=value):
                self.bench["details"] = {"converged": True, "residual_norm": value}
                self.assert_blocked(self.verify(), "INVALID_CONVERGENCE_METADATA", vv.FAILED)
        self.bench["details"] = {"converged": True, "residual_norm": 1e-6}
        for value in (-1, float("nan"), float("inf"), True, "0.1", None, []):
            with self.subTest(policy=value):
                report = self.verify(max_residual=value)
                self.assertEqual(report.verdict, vv.FAILED)
                self.assertIn("INVALID_POLICY", self.codes(report))
        direct = replace(parse_evidence_policy(self.effective_policy({})), max_residual=-1.0)
        report = verify_report_data(self.payload, artifacts_dir=self.artifacts, policy=direct)
        self.assertEqual(report.verdict, vv.FAILED)

    def test_auditor_limit_requires_recorded_residual(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.bench["details"] = {}
                self.assert_blocked(
                    self.verify(fmt, max_residual=1e-4),
                    "MISSING_SOLVER_CONVERGENCE",
                    vv.INCOMPLETE,
                )


class TestUncertaintyConsistency(vv.TraceabilityFixture):
    def setUp(self) -> None:
        super().setUp()
        self.make_physical()

    def check(self, fmt: str = "json") -> Any:
        return self.verify(fmt, require_physical_uncertainty=True)

    def test_consistent_declarations_pass(self) -> None:
        self.bench["details"]["measurement_uncertainty"] = {
            "value": 0.02, "unit": "mm", "confidence_level": 0.95,
            "uncertainty_type": "expanded",
        }
        self.payload["uncertainty"] = 0.02
        self.payload["confidence_level"] = 0.95
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_verified(self.check(fmt))

    def test_conflicting_json_declarations_fail(self) -> None:
        cases = [
            ("report", "uncertainty", 0.03),
            ("report", "measurement_uncertainty", {"deflection_mm": 0.5}),
            ("benchmark", "uncertainty", 0.04),
            ("benchmark", "measurement_uncertainty", {"deflection_mm": 1.0}),
            ("details", "uncertainty", 0.07),
            ("instrument", "uncertainty", 0.08),
        ]
        for level, key, value in cases:
            with self.subTest(level=level, key=key):
                original = copy.deepcopy(self.payload)
                if level == "report":
                    target = self.payload
                elif level == "benchmark":
                    target = self.bench
                elif level == "details":
                    target = self.bench["details"]
                else:
                    target = self.bench["details"].setdefault("instrument", {})
                target[key] = value
                try:
                    self.assert_blocked(
                        self.check(), "CONFLICTING_MEASUREMENT_UNCERTAINTY", vv.FAILED
                    )
                finally:
                    self.payload = original

    def test_conflicting_qualifiers_fail(self) -> None:
        self.bench["details"]["measurement_uncertainty"] = {
            "deflection_mm": {
                "value": 0.02, "unit": "mm", "confidence_level": 0.95,
                "uncertainty_type": "expanded",
            }
        }
        for qualifier, value in (
            ("confidence_level", 0.68),
            ("uncertainty_type", "standard"),
            ("unit", "m"),
        ):
            for fmt in FORMATS:
                with self.subTest(qualifier=qualifier, fmt=fmt):
                    self.payload["uncertainty"] = {"value": 0.02, qualifier: value}
                    report = self.check(fmt)
                    self.assertEqual(report.verdict, vv.FAILED)
                    self.assertIn("CONFLICTING_MEASUREMENT_UNCERTAINTY", self.codes(report))
        self.payload.pop("uncertainty")
        self.payload["uncertainty"] = {"value": 0.02, "confidence_level": 0.95}
        self.payload["confidence_level"] = 0.68
        self.assert_blocked(self.check(), "CONFLICTING_MEASUREMENT_UNCERTAINTY", vv.FAILED)

    def test_conflicting_csv_sidecar_fails(self) -> None:
        self.payload["uncertainty"] = 0.03
        report = self.check("csv")
        self.assert_blocked(report, "CONFLICTING_MEASUREMENT_UNCERTAINTY", vv.FAILED)

    def test_invalid_uncertainty_still_fails(self) -> None:
        self.payload["uncertainty"] = -0.1
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_blocked(self.check(fmt), "INVALID_MEASUREMENT_UNCERTAINTY", vv.FAILED)


class TestUncertaintyCoverage(typed.TypedComparisonFixture):
    def rows(self, second: bool = True) -> list[dict[str, Any]]:
        common = {
            "instrument_id": "INSTR-1",
            "calibration_id": "CAL-1",
            "calibration_date": "2026-12-01",
        }
        first = dict(
            common, metric="stress_mpa", unit="MPa", measured=100, analytical=100,
            tolerance=0.01, uncertainty=1,
        )
        other = dict(
            common, metric="other_stress_mpa", unit="MPa", measured=120, analytical=120,
            tolerance=0.01,
        )
        if second:
            other["uncertainty"] = 1
        return [first, other]

    def run_rows(self, fmt: str, rows: list[dict[str, Any]], **kwargs: Any) -> Any:
        criteria = {
            name: {"expected_unit": "MPa", "max_relative_error": 0.01}
            for name in ("stress_mpa", "other_stress_mpa")
        }
        return self.verify(
            fmt, rows, criteria, physical=True,
            policy_extra={"require_physical_uncertainty": True}, **kwargs,
        )

    def test_complete_per_metric_coverage_passes(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_verified(self.run_rows(fmt, self.rows()))
                self.assert_verified(
                    self.run_rows(fmt, self.rows(), metadata={"measurement_uncertainty": 1})
                )

    def test_scalar_only_uncertainty_covers_all_metrics(self) -> None:
        rows = self.rows(second=False)
        rows[0].pop("uncertainty")
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_verified(
                    self.run_rows(fmt, rows, metadata={"measurement_uncertainty": 1})
                )

    def test_scalar_does_not_hide_missing_per_metric_uncertainty(self) -> None:
        for fmt in FORMATS:
            for scalar in (1, 2):
                with self.subTest(fmt=fmt, scalar=scalar):
                    report = self.run_rows(
                        fmt, self.rows(second=False),
                        metadata={"measurement_uncertainty": scalar},
                    )
                    self.assertNotEqual(report.verdict, typed.VERIFIED)
                    if fmt == "csv" and scalar != 1:
                        self.assertIn("INVALID_METADATA", self.codes(report))
                    else:
                        self.assertIn("MISSING_PHYSICAL_UNCERTAINTY", self.codes(report))
                    report = self.run_rows(
                        fmt, self.rows(second=False),
                        benchmark_metadata={"measurement_uncertainty": scalar},
                    )
                    self.assertNotEqual(report.verdict, typed.VERIFIED)
                    if fmt == "csv" and scalar != 1:
                        # The CSV adapter rejects a conflicting sidecar before verification.
                        self.assertIn("INVALID_METADATA", self.codes(report))
                    else:
                        self.assertIn("MISSING_PHYSICAL_UNCERTAINTY", self.codes(report))

    def test_conflicting_scalar_with_complete_coverage_fails(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.run_rows(
                    fmt, self.rows(), metadata={"measurement_uncertainty": 3}
                )
                self.assert_failed(report)

    def test_invalid_per_metric_uncertainty_fails(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                rows = self.rows()
                rows[1]["uncertainty"] = -1
                self.assert_failed(
                    self.run_rows(fmt, rows, metadata={"measurement_uncertainty": 1})
                )


class TestScaleAwareMeshStudies(vv.TraceabilityFixture):
    def review_codes(self, report: Any) -> set[str]:
        return {finding.code for finding in report.human_review}

    def test_small_scale_divergence_requires_review(self) -> None:
        studies = [
            {"values": [1e-15, 2e-15, 5e-15]},
            {"errors": [1e-15, 2e-15, 4e-15]},
            {"values": [1e-15, 2e-15]},
            {"values": [1e-300, 2e-300, 5e-300]},
            {"values": [-1e-15, -2e-15, -1e-15]},
        ]
        for fmt in FORMATS:
            for study in studies:
                with self.subTest(fmt=fmt, study=study):
                    self.bench["details"] = {"mesh_study": copy.deepcopy(study)}
                    report = self.verify(fmt)
                    self.assertEqual(report.verdict, vv.INCOMPLETE)
                    self.assertIn("MESH_CONVERGENCE_REVIEW_REQUIRED", self.review_codes(report))

    def test_converging_and_noisy_series_pass_at_any_scale(self) -> None:
        for scale in (1e-300, 1e-15, 1e-6, 1.0, 1e6, 1e200):
            studies = [
                {"values": [1.4 * scale, 1.1 * scale, 1.01 * scale, 1.0 * scale]},
                {"errors": [4e-2 * scale, 1e-2 * scale, 2e-3 * scale]},
                {"values": [scale, scale * (1 + 2e-16), scale]},
                {"values": [0.0, 0.0, 0.0]},
            ]
            for study in studies:
                with self.subTest(scale=scale, study=study):
                    findings = mesh_studies.check_mesh_studies({"mesh_study": study})
                    self.assertFalse(
                        [f for f in findings if f.code == "MESH_CONVERGENCE_REVIEW_REQUIRED"],
                        findings,
                    )

    def test_invalid_series_and_explicit_failure(self) -> None:
        self.bench["details"] = {"mesh_study": {"values": [1.0, "bad", 2.0]}}
        report = self.verify()
        self.assertEqual(report.verdict, vv.INCOMPLETE)
        self.assertIn("MESH_CONVERGENCE_REVIEW_REQUIRED", self.review_codes(report))
        self.bench["details"] = {"mesh_study": {"status": "failed", "values": [1e-15, 1e-15]}}
        self.assert_blocked(self.verify(), "MESH_STUDY_FAILED", vv.FAILED)


class TestExactDecimalComparisons(vv.TraceabilityFixture):
    def assert_numerical_failure(self, report: Any, code: str) -> None:
        details = [(f.code, f.message) for f in report.failed + report.missing]
        self.assertEqual(report.verdict, vv.FAILED, details)
        self.assertIn(code, self.codes(report), details)

    def run_raw(
        self, fmt: str, measured: str, reference: str, mode: str = "upper_bound",
        *, submitted: str | None = None,
    ) -> Any:
        payload = copy.deepcopy(self.payload)
        bench = payload["benchmarks"]["beam"]
        policy = self.effective_policy({})
        if mode == "exact":
            criterion = {"expected_unit": "mm", "max_relative_error": 0}
            bench["tolerance"] = {"deflection_mm": 0}
        else:
            criterion = {"comparison_mode": mode, mode: "REF_TOKEN", "expected_unit": "mm"}
            bench.pop("analytical")
            bench.pop("tolerance")
            bench["comparison_modes"] = {"deflection_mm": mode}
            if submitted is not None:
                bench[mode] = {"deflection_mm": "SUBMITTED_TOKEN"}
        bench["measured"] = {"deflection_mm": "MEASURED_TOKEN"}
        if mode == "exact":
            bench["analytical"] = {"deflection_mm": "REF_TOKEN"}
        policy["acceptance_criteria"] = {"beam": {"deflection_mm": criterion}}

        def encode(value: Any) -> str:
            text = json.dumps(value)
            for marker, token in (
                ("MEASURED_TOKEN", measured),
                ("REF_TOKEN", reference),
                ("SUBMITTED_TOKEN", submitted or "0"),
            ):
                text = text.replace(json.dumps(marker), token)
            return text

        policy_path = self.root / "policy.json"
        policy_path.write_text(encode(policy), encoding="utf-8")
        loaded = load_evidence_policy(policy_path)
        if fmt == "json":
            path = self.root / "report.json"
            path.write_text(encode(payload), encoding="utf-8")
            return verify_report_file(path, artifacts_dir=self.artifacts, policy=loaded)

        csv_path = self.artifacts / "results.csv"
        header = "benchmark,metric,unit,measured,analytical,tolerance,claimed_ok,solver,solver_version,evidence_type"
        if mode == "exact":
            row = f"beam,deflection_mm,mm,{measured},{reference},0,true,calculix,2.21,simulated"
        else:
            header += f",comparison_mode,{mode}"
            row = (
                f"beam,deflection_mm,mm,{measured},,,true,calculix,2.21,simulated,"
                f"{mode},{submitted or ''}"
            )
        csv_path.write_text(header + "\n" + row + "\n", encoding="utf-8")
        metadata = {key: value for key, value in payload.items() if key != "benchmarks"}
        entry = self.entry("results.csv", "results_table")
        entry.pop("benchmark")
        metadata["artifacts"].append(entry)
        meta_path = self.root / "metadata.json"
        meta_path.write_text(json.dumps(metadata), encoding="utf-8")
        return verify_report_file(
            csv_path, metadata_path=meta_path, artifacts_dir=self.artifacts, policy=loaded
        )

    def test_equal_and_safe_values_pass(self) -> None:
        cases = [
            ("upper_bound", "9007199254740992", "9007199254740992"),
            ("upper_bound", "1.0", "1.000"),
            ("upper_bound", "0.9999999999999999999", "1"),
            ("lower_bound", "-9007199254740992", "-9007199254740992"),
            ("lower_bound", "1.0000000000000000001", "1"),
            ("exact", "1.0000000000000000001", "1.00000000000000000010"),
            ("exact", "10e-1", "1"),
            ("exact", "-0.0", "0"),
            ("exact", "9007199254740993", "9007199254740993"),
        ]
        for fmt in FORMATS:
            for mode, measured, reference in cases:
                with self.subTest(fmt=fmt, mode=mode, measured=measured, reference=reference):
                    self.assert_verified(self.run_raw(fmt, measured, reference, mode))

    def test_differences_beyond_double_precision_fail(self) -> None:
        cases = [
            ("upper_bound", "9007199254740993", "9007199254740992", "UPPER_BOUND_EXCEEDED"),
            ("upper_bound", "1.0000000000000000001", "1", "UPPER_BOUND_EXCEEDED"),
            ("upper_bound", "1.0000000000000000002", "1.0000000000000000001", "UPPER_BOUND_EXCEEDED"),
            ("lower_bound", "-9007199254740993", "-9007199254740992", "LOWER_BOUND_VIOLATED"),
            ("lower_bound", "0.9999999999999999999", "1", "LOWER_BOUND_VIOLATED"),
            ("exact", "9007199254740993", "9007199254740992", "TOLERANCE_EXCEEDED"),
            ("exact", "1.0000000000000000001", "1", "TOLERANCE_EXCEEDED"),
        ]
        for fmt in FORMATS:
            for mode, measured, reference, code in cases:
                with self.subTest(fmt=fmt, mode=mode, measured=measured, reference=reference):
                    report = self.run_raw(fmt, measured, reference, mode)
                    self.assert_numerical_failure(report, code)
                    messages = " ".join(f.message for f in report.failed if f.code == code)
                    self.assertIn(measured, messages)

    def test_in_memory_integers_preserve_precision(self) -> None:
        self.bench["measured"]["deflection_mm"] = 9007199254740993
        self.bench["analytical"]["deflection_mm"] = 9007199254740992
        self.bench["tolerance"]["deflection_mm"] = 0
        policy = self.effective_policy({})
        policy["acceptance_criteria"]["beam"]["deflection_mm"]["max_relative_error"] = 0
        report = verify_report_data(self.payload, artifacts_dir=self.artifacts, policy=policy)
        self.assert_numerical_failure(report, "TOLERANCE_EXCEEDED")

    def test_submitted_bound_cannot_weaken_exact_auditor_bound(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.run_raw(
                    fmt, "1", "1", "upper_bound", submitted="1.0000000000000000001"
                )
                self.assert_numerical_failure(report, "CONTRADICTORY_COMPARISON_CRITERION")

    def test_extreme_numeric_tokens_are_rejected_cleanly(self) -> None:
        tokens = [
            "1." + "1" * 300,
            "1" * 2000 + ".0",
            "1e999999999999999999",
            "1e-999999999999999999",
            "1e400",
            "1e-400",
        ]
        for token in tokens:
            with self.subTest(token=token[:30]):
                with self.assertRaises(InputSafetyError):
                    parse_json('{"value": ' + token + "}")
                with self.assertRaises(InputSafetyError):
                    parse_finite_float(token)
                report = self.run_raw("json", token, "1")
                self.assertEqual(report.verdict, vv.FAILED)
                report = self.run_raw("csv", token, "1")
                self.assertEqual(report.verdict, vv.FAILED)
                report = self.run_raw("json", "1", token)
                self.assertEqual(report.verdict, vv.FAILED)

    def test_decimal_conversion_rejects_invalid_values(self) -> None:
        for value in (True, None, [], "NaN", "Infinity", float("nan"), float("inf"), ""):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    exact_decimal(value)
        parsed = parse_json("[1.0000000000000000001]")[0]
        self.assertEqual(copy.deepcopy(parsed).decimal_value, exact_decimal(parsed))


class TestBoundedMeshTraversal(vv.TraceabilityFixture):
    def test_normal_paths_are_preserved(self) -> None:
        findings = mesh_studies.check_mesh_studies({
            "benchmarks": {"beam": {"mesh_converged": True}},
        })
        self.assertEqual([f.subject for f in findings], ["benchmarks.beam"])

    def test_long_parent_key_does_not_amplify_output(self) -> None:
        children = [{"mesh_converged": True} for _ in range(3000)]
        self.payload["K" * 20000] = children
        start = time.perf_counter()
        report = self.verify()
        elapsed = time.perf_counter() - start
        rendered = render_json_report(report)
        self.assertLess(len(rendered), 100_000)
        self.assertLess(elapsed, 5.0)
        mesh = [f for f in report.passed if f.code == "MESH_CONVERGENCE_RECORDED"]
        self.assertLessEqual(len(mesh), mesh_studies.MAX_MESH_SUCCESS_FINDINGS + 1)
        self.assertTrue(all(len(f.subject) <= 300 for f in mesh))

    def test_csv_sidecar_many_mesh_failures_are_bounded(self) -> None:
        self.bench["details"] = {
            "mesh_studies": [
                {"status": "failed " + str(i) + " " + "x" * 40}
                for i in range(1000)
            ]
        }
        report = self.verify("csv")
        self.assert_blocked(report, "MESH_STUDY_FAILED", vv.FAILED)
        self.assertLess(len(render_json_report(report)), 100_000)

        findings = mesh_studies.check_mesh_studies({
            "K" * 20000: [{"mesh_converged": False} for _ in range(1000)]
        })
        self.assertLessEqual(len(findings), mesh_studies.MAX_MESH_FINDINGS + 1)
        self.assertIn("MESH_STUDY_FAILED", {f.code for f in findings})
        self.assertIn("MESH_TRAVERSAL_LIMIT_EXCEEDED", {f.code for f in findings})
        self.assertTrue(all(len(f.subject) <= 300 for f in findings))

    def test_traversal_limit_fails_closed(self) -> None:
        original = mesh_studies.MAX_MESH_TRAVERSAL_NODES
        mesh_studies.MAX_MESH_TRAVERSAL_NODES = 20
        try:
            self.payload["extra"] = [{"index": i} for i in range(30)]
            self.payload["extra"].append({"mesh_converged": False})
            report = self.verify()
            self.assert_blocked(report, "MESH_TRAVERSAL_LIMIT_EXCEEDED", vv.FAILED)
        finally:
            mesh_studies.MAX_MESH_TRAVERSAL_NODES = original

    def test_depth_limit_fails_closed(self) -> None:
        node: dict[str, Any] = {"mesh_converged": False}
        for _ in range(mesh_studies.MAX_MESH_DEPTH + 2):
            node = {"child": node}
        findings = mesh_studies.check_mesh_studies(node)
        self.assertIn("MESH_TRAVERSAL_LIMIT_EXCEEDED", {f.code for f in findings})

    def test_long_failure_messages_are_bounded(self) -> None:
        findings = mesh_studies.check_mesh_studies({
            "mesh_study": ["failed " + "x" * 1000 + str(i) for i in range(100)]
        })
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].code, "MESH_STUDY_FAILED")
        self.assertLess(len(findings[0].message), 3000)

    def test_study_work_limit_fails_closed(self) -> None:
        shared = {"values": [1.0, 1.0, 1.0]}
        payload = {
            f"container_{i}": {"mesh_study": shared}
            for i in range(10)
        }
        original = mesh_studies.MAX_MESH_STUDY_NODES
        mesh_studies.MAX_MESH_STUDY_NODES = 6
        try:
            findings = mesh_studies.check_mesh_studies(payload)
        finally:
            mesh_studies.MAX_MESH_STUDY_NODES = original
        self.assertIn("MESH_TRAVERSAL_LIMIT_EXCEEDED", {f.code for f in findings})

    def test_cycles_terminate(self) -> None:
        payload: dict[str, Any] = {"mesh_converged": True}
        payload["self"] = payload
        findings = mesh_studies.check_mesh_studies(payload)
        self.assertEqual([f.code for f in findings], ["MESH_CONVERGENCE_RECORDED"])


class TestExplanationCoverageAndWording(typed.TypedComparisonFixture):
    def lower_report(self, fmt: str = "json") -> Any:
        return self.verify(
            fmt,
            {"metric": "beam_stress_mpa", "unit": "MPa", "measured": 50,
             "comparison_mode": "lower_bound"},
            {"beam_stress_mpa": {
                "comparison_mode": "lower_bound", "lower_bound": 100, "expected_unit": "MPa",
            }},
            ok=False,
        )

    def test_lower_bound_finding_is_rendered(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.lower_report(fmt)
                self.assertEqual(report.verdict, typed.FAILED)
                result = explain_verification_report(report)
                self.assertEqual(result.status, "GROUNDED", result.violations)
                text = " ".join(claim.text for claim in result.explanation.claims)
                self.assertIn("failed lower_bound check", text)
                self.assertNotIn(WITHHELD, text)

    def test_lower_bound_nouns_are_allowed(self) -> None:
        for text in (
            "The beam is below its lower bound.",
            "LOWER_BOUND_VIOLATED for beam stress.",
            "The lower-bound check for the beam failed.",
            "The lower bounds of the beams were recorded.",
        ):
            with self.subTest(text=text):
                self.assertFalse(unsafe_text(text))
                self.assertFalse(recorded_text_unsafe(text))

    def test_design_directives_remain_blocked(self) -> None:
        for text in (
            "lower the wall thickness",
            "Lower the beam load.",
            "lower_the_wall_thickness",
            "The lower bound failed; lower the wall thickness.",
            "LOWER_BOUND_VIOLATED. Reduce the beam thickness.",
        ):
            with self.subTest(text=text):
                self.assertTrue(unsafe_text(text))
                self.assertTrue(recorded_text_unsafe(text))

    def mesh_report(self) -> Any:
        return self.verify(
            "json",
            {"metric": "stress_mpa", "unit": "MPa", "measured": 100,
             "analytical": 100, "tolerance": 0.05},
            typed.EQUAL,
            benchmark_metadata={"mesh_study": {"values": [1.0, 2.0, 5.0]}},
        )

    def test_mesh_review_is_described_by_default(self) -> None:
        report = self.mesh_report()
        self.assertEqual(report.verdict, typed.INCOMPLETE)
        catalog = extract_evidence_catalog(report)
        refs = {
            a.anchor_id for a in catalog
            if a.kind == "finding" and a.get("code") == "MESH_CONVERGENCE_REVIEW_REQUIRED"
        }
        self.assertTrue(refs)
        required = {item["evidence_ref"] for item in required_descriptive_coverage(catalog)}
        self.assertLessEqual(refs, required)
        result = explain_verification_report(report)
        self.assertEqual(result.status, "GROUNDED", result.violations)

    def test_provider_cannot_omit_mesh_review(self) -> None:
        report = self.mesh_report()
        catalog = extract_evidence_catalog(report)
        refs = {
            a.anchor_id for a in catalog
            if a.kind == "finding" and a.get("code") == "MESH_CONVERGENCE_REVIEW_REQUIRED"
        }
        explanation = DeterministicOfflineExplainer().generate(report, catalog)
        self.assertTrue(validate_explanation_grounding(report, explanation).grounded)
        omitted = replace(
            explanation,
            claims=tuple(c for c in explanation.claims if not refs.intersection(c.evidence_refs)),
        )
        validation = validate_explanation_grounding(report, omitted)
        self.assertFalse(validation.grounded)
        self.assertIn("OMITTED_FINDING", {v.code for v in validation.violations})

        class OmittingProvider:
            name = "local-test-provider"
            is_external = False

            def generate(self, report: Any, evidence_catalog: Any) -> Any:
                return omitted

        result = explain_verification_report(
            report, OmittingProvider(), trusted_local_providers=(OmittingProvider,),
        )
        self.assertNotEqual(result.status, "GROUNDED")
        self.assertEqual(report.verdict, typed.INCOMPLETE)

    def test_other_blocking_review_findings_require_description(self) -> None:
        report = verify_report_data({
            "benchmark": "beam",
            "measured": {"deflection_mm": 1.0},
            "analytical": {"deflection_mm": 1.0},
            "tolerance": {"deflection_mm": 0.01},
            "units": {"deflection_mm": "mm"},
        })
        catalog = extract_evidence_catalog(report)
        refs = {
            a.anchor_id for a in catalog
            if a.kind == "finding" and a.get("code") == "NO_REQUIRED_EVIDENCE_POLICY"
        }
        self.assertTrue(refs)
        required = {item["evidence_ref"] for item in required_descriptive_coverage(catalog)}
        self.assertLessEqual(refs, required)
        explanation = DeterministicOfflineExplainer().generate(report, catalog)
        omitted = replace(
            explanation,
            claims=tuple(c for c in explanation.claims if not refs.intersection(c.evidence_refs)),
        )
        self.assertFalse(validate_explanation_grounding(report, omitted).grounded)

    def test_malformed_explanation_is_rejected(self) -> None:
        report = self.mesh_report()
        validation = validate_explanation_grounding(report, {"claims": "invalid"})
        self.assertFalse(validation.grounded)
