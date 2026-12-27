"""Regression tests for typed engineering comparisons, exact tolerances, and CSV uncertainty."""

from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from typing import Any

from gk_guardian.policy import parse_evidence_policy
from gk_guardian.report import render_json_report, render_markdown_report
from gk_guardian.verifier import verify_report_file

VERIFIED = "VERIFIED_REQUIRES_HUMAN_REVIEW"
FAILED = "FAILED"
INCOMPLETE = "INCOMPLETE_EVIDENCE"
FORMATS = ("json", "csv")
OMIT = object()
EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class TypedComparisonFixture(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()

    def artifact(self, path: Path, role: str) -> dict[str, Any]:
        data = path.read_bytes()
        return {
            "role": role,
            "path": path.name,
            "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    def verify(
        self,
        fmt: str,
        rows: dict[str, Any] | list[dict[str, Any]],
        criteria: dict[str, Any] | None,
        *,
        physical: bool = False,
        metadata: dict[str, Any] | None = None,
        benchmark_metadata: dict[str, Any] | None = None,
        policy_extra: dict[str, Any] | None = None,
        json_edit: Any = None,
        ok: bool = True,
        metric: str = "stress_mpa",
    ) -> Any:
        if isinstance(rows, dict):
            rows = [dict(rows, metric=rows.get("metric", metric))]
        rows = [dict(row) for row in rows]
        evidence = "physical_measurement" if physical else "simulated"
        spec = self.artifacts / "spec.txt"
        spec.write_text("Engineering specification\n", encoding="utf-8")
        payload: dict[str, Any] = {
            "schema_version": "1.0.0",
            "evidence_type": evidence,
            "vv_activity": "physical_validation" if physical else "code_verification",
            "generated_at_utc": "2026-12-26T00:00:00Z",
            "git": {"commit_sha": "a" * 40},
            "environment": {"os": "Linux", "machine": "x86_64", "python_version": "3.12.0"},
            "artifacts": [self.artifact(spec, "input_specification")],
        }
        if not physical:
            payload["environment"]["solver"] = "calculix"
        payload.update(copy.deepcopy(metadata or {}))
        policy: dict[str, Any] = {
            "required_artifact_paths": ["spec.txt"],
            "required_metrics": {"beam": [row.get("metric", metric) for row in rows]},
            "optional_provenance_fields": ["ci.run_url"],
        }
        if physical:
            policy["optional_provenance_fields"].append("environment.solver")
        if criteria is not None:
            policy["acceptance_criteria"] = {"beam": copy.deepcopy(criteria)}
        policy.update(copy.deepcopy(policy_extra or {}))

        csv_path = self.artifacts / "results.csv"
        try:
            if fmt == "csv":
                columns = ["benchmark", "metric", "claimed_ok"]
                if not physical:
                    columns.extend(["solver", "solver_version"])
                for row in rows:
                    for key, value in row.items():
                        if value is not OMIT and key not in columns:
                            columns.append(key)
                stream = io.StringIO(newline="")
                writer = csv.writer(stream, lineterminator="\n")
                writer.writerow(columns)
                for row in rows:
                    values = dict(row, benchmark="beam", metric=row.get("metric", metric))
                    values.setdefault("claimed_ok", ok)
                    if not physical:
                        values.setdefault("solver", "calculix")
                        values.setdefault("solver_version", "2.21")
                    writer.writerow([self.cell(values.get(column, OMIT)) for column in columns])
                csv_path.write_text(stream.getvalue(), encoding="utf-8")
                payload["artifacts"].append(self.artifact(csv_path, "results_table"))
                if benchmark_metadata is not None:
                    payload["benchmark_metadata"] = {"beam": copy.deepcopy(benchmark_metadata)}
                meta_path = self.root / "metadata.json"
                meta_path.write_text(json.dumps(payload), encoding="utf-8")
                return verify_report_file(
                    csv_path, metadata_path=meta_path,
                    artifacts_dir=self.artifacts, policy=policy,
                )

            bench: dict[str, Any] = {"ok": ok}
            if not physical:
                bench.update(solver="calculix", solver_version="2.21")
            field_map = {
                "unit": "units",
                "comparison_mode": "comparison_modes",
                "bound_unit": "bound_units",
            }
            uncertainty: dict[str, Any] = {}
            for row in rows:
                name = row.get("metric", metric)
                for key, value in row.items():
                    if key == "metric" or value is OMIT:
                        continue
                    if key in ("uncertainty", "uncertainty_unit", "uncertainty_type", "confidence_level"):
                        continue
                    if key in ("instrument_id", "sensor_id", "calibration_id", "calibration_date"):
                        bench[key] = value
                        continue
                    target = field_map.get(key, key)
                    bench.setdefault(target, {})[name] = value
                if "uncertainty" in row and row["uncertainty"] is not OMIT:
                    entry: Any = row["uncertainty"]
                    qualifiers = {
                        target: row[source]
                        for source, target in (
                            ("uncertainty_unit", "unit"),
                            ("uncertainty_type", "uncertainty_type"),
                            ("confidence_level", "confidence_level"),
                        )
                        if source in row and row[source] is not OMIT
                    }
                    if qualifiers:
                        entry = {"value": entry, **qualifiers}
                    uncertainty[name] = entry
            if uncertainty:
                bench["uncertainty"] = uncertainty
            if benchmark_metadata is not None:
                bench.update(copy.deepcopy(benchmark_metadata))
            payload["benchmarks"] = {"beam": bench}
            if json_edit is not None:
                json_edit(payload)
            path = self.root / "report.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            return verify_report_file(path, artifacts_dir=self.artifacts, policy=policy)
        finally:
            if csv_path.exists():
                csv_path.unlink()

    @staticmethod
    def cell(value: Any) -> Any:
        if value is OMIT or value is None:
            return ""
        if isinstance(value, bool):
            return "true" if value else "false"
        return value

    def codes(self, report: Any) -> set[str]:
        return {f.code for f in report.failed + report.missing}

    def assert_verified(self, report: Any) -> None:
        details = [(f.code, f.message) for f in report.failed + report.missing]
        self.assertEqual(report.verdict, VERIFIED, details)

    def assert_failed(self, report: Any, code: str | None = None) -> None:
        details = [(f.code, f.message) for f in report.failed + report.missing]
        self.assertEqual(report.verdict, FAILED, details)
        if code is not None:
            self.assertIn(code, self.codes(report), details)

def criterion(mode: str, **values: Any) -> dict[str, Any]:
    return {"comparison_mode": mode, **values}


UPPER = {"stress_mpa": criterion("upper_bound", upper_bound=250, expected_unit="MPa")}
LOWER = {"stress_mpa": criterion("lower_bound", lower_bound=100, expected_unit="MPa")}
MARGIN = {"stress_mpa": criterion(
    "margin_of_safety", allowable=300, safety_factor=1.5,
    min_margin_of_safety=0.0, expected_unit="MPa",
)}
DIRECT = {"l2": criterion("direct_error", max_error=0.01, expected_unit="dimensionless")}
EQUAL = {"stress_mpa": {"max_relative_error": 0.05, "expected_unit": "MPa"}}


class TestTypedComparisons(TypedComparisonFixture):
    def test_default_and_explicit_equality(self) -> None:
        for fmt in FORMATS:
            for mode in (OMIT, "equality"):
                with self.subTest(fmt=fmt, mode=mode):
                    row = dict(unit="MPa", measured=101, analytical=100, tolerance=0.05,
                               comparison_mode=mode)
                    self.assert_verified(self.verify(fmt, row, EQUAL))
                    explicit = {"stress_mpa": dict(EQUAL["stress_mpa"], comparison_mode="equality")}
                    self.assert_verified(self.verify(fmt, row, explicit))
                    row["measured"] = 120
                    self.assert_failed(self.verify(fmt, row, explicit), "TOLERANCE_EXCEEDED")

    def test_upper_and_lower_bounds_are_inclusive(self) -> None:
        cases = (
            (UPPER, 120, True, "UPPER_BOUND_EXCEEDED"),
            (UPPER, 250, True, "UPPER_BOUND_EXCEEDED"),
            (UPPER, 250.000001, False, "UPPER_BOUND_EXCEEDED"),
            (LOWER, 120, True, "LOWER_BOUND_VIOLATED"),
            (LOWER, 100, True, "LOWER_BOUND_VIOLATED"),
            (LOWER, 99.999999, False, "LOWER_BOUND_VIOLATED"),
        )
        for fmt in FORMATS:
            for policy, value, passes, code in cases:
                with self.subTest(fmt=fmt, policy=policy, value=value):
                    mode = policy["stress_mpa"]["comparison_mode"]
                    report = self.verify(
                        fmt, dict(unit="MPa", measured=value, comparison_mode=mode), policy
                    )
                    if passes:
                        self.assert_verified(report)
                        metric = report.benchmarks[0].metrics[0]
                        self.assertEqual(metric.comparison_mode, mode)
                        self.assertIsNone(metric.analytical)
                    else:
                        self.assert_failed(report, code)

    def test_auditor_mode_applies_when_report_omits_mode(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_verified(self.verify(fmt, dict(unit="MPa", measured=120), UPPER))
                self.assert_failed(
                    self.verify(fmt, dict(unit="MPa", measured=400), UPPER),
                    "UPPER_BOUND_EXCEEDED",
                )

    def test_negative_and_zero_bounds(self) -> None:
        policy = {"temperature_c": criterion("upper_bound", upper_bound=0, expected_unit="C")}
        lower = {"temperature_c": criterion("lower_bound", lower_bound=-20, expected_unit="C")}
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                row = dict(metric="temperature_c", unit="C", measured=-10)
                self.assert_verified(self.verify(fmt, row, policy))
                self.assert_verified(self.verify(fmt, row, lower))
                self.assert_failed(
                    self.verify(fmt, dict(row, measured=1), policy), "UPPER_BOUND_EXCEEDED"
                )

    def test_bound_units_must_match(self) -> None:
        for fmt in FORMATS:
            for policy in (UPPER, LOWER, MARGIN):
                with self.subTest(fmt=fmt, policy=policy):
                    self.assert_failed(
                        self.verify(fmt, dict(unit="Pa", measured=120), policy), "UNIT_CONFLICT"
                    )
                    self.assert_failed(
                        self.verify(
                            fmt, dict(unit="MPa", measured=120, bound_unit="kPa"), policy
                        ),
                        "UNIT_CONFLICT",
                    )
                    self.assert_verified(
                        self.verify(fmt, dict(unit="MPa", measured=120, bound_unit="MPa"), policy)
                    )

    def test_margin_of_safety(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.verify(
                    fmt,
                    dict(unit="MPa", measured=100, comparison_mode="margin_of_safety",
                         margin_of_safety=1.0),
                    MARGIN,
                )
                self.assert_verified(report)
                self.assertEqual(
                    report.benchmarks[0].metrics[0].comparison["margin_of_safety"], 1.0
                )
                boundary = self.verify(fmt, dict(unit="MPa", measured=200), MARGIN)
                self.assert_verified(boundary)
                self.assert_failed(
                    self.verify(fmt, dict(unit="MPa", measured=200.01), MARGIN),
                    "MARGIN_OF_SAFETY_INSUFFICIENT",
                )

    def test_margin_default_safety_factor_and_required_minimum(self) -> None:
        policy = {"stress_mpa": criterion(
            "margin_of_safety", allowable=150, min_margin_of_safety=0.5, expected_unit="MPa"
        )}
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_verified(self.verify(fmt, dict(unit="MPa", measured=100), policy))
                self.assert_failed(
                    self.verify(fmt, dict(unit="MPa", measured=110), policy),
                    "MARGIN_OF_SAFETY_INSUFFICIENT",
                )

    def test_margin_rejects_invalid_applied_values(self) -> None:
        for fmt in FORMATS:
            for value in (0, -1, float("nan"), float("inf")):
                with self.subTest(fmt=fmt, value=value):
                    self.assert_failed(
                        self.verify(fmt, dict(unit="MPa", measured=value), MARGIN)
                    )
        for value in (True, "100", None):
            with self.subTest(json_value=value):
                self.assert_failed(self.verify("json", dict(unit="MPa", measured=value), MARGIN))

    def test_margin_rejects_contradictory_reported_margin(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_failed(
                    self.verify(
                        fmt, dict(unit="MPa", measured=100, margin_of_safety=2.0), MARGIN
                    ),
                    "REPORTED_MARGIN_MISMATCH",
                )
                self.assert_failed(
                    self.verify(
                        fmt, dict(unit="MPa", measured=250, margin_of_safety=0.5), MARGIN
                    ),
                    "REPORTED_MARGIN_MISMATCH",
                )

    def test_margin_numerical_overflow_fails_cleanly(self) -> None:
        policy = {"stress_mpa": criterion(
            "margin_of_safety", allowable=1e308, min_margin_of_safety=0, expected_unit="MPa"
        )}
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_failed(
                    self.verify(fmt, dict(unit="MPa", measured=1e-308), policy),
                    "INVALID_MARGIN_OF_SAFETY",
                )

    def test_direct_error_without_reference_pair(self) -> None:
        for fmt in FORMATS:
            for field in ("error", "measured"):
                with self.subTest(fmt=fmt, field=field):
                    row = {"metric": "l2", "unit": "dimensionless",
                           "comparison_mode": "direct_error", field: 0.005}
                    report = self.verify(fmt, row, DIRECT)
                    self.assert_verified(report)
                    metric = report.benchmarks[0].metrics[0]
                    self.assertIsNone(metric.analytical)
                    self.assertEqual(metric.recomputed_relative_error, 0.005)
                    self.assert_verified(self.verify(fmt, dict(row, **{field: 0.01}), DIRECT))
                    self.assert_failed(
                        self.verify(fmt, dict(row, **{field: 0.010001}), DIRECT),
                        "TOLERANCE_EXCEEDED",
                    )

    def test_direct_error_rejects_invalid_values_and_units(self) -> None:
        for fmt in FORMATS:
            for value in (-0.001, float("nan"), float("inf")):
                with self.subTest(fmt=fmt, value=value):
                    self.assert_failed(
                        self.verify(
                            fmt, {"metric": "l2", "unit": "dimensionless", "error": value},
                            DIRECT,
                        )
                    )
            with self.subTest(fmt=fmt, case="unit"):
                self.assert_failed(
                    self.verify(fmt, {"metric": "l2", "unit": "%", "error": 0.001}, DIRECT),
                    "UNIT_CONFLICT",
                )
            with self.subTest(fmt=fmt, case="contradiction"):
                self.assert_failed(
                    self.verify(
                        fmt,
                        {"metric": "l2", "unit": "dimensionless", "error": 0.001,
                         "relative_error": 0.002},
                        DIRECT,
                    ),
                    "REPORTED_ERROR_MISMATCH",
                )
            with self.subTest(fmt=fmt, case="missing"):
                report = self.verify(
                    fmt, {"metric": "l2", "unit": "dimensionless",
                          "comparison_mode": "direct_error"}, DIRECT,
                )
                self.assertNotEqual(report.verdict, VERIFIED)

    def test_exporter_cannot_change_auditor_mode(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_failed(
                    self.verify(
                        fmt,
                        dict(unit="MPa", measured=400, analytical=400, tolerance=0.05,
                             comparison_mode="equality"),
                        UPPER,
                    ),
                    "COMPARISON_MODE_MISMATCH",
                )
                self.assert_failed(
                    self.verify(
                        fmt,
                        dict(unit="MPa", measured=100, analytical=100, tolerance=0.05,
                             comparison_mode="upper_bound"),
                        EQUAL,
                    ),
                    "COMPARISON_MODE_MISMATCH",
                )
                self.assert_failed(
                    self.verify(
                        fmt, dict(unit="MPa", measured=100, comparison_mode="unknown"), UPPER
                    ),
                    "INVALID_COMPARISON_MODE",
                )

    def test_exporter_cannot_weaken_auditor_limits(self) -> None:
        cases = (
            (UPPER, {"upper_bound": 500}),
            (LOWER, {"lower_bound": 10}),
            (MARGIN, {"allowable": 600}),
            (MARGIN, {"safety_factor": 1.0}),
        )
        for fmt in FORMATS:
            for policy, extra in cases:
                with self.subTest(fmt=fmt, extra=extra):
                    self.assert_failed(
                        self.verify(fmt, dict(unit="MPa", measured=120, **extra), policy),
                        "CONTRADICTORY_COMPARISON_CRITERION",
                    )
            with self.subTest(fmt=fmt, mode="direct"):
                self.assert_failed(
                    self.verify(
                        fmt,
                        {"metric": "l2", "unit": "dimensionless", "error": 0.005,
                         "tolerance": 0.5},
                        DIRECT,
                    ),
                    "CONTRADICTORY_TOLERANCE",
                )

    def test_matching_or_stricter_submitted_limits_do_not_replace_auditor(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_verified(
                    self.verify(fmt, dict(unit="MPa", measured=120, upper_bound=250), UPPER)
                )
                report = self.verify(
                    fmt, dict(unit="MPa", measured=120, upper_bound=200), UPPER
                )
                self.assert_verified(report)
                self.assertEqual(report.benchmarks[0].metrics[0].comparison["upper_bound"], 250)

    def test_report_cannot_supply_acceptance_criteria(self) -> None:
        for field, value in (
            ("min_margin_of_safety", -1),
            ("max_error", 1),
            ("acceptance_criteria", {}),
        ):
            with self.subTest(field=field):
                report = self.verify(
                    "json", dict(unit="MPa", measured=100), MARGIN,
                    json_edit=lambda p, f=field, v=value: p["benchmarks"]["beam"].update({f: v}),
                )
                self.assert_failed(report, "UNTRUSTED_ACCEPTANCE_CRITERIA")

    def test_typed_report_without_auditor_criteria_is_not_verified(self) -> None:
        for fmt in FORMATS:
            for mode in ("upper_bound", "lower_bound", "margin_of_safety", "direct_error"):
                with self.subTest(fmt=fmt, mode=mode):
                    unit = "dimensionless" if mode == "direct_error" else "MPa"
                    name = "l2" if mode == "direct_error" else "stress_mpa"
                    report = self.verify(
                        fmt,
                        dict(metric=name, unit=unit, measured=0.001, comparison_mode=mode),
                        None,
                    )
                    self.assertNotEqual(report.verdict, VERIFIED)
                    self.assertIn("MISSING_AUDITOR_ACCEPTANCE_CRITERIA", self.codes(report))

    def test_incompatible_fields_are_rejected(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_failed(
                    self.verify(
                        fmt, dict(unit="MPa", measured=100, analytical=100), UPPER
                    ),
                    "INCOMPATIBLE_COMPARISON_DATA",
                )
                self.assert_failed(
                    self.verify(
                        fmt, dict(unit="MPa", measured=100, lower_bound=0), UPPER
                    ),
                    "INCOMPATIBLE_COMPARISON_DATA",
                )

    def test_malformed_json_comparison_containers(self) -> None:
        for field in ("comparison_modes", "upper_bound", "error", "margin_of_safety"):
            with self.subTest(field=field):
                report = self.verify(
                    "json", dict(unit="MPa", measured=100), UPPER,
                    json_edit=lambda p, f=field: p["benchmarks"]["beam"].update({f: [1, 2]}),
                )
                self.assert_failed(report, "INVALID_COMPARISON_DATA")

    def test_invalid_typed_policies(self) -> None:
        invalid = [
            criterion("unknown", expected_unit="MPa"),
            criterion(None, expected_unit="MPa"),
            criterion(["upper_bound"], expected_unit="MPa"),
            criterion("upper_bound", expected_unit="MPa"),
            criterion("upper_bound", upper_bound=True, expected_unit="MPa"),
            criterion("upper_bound", upper_bound=float("inf"), expected_unit="MPa"),
            criterion("lower_bound", lower_bound="1", expected_unit="MPa"),
            criterion("upper_bound", upper_bound=2, lower_bound=1, expected_unit="MPa"),
            criterion("margin_of_safety", allowable=0, min_margin_of_safety=0, expected_unit="MPa"),
            criterion("margin_of_safety", allowable=-2, min_margin_of_safety=0, expected_unit="MPa"),
            criterion("margin_of_safety", allowable=float("nan"), min_margin_of_safety=0,
                      expected_unit="MPa"),
            criterion("margin_of_safety", allowable=2, safety_factor=0.9,
                      min_margin_of_safety=0, expected_unit="MPa"),
            criterion("margin_of_safety", allowable=2, expected_unit="MPa"),
            criterion("margin_of_safety", allowable=2, min_margin_of_safety=-0.1,
                      expected_unit="MPa"),
            criterion("direct_error", max_error=0.1, expected_unit="MPa"),
            criterion("direct_error", max_error=-0.1, expected_unit="dimensionless"),
            criterion("direct_error", max_error=0.1, max_relative_error=0.2,
                      expected_unit="dimensionless"),
            {"max_relative_error": 0.1, "upper_bound": 2, "expected_unit": "MPa"},
        ]
        for item in invalid:
            with self.subTest(item=item):
                parsed = parse_evidence_policy(
                    {"acceptance_criteria": {"beam": {"response": item}}}
                )
                self.assertTrue(parsed.parse_errors)

    def test_mixed_csv_modes_and_individual_claims(self) -> None:
        rows = [
            dict(metric="stress_mpa", unit="MPa", measured=120, comparison_mode="upper_bound",
                 claimed_ok=True),
            dict(metric="l2", unit="dimensionless", error=0.001, comparison_mode="direct_error",
                 claimed_ok=True),
            dict(metric="deflection_mm", unit="mm", measured=2, analytical=2, tolerance=0,
                 comparison_mode="equality", claimed_ok=True),
        ]
        policy = {
            **UPPER,
            **DIRECT,
            "deflection_mm": {"max_relative_error": 0, "expected_unit": "mm"},
        }
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_verified(self.verify(fmt, rows, policy))
        mixed = copy.deepcopy(rows)
        mixed[1]["error"] = 0.5
        mixed[1]["claimed_ok"] = False
        report = self.verify("csv", mixed, policy)
        self.assert_failed(report, "TOLERANCE_EXCEEDED")
        self.assertNotIn("CONTRADICTORY_OK_TRUE", self.codes(report))

    def test_csv_equality_still_requires_reference_and_tolerance(self) -> None:
        report = self.verify("csv", dict(unit="MPa", measured=100), EQUAL)
        self.assert_failed(report, "INVALID_CSV_HEADER")
        report = self.verify(
            "csv", dict(unit="MPa", measured=100, analytical="", tolerance=0.05), EQUAL
        )
        self.assert_failed(report, "INVALID_CSV_NUMBER")

    def test_csv_duplicate_direct_error_rows_fail(self) -> None:
        row = {"metric": "l2", "unit": "dimensionless", "error": 0.001}
        self.assert_failed(
            self.verify("csv", [row, dict(row)], DIRECT), "DUPLICATE_CSV_METRIC"
        )


class TestExactToleranceAndPrecision(TypedComparisonFixture):
    def test_zero_tolerance_requires_exact_equality(self) -> None:
        policies = (
            {"stress_mpa": {"max_relative_error": 0.0, "expected_unit": "MPa"}},
            {"stress_mpa": {"max_absolute_error": 0.0, "expected_unit": "MPa"}},
            {"stress_mpa": {"max_relative_error": 0, "max_absolute_error": 0,
                            "expected_unit": "MPa"}},
        )
        for fmt in FORMATS:
            for policy in policies:
                with self.subTest(fmt=fmt, policy=policy):
                    row = dict(unit="MPa", measured=100.0, analytical=100.0, tolerance=0.0)
                    report = self.verify(fmt, row, policy)
                    self.assert_verified(report)
                    self.assertEqual(report.benchmarks[0].metrics[0].absolute_error, 0.0)
                    self.assert_failed(
                        self.verify(fmt, dict(row, measured=100.0000000001), policy),
                        "TOLERANCE_EXCEEDED",
                    )

    def test_zero_reference_and_negative_zero(self) -> None:
        policy = {"stress_mpa": {"max_relative_error": 0, "expected_unit": "MPa"}}
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_verified(
                    self.verify(fmt, dict(unit="MPa", measured=-0.0, analytical=0,
                                          tolerance=0, relative_error=0), policy)
                )
                self.assert_failed(
                    self.verify(fmt, dict(unit="MPa", measured=1e-20, analytical=0,
                                          tolerance=0), policy),
                    "TOLERANCE_EXCEEDED",
                )

    def test_exporter_zero_tolerance_is_diagnostic_without_auditor(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                exact = self.verify(
                    fmt, dict(unit="MPa", measured=10, analytical=10, tolerance=0), None
                )
                self.assertEqual(exact.verdict, INCOMPLETE)
                self.assertNotIn("CORRUPTED_TOLERANCE", self.codes(exact))
                self.assertTrue(exact.benchmarks[0].independent_ok)
                different = self.verify(
                    fmt, dict(unit="MPa", measured=10.1, analytical=10, tolerance=0), None
                )
                self.assert_failed(different, "TOLERANCE_EXCEEDED")

    def test_exporter_cannot_relax_auditor_exact_match(self) -> None:
        policy = {"stress_mpa": {"max_relative_error": 0, "expected_unit": "MPa"}}
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_failed(
                    self.verify(
                        fmt, dict(unit="MPa", measured=100, analytical=100, tolerance=0.01),
                        policy,
                    ),
                    "CONTRADICTORY_TOLERANCE",
                )

    def test_negative_tolerances_remain_invalid(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_failed(
                    self.verify(
                        fmt, dict(unit="MPa", measured=100, analytical=100, tolerance=-0.1),
                        EQUAL,
                    ),
                    "CORRUPTED_TOLERANCE",
                )
                self.assert_failed(
                    self.verify(
                        fmt, dict(unit="MPa", measured=100, analytical=100, tolerance=0),
                        {"stress_mpa": {"max_absolute_error": -1, "expected_unit": "MPa"}},
                    ),
                    "INVALID_POLICY",
                )

    def test_zero_direct_error_limit(self) -> None:
        policy = {"l2": criterion("direct_error", max_error=0, expected_unit="dimensionless")}
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                row = {"metric": "l2", "unit": "dimensionless", "error": 0}
                self.assert_verified(self.verify(fmt, row, policy))
                self.assert_failed(
                    self.verify(fmt, dict(row, error=1e-15), policy), "TOLERANCE_EXCEEDED"
                )

    def test_tiny_consistent_reported_errors_pass(self) -> None:
        policy = {"stress_mpa": {"max_relative_error": 1e-8, "expected_unit": "MPa"}}
        measured = 1.0 + 2 ** -40
        error = abs(measured - 1.0)
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_verified(
                    self.verify(
                        fmt,
                        dict(unit="MPa", measured=measured, analytical=1.0, tolerance=1e-8,
                             relative_error=error * (1 + 1e-8), error=error),
                        policy,
                    )
                )

    def test_small_false_reported_errors_fail(self) -> None:
        cases = (
            (1.0000009, 1.0, 0.000001, 0.0),
            (1.0, 1.0, 0.0000001, 0.0000009),
            (0.0, 0.0, 0.005, 0.0000009),
            (1.000000000001, 1.0, 0.005, 0.000000000002),
        )
        for fmt in FORMATS:
            for measured, analytical, tolerance, reported in cases:
                with self.subTest(fmt=fmt, measured=measured, reported=reported):
                    policy = {"stress_mpa": {
                        "max_relative_error": tolerance, "expected_unit": "MPa"
                    }}
                    self.assert_failed(
                        self.verify(
                            fmt,
                            dict(unit="MPa", measured=measured, analytical=analytical,
                                 tolerance=tolerance, relative_error=reported),
                            policy,
                        ),
                        "REPORTED_ERROR_MISMATCH",
                    )

    def test_large_reported_errors_scale_relatively(self) -> None:
        policy = {"stress_mpa": {"max_relative_error": 1000000, "expected_unit": "MPa"}}
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                row = dict(unit="MPa", measured=100000.0, analytical=1.0,
                           tolerance=1000000, relative_error=99999.09)
                self.assert_verified(self.verify(fmt, row, policy))
                self.assert_failed(
                    self.verify(fmt, dict(row, relative_error=99999.2), policy),
                    "REPORTED_ERROR_MISMATCH",
                )

    def test_absolute_reported_error_is_cross_checked(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                row = dict(unit="MPa", measured=101, analytical=100, tolerance=0.05, error=1)
                self.assert_verified(self.verify(fmt, row, EQUAL))
                self.assert_failed(
                    self.verify(fmt, dict(row, error=0.5), EQUAL), "REPORTED_ERROR_MISMATCH"
                )

    def test_reported_error_crossing_threshold_fails(self) -> None:
        policy = {"stress_mpa": {"max_relative_error": 0.25, "expected_unit": "MPa"}}
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_failed(
                    self.verify(
                        fmt,
                        dict(unit="MPa", measured=1.25, analytical=1.0, tolerance=0.25,
                             relative_error=0.2500000001),
                        policy,
                    ),
                    "REPORTED_ERROR_MISMATCH",
                )

    def test_rendering_shows_small_tolerance_failures(self) -> None:
        policy = {"stress_mpa": {"max_relative_error": 0.05, "expected_unit": "MPa"}}
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.verify(
                    fmt,
                    dict(unit="MPa", measured=1.050001, analytical=1.0, tolerance=0.05),
                    policy,
                )
                self.assert_failed(report, "TOLERANCE_EXCEEDED")
                markdown = render_markdown_report(report)
                messages = " ".join(f.message for f in report.failed)
                self.assertIn("5.0001%", messages)
                self.assertIn("5.0001%", markdown)
                self.assertNotIn("5.0000% &gt; 5.0000%", markdown)
                data = json.loads(render_json_report(report))
                self.assertFalse(data["benchmarks"][0]["metrics"][0]["passed"])

    def test_rendering_absolute_and_bound_failures(self) -> None:
        policy = {"stress_mpa": {"max_absolute_error": 1.0, "expected_unit": "MPa"}}
        report = self.verify(
            "json", dict(unit="MPa", measured=2.00000001, analytical=1.0), policy
        )
        self.assert_failed(report, "TOLERANCE_EXCEEDED")
        self.assertIn("1.00000001", render_markdown_report(report))
        bound = self.verify("json", dict(unit="MPa", measured=250.0000001), UPPER)
        self.assert_failed(bound, "UPPER_BOUND_EXCEEDED")
        markdown = render_markdown_report(bound)
        self.assertIn("250.0000001", markdown)
        self.assertIn("Typed Engineering Comparisons", markdown)


PHYSICAL = {
    "instrument_id": "INSTR-1",
    "calibration_id": "CAL-1",
    "calibration_date": "2026-12-01",
}


class TestCsvPhysicalUncertainty(TypedComparisonFixture):
    def physical(self, fmt: str, extra: dict[str, Any] | None = None, **kwargs: Any) -> Any:
        row = dict(unit="MPa", measured=101, analytical=100, tolerance=0.05)
        row.update(extra or {})
        kwargs.setdefault("policy_extra", {"require_physical_uncertainty": True})
        return self.verify(fmt, row, EQUAL, physical=True, **kwargs)

    def test_row_uncertainty_matches_json(self) -> None:
        extra = dict(
            PHYSICAL, uncertainty=0.2, uncertainty_unit="MPa",
            uncertainty_type="expanded", confidence_level=0.95,
        )
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_verified(self.physical(fmt, extra))

    def test_sidecar_uncertainty(self) -> None:
        structured = {
            "value": 0.2, "unit": "MPa",
            "uncertainty_type": "standard", "confidence_level": 0.68,
        }
        self.assert_verified(
            self.physical("csv", metadata={**PHYSICAL, "uncertainty": structured})
        )
        self.assert_verified(
            self.physical(
                "csv",
                benchmark_metadata={**PHYSICAL, "measurement_uncertainty": {"stress_mpa": structured}},
            )
        )
        self.assert_verified(
            self.physical(
                "csv",
                metadata={
                    **PHYSICAL, "uncertainty": 0.2, "uncertainty_unit": "MPa",
                    "uncertainty_type": "absolute", "confidence_level": 0.95,
                },
            )
        )

    def test_row_uncertainty_combines_with_sidecar_calibration(self) -> None:
        self.assert_verified(
            self.physical("csv", dict(uncertainty=0), metadata=PHYSICAL)
        )

    def test_missing_uncertainty_is_incomplete(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.physical(fmt, PHYSICAL)
                self.assertEqual(report.verdict, INCOMPLETE)
                self.assertIn("MISSING_PHYSICAL_UNCERTAINTY", self.codes(report))

    def test_invalid_uncertainty_values_fail(self) -> None:
        for fmt in FORMATS:
            for extra in (
                {"uncertainty": -0.1},
                {"uncertainty": float("nan")},
                {"uncertainty": float("inf")},
                {"uncertainty": 0.1, "uncertainty_unit": "Pa"},
                {"uncertainty": 0.1, "uncertainty_type": "unknown"},
                {"uncertainty": 0.1, "confidence_level": 0},
                {"uncertainty": 0.1, "confidence_level": 95},
            ):
                with self.subTest(fmt=fmt, extra=extra):
                    self.assert_failed(self.physical(fmt, {**PHYSICAL, **extra}))

    def test_orphan_csv_uncertainty_metadata_fails(self) -> None:
        self.assert_failed(
            self.physical("csv", {**PHYSICAL, "uncertainty_unit": "MPa"}),
            "INVALID_CSV_UNCERTAINTY",
        )
        self.assert_failed(
            self.physical("csv", metadata={**PHYSICAL, "confidence_level": 0.95}),
            "INVALID_MEASUREMENT_UNCERTAINTY",
        )

    def test_conflicting_row_and_sidecar_uncertainty_fails(self) -> None:
        self.assert_failed(
            self.physical(
                "csv", dict(uncertainty=0.2),
                metadata={**PHYSICAL, "uncertainty": 0.3},
            ),
            "INVALID_METADATA",
        )
        self.assert_failed(
            self.physical(
                "csv", dict(uncertainty=0.2),
                metadata=PHYSICAL,
                benchmark_metadata={"uncertainty": {"stress_mpa": 0.3}},
            ),
            "INVALID_METADATA",
        )

    def test_each_physical_metric_needs_uncertainty(self) -> None:
        rows = [
            dict(metric="stress_mpa", unit="MPa", measured=100, analytical=100,
                 tolerance=0.05, uncertainty=0.1, uncertainty_unit="MPa"),
            dict(metric="other_mpa", unit="MPa", measured=100, analytical=100,
                 tolerance=0.05),
        ]
        policy = {
            **EQUAL,
            "other_mpa": {"max_relative_error": 0.05, "expected_unit": "MPa"},
        }
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.verify(
                    fmt, rows, policy, physical=True, metadata=PHYSICAL,
                    policy_extra={"require_physical_uncertainty": True},
                )
                self.assertEqual(report.verdict, INCOMPLETE)
                self.assertIn("MISSING_PHYSICAL_UNCERTAINTY", self.codes(report))

    def test_physical_uncertainty_with_bound_comparison(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.verify(
                    fmt,
                    dict(PHYSICAL, unit="MPa", measured=120, uncertainty=1,
                         uncertainty_unit="MPa", uncertainty_type="standard"),
                    UPPER, physical=True,
                    policy_extra={"require_physical_uncertainty": True},
                )
                self.assert_verified(report)


class TestExistingEvidenceCompatibility(unittest.TestCase):
    def test_cantilever_and_steel_beam_demos(self) -> None:
        cantilever = verify_report_file(EXAMPLES / "cantilever_beam_phase5_ci.json")
        self.assertEqual(cantilever.verdict, INCOMPLETE)
        self.assertTrue(cantilever.benchmarks[0].independent_ok)
        demo = EXAMPLES / "external_steel_beam"
        steel = verify_report_file(
            demo / "steel_beam_results.csv",
            metadata_path=demo / "steel_beam_metadata.json",
            artifacts_dir=demo,
            policy_path=demo / "steel_beam_policy.json",
        )
        self.assertEqual(steel.verdict, VERIFIED)
        for metric in steel.to_dict()["benchmarks"][0]["metrics"]:
            self.assertNotIn("comparison_mode", metric)

    def test_legacy_json_direct_error_with_default_and_explicit_policy(self) -> None:
        from gk_guardian.adapters import normalize_input
        from gk_guardian.checks import verify_benchmark

        payload = {
            "benchmark": "flow",
            "ok": True,
            "measured": {"velocity_profile_l2_error": 0.001},
            "relative_error": {"velocity_profile_l2": 0.001},
            "tolerance": {"velocity_profile_l2": 0.01},
            "units": {"velocity_profile_l2": "dimensionless"},
        }
        for limits in (
            {"max_relative_error": 0.01},
            {"comparison_mode": "direct_error", "max_error": 0.01},
        ):
            with self.subTest(limits=limits):
                policy = parse_evidence_policy({"acceptance_criteria": {"flow": {
                    "velocity_profile_l2": {**limits, "expected_unit": "dimensionless"}
                }}})
                result, findings = verify_benchmark(
                    normalize_input(payload).benchmarks[0], policy=policy
                )
                self.assertTrue(result.independent_ok, findings)
                self.assertIn("DIRECT_ERROR_METRIC_VERIFIED", {f.code for f in findings})


if __name__ == "__main__":
    unittest.main()
