"""Regression tests for auditor-controlled acceptance criteria and strict units."""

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

from gk_guardian import (
    VERDICT_FAILED,
    VERDICT_INCOMPLETE,
    VERDICT_VERIFIED,
    render_json_report,
    render_markdown_report,
    verify_report_data,
    verify_report_file,
)
from gk_guardian.explainer import explain_verification_report
from gk_guardian.policy import EvidencePolicy, load_evidence_policy, parse_evidence_policy
from gk_guardian.units import canonical_unit, infer_unit_from_key

GUARDIAN = Path(__file__).resolve().parents[1]
DEMO = GUARDIAN / "examples" / "external_steel_beam"
BENCH = "case_a"
OMIT = object()


class AcceptanceTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()

    def payload(
        self,
        metric: str = "response",
        unit: Any = "mm",
        measured: Any = 10.0,
        analytical: Any = 10.0,
        tolerance: Any = 0.05,
        **extra: Any,
    ) -> dict[str, Any]:
        meta = json.loads((DEMO / "steel_beam_metadata.json").read_text(encoding="utf-8"))
        meta.pop("artifacts")
        meta.pop("traceability", None)
        spec = self.artifacts / "spec.txt"
        if not spec.exists():
            spec.write_text("Test specification.\n", encoding="utf-8")
        data = spec.read_bytes()
        meta["artifacts"] = [{
            "benchmark": BENCH,
            "role": "input_specification",
            "path": "spec.txt",
            "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }]
        meta["ci"] = {"run_url": "https://example.com/runs/1"}
        bench: dict[str, Any] = {
            "solver": "generic-solver",
            "solver_version": "1.0",
            "ok": True,
            "evidence_type": "simulated",
            "measured": {metric: measured},
            "analytical": {metric: analytical},
            "relative_error": {},
            "tolerance": {},
            "units": {},
            "details": {},
        }
        if tolerance is not OMIT:
            bench["tolerance"][metric] = tolerance
        if unit is not OMIT:
            bench["units"][metric] = unit
        bench.update(extra)
        return dict(meta, evidence_type="simulated", benchmarks={BENCH: bench})

    def policy(self, metric: str = "response", **criterion: Any) -> dict[str, Any]:
        if not criterion:
            criterion = {"max_relative_error": 0.05, "expected_unit": "mm"}
        return {
            "policy_version": "2.0",
            "required_benchmarks": [BENCH],
            "acceptance_criteria": {BENCH: {metric: criterion}},
        }

    def legacy_policy(self) -> dict[str, Any]:
        return {"required_benchmarks": [BENCH]}

    def verify(self, payload: dict[str, Any], policy: Any = None):
        return verify_report_data(payload, artifacts_dir=self.artifacts, policy=policy)

    def metric(self, report, index: int = 0):
        return report.benchmarks[0].metrics[index]

    def codes(self, report) -> set[str]:
        return {f.code for f in report.failed + report.missing}

    def assert_verified(self, report) -> None:
        details = [(f.code, f.message) for f in report.failed + report.missing]
        self.assertEqual(report.verdict, VERDICT_VERIFIED, details)
        for bench in report.benchmarks:
            for metric in bench.metrics:
                self.assertTrue(metric.passed, metric)

    def assert_rejected(self, report, code: str | None = None) -> None:
        self.assertNotEqual(report.verdict, VERDICT_VERIFIED)
        if code is not None:
            self.assertIn(code, self.codes(report))
        for bench in report.benchmarks:
            for metric in bench.metrics:
                if not metric.passed:
                    subject = f"{metric.benchmark}.{metric.metric}"
                    self.assertFalse(
                        any(
                            f.subject == subject
                            and f.code in ("METRIC_VERIFIED", "DIRECT_ERROR_METRIC_VERIFIED")
                            for f in report.passed
                        )
                    )

    def assert_invalid_policy(self, report) -> None:
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertIn("INVALID_POLICY", self.codes(report))
        self.assertEqual(report.assessment.evidence_completeness.status, "UNVERIFIED")

    def write_policy(self, text: str | bytes) -> Path:
        path = self.root / "policy.json"
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_bytes(text.encode("utf-8"))
        return path

    def verify_file(self, payload: dict[str, Any], policy_path: Path):
        path = self.root / "report.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return verify_report_file(path, artifacts_dir=self.artifacts, policy_path=policy_path)

    def verify_csv(self, rows: list[dict[str, Any]], policy: Any = None):
        columns = list(dict.fromkeys(k for row in rows for k in row))
        stream = io.StringIO()
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        data = stream.getvalue().encode("utf-8")
        path = self.artifacts / "results.csv"
        path.write_bytes(data)
        meta = json.loads((DEMO / "steel_beam_metadata.json").read_text(encoding="utf-8"))
        meta.pop("traceability", None)
        meta["evidence_type"] = "simulated"
        meta["ci"] = {"run_url": "https://example.com/runs/1"}
        meta["artifacts"] = [{
            "benchmark": BENCH,
            "role": "results_table",
            "path": "results.csv",
            "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }]
        meta_path = self.root / "metadata.json"
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
        return verify_report_file(
            path, metadata_path=meta_path, artifacts_dir=self.artifacts, policy=policy
        )

    def csv_row(self, **changes: Any) -> dict[str, Any]:
        row = {
            "benchmark": BENCH,
            "metric": "response",
            "unit": "mm",
            "measured": "10",
            "analytical": "10",
            "tolerance": "0.05",
            "claimed_ok": "true",
            "solver": "generic-solver",
            "solver_version": "1.0",
            "evidence_type": "simulated",
        }
        row.update(changes)
        return row


class TestAuditorTolerances(AcceptanceTestBase):
    def test_pathological_exporter_tolerances_are_rejected(self) -> None:
        cases = [
            (1000.0, 10.0, 100.0),
            (13.0, 10.0, 5.0),
            (0.0, 10.0, 1.0),
            (10.0, 10.0, 1.0),
            (-10.0, 10.0, 2.0),
        ]
        for measured, analytical, tolerance in cases:
            with self.subTest(measured=measured, tolerance=tolerance):
                report = self.verify(
                    self.payload(measured=measured, analytical=analytical, tolerance=tolerance),
                    self.legacy_policy(),
                )
                self.assert_rejected(report, "TOLERANCE_CEILING_EXCEEDED")
                self.assertFalse(self.metric(report).passed)
                csv_report = self.verify_csv(
                    [self.csv_row(
                        measured=str(measured),
                        analytical=str(analytical),
                        tolerance=str(tolerance),
                    )],
                    self.legacy_policy(),
                )
                self.assert_rejected(csv_report, "TOLERANCE_CEILING_EXCEEDED")

    def test_invalid_exporter_tolerances_never_verify(self) -> None:
        for tolerance in (-0.1, 0, float("nan"), float("inf"), True, "0.05", None):
            with self.subTest(tolerance=tolerance):
                for policy in (None, self.legacy_policy(), self.policy()):
                    report = self.verify(self.payload(tolerance=tolerance), policy)
                    self.assert_rejected(report, "CORRUPTED_TOLERANCE")
                    self.assertFalse(self.metric(report).passed)

    def test_auditor_tolerance_overrides_looser_exporter_tolerance(self) -> None:
        policy = self.policy(max_relative_error=0.01, expected_unit="mm")
        outside = self.verify(self.payload(measured=10.3, tolerance=0.05), policy)
        self.assert_rejected(outside, "CONTRADICTORY_TOLERANCE")
        self.assertIn("TOLERANCE_EXCEEDED", self.codes(outside))
        self.assertEqual(self.metric(outside).tolerance, 0.01)
        self.assertFalse(self.metric(outside).passed)

        within = self.verify(self.payload(measured=10.01, tolerance=0.05), policy)
        self.assert_rejected(within, "CONTRADICTORY_TOLERANCE")
        self.assertEqual(self.metric(within).tolerance, 0.01)

    def test_auditor_criteria_are_authoritative(self) -> None:
        policy = self.policy(max_relative_error=0.05, expected_unit="mm")
        for tolerance in (0.05, 0.001, OMIT):
            with self.subTest(tolerance=tolerance):
                report = self.verify(
                    self.payload(measured=10.2, tolerance=tolerance), policy
                )
                self.assert_verified(report)
                metric = self.metric(report)
                self.assertEqual(metric.tolerance, 0.05)
                self.assertEqual(metric.acceptance_source, "auditor")
                self.assertEqual(report.acceptance_criteria_source, "auditor")

    def test_auditor_may_explicitly_allow_tolerance_above_default_ceiling(self) -> None:
        policy = self.policy(max_relative_error=1.5, expected_unit="mm")
        report = self.verify(self.payload(measured=22.0, tolerance=1.5), policy)
        self.assert_verified(report)
        looser = self.verify(self.payload(measured=22.0, tolerance=5.0), policy)
        self.assert_rejected(looser, "CONTRADICTORY_TOLERANCE")

    def test_sign_reversal_requires_covering_absolute_tolerance(self) -> None:
        for measured, analytical in ((-10.0, 10.0), (10.0, -10.0)):
            with self.subTest(measured=measured):
                policy = self.policy(max_relative_error=3.0, expected_unit="mm")
                report = self.verify(
                    self.payload(measured=measured, analytical=analytical, tolerance=0.5),
                    policy,
                )
                self.assert_rejected(report, "SIGN_FLIP")
                self.assertFalse(self.metric(report).passed)

        near = self.payload(measured=-0.001, analytical=0.001, tolerance=0.05)
        covered = self.policy(max_absolute_error=0.002, expected_unit="mm")
        self.assert_verified(self.verify(near, covered))
        uncovered = self.policy(
            max_relative_error=3.0, max_absolute_error=0.001, expected_unit="mm"
        )
        self.assert_rejected(self.verify(near, uncovered), "SIGN_FLIP")
        self.assert_verified(
            self.verify(self.payload(measured=-10.0, analytical=-10.0), self.policy())
        )

    def test_invalid_auditor_criteria_are_invalid_policies(self) -> None:
        invalid: list[Any] = [
            None, {}, [], "criteria",
            {BENCH: {}},
            {BENCH: []},
            {BENCH: {"response": {}}},
            {BENCH: {"response": None}},
            {"": {"response": {"max_relative_error": 0.1, "expected_unit": "mm"}}},
            {BENCH: {"": {"max_relative_error": 0.1, "expected_unit": "mm"}}},
            {BENCH: {"response": {"expected_unit": "mm"}}},
            {BENCH: {"response": {"max_relative_error": 0.1}}},
            {BENCH: {"response": {"max_relative_error": 0.1, "expected_unit": "TBD"}}},
            {BENCH: {"response": {
                "max_relative_error": 0.1, "expected_unit": "mm", "tolerance": 0.2,
            }}},
            {BENCH: {"response": {
                "max_relative_error": 0.1, "expected_unit": "mm", "allow_sign_flip": "no",
            }}},
            {BENCH: {"response": {
                "max_relative_error": 0.1, "expected_unit": "mm", "allow_sign_flip": True,
            }}},
            {BENCH: {"deflection_mm": {"max_relative_error": 0.1, "expected_unit": "m"}}},
        ]
        for field in ("max_relative_error", "max_absolute_error"):
            for value in (-1, 0, float("nan"), float("inf"), float("-inf"), True, "0.1", None, 10**400):
                invalid.append({BENCH: {"response": {field: value, "expected_unit": "mm"}}})
        for criteria in invalid:
            with self.subTest(criteria=repr(criteria)[:120]):
                policy = self.legacy_policy()
                policy["acceptance_criteria"] = criteria
                report = self.verify(self.payload(), policy)
                self.assert_invalid_policy(report)
                self.assertFalse(self.metric(report).passed)

    def test_missing_or_unmatched_criteria_never_verify(self) -> None:
        payload = self.payload()
        bench = payload["benchmarks"][BENCH]
        bench["measured"]["extra"] = 1.0
        bench["analytical"]["extra"] = 1.0
        bench["tolerance"]["extra"] = 0.05
        bench["units"]["extra"] = "mm"
        report = self.verify(payload, self.policy())
        self.assert_rejected(report, "MISSING_AUDITOR_ACCEPTANCE_CRITERIA")
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertEqual(report.assessment.evidence_completeness.status, "INCOMPLETE")
        extra = next(m for m in report.benchmarks[0].metrics if m.metric == "extra")
        self.assertFalse(extra.passed)
        self.assertEqual(extra.acceptance_source, "missing")

        policy = self.policy()
        policy["acceptance_criteria"][BENCH]["absent"] = {
            "max_relative_error": 0.05, "expected_unit": "mm",
        }
        self.assert_rejected(self.verify(self.payload(), policy), "MISSING_ACCEPTANCE_METRIC")

        policy = self.policy()
        policy["required_metrics"] = {BENCH: ["response", "absent"]}
        self.assert_invalid_policy(self.verify(self.payload(), policy))

        other = self.policy()
        other["acceptance_criteria"]["case_b"] = other["acceptance_criteria"].pop(BENCH)
        self.assert_rejected(self.verify(self.payload(), other), "MISSING_ACCEPTANCE_METRIC")

    def test_report_cannot_supply_its_own_auditor_criteria(self) -> None:
        payload = self.payload(measured=100.0)
        payload["benchmarks"][BENCH]["max_absolute_error"] = {"response": 1000}
        self.assert_rejected(
            self.verify(payload, self.policy()), "UNTRUSTED_ACCEPTANCE_CRITERIA"
        )
        payload = self.payload()
        payload["acceptance_criteria"] = self.policy()["acceptance_criteria"]
        report = self.verify(payload, self.legacy_policy())
        self.assert_rejected(report, "UNTRUSTED_ACCEPTANCE_CRITERIA")
        self.assertEqual(report.acceptance_criteria_source, "exporter")

    def test_legacy_mode_is_clearly_labeled(self) -> None:
        for policy in (None, self.legacy_policy()):
            with self.subTest(policy=policy):
                report = self.verify(self.payload(), policy)
                self.assert_rejected(report, "MISSING_AUDITOR_ACCEPTANCE_CRITERIA")
                self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
                self.assertEqual(report.acceptance_criteria_source, "exporter")
                self.assertEqual(self.metric(report).acceptance_source, "missing")
                self.assertFalse(self.metric(report).passed)
                expected = "UNVERIFIED" if policy is None else "INCOMPLETE"
                self.assertEqual(report.assessment.evidence_completeness.status, expected)
                self.assertIn("Exporter-supplied tolerances", render_markdown_report(report))
        report = self.verify(self.payload(), self.policy())
        self.assertIn("Auditor policy acceptance criteria", render_markdown_report(report))

    def test_csv_mixed_claims_use_auditor_criteria(self) -> None:
        rows = [
            self.csv_row(measured="10.001", analytical="10", tolerance="0.05", claimed_ok="true"),
            self.csv_row(metric="other", measured="20", analytical="10",
                         tolerance="0.05", claimed_ok="false"),
        ]
        policy = self.policy(max_absolute_error=0.1, expected_unit="mm")
        policy["acceptance_criteria"][BENCH]["other"] = {
            "max_relative_error": 0.05, "expected_unit": "mm",
        }
        report = self.verify_csv(rows, policy)
        self.assert_rejected(report, "TOLERANCE_EXCEEDED")
        self.assertNotIn("CONTRADICTORY_OK_TRUE", self.codes(report))
        self.assertNotIn("CONTRADICTORY_OK_FALSE", self.codes(report))


class TestPolicyIdentity(AcceptanceTestBase):
    def test_duplicate_keys_at_every_level_are_rejected(self) -> None:
        policies = [
            '{"required_benchmarks":["case_a"],"name":"a","name":"b"}',
            '{"required_benchmarks":["case_a"],"policy_version":"1","policy_version":"2"}',
            ('{"acceptance_criteria":{"case_a":{"response":{"max_relative_error":0.01,'
            '"max_relative_error":0.5,"expected_unit":"mm"}}}}'),
            ('{"acceptance_criteria":{"case_a":{"response":{"max_relative_error":0.01,'
            '"expected_unit":"mm"}},"case_a":{"response":{"max_relative_error":0.02,'
            '"expected_unit":"mm"}}}}'),
            '{"required_benchmarks":["case_a"],"requirements":[{"kind":"x","nested":{"a":1,"a":1}}]}',
            ('{"required_benchmarks":["case_a"],"required_artifact_roles":'
             '[{"role":"results_table","role":"input_specification"}]}'),
        ]
        for text in policies:
            with self.subTest(text=text):
                path = self.write_policy(text)
                report = self.verify_file(self.payload(), path)
                self.assert_invalid_policy(report)
                self.assertEqual(
                    report.policy_sha256, hashlib.sha256(text.encode("utf-8")).hexdigest()
                )

    def test_file_policy_version_and_exact_byte_hash_are_recorded(self) -> None:
        text = json.dumps(self.policy(), indent=2).replace("\n", "\r\n") + "\r\n"
        path = self.write_policy(text)
        report = self.verify_file(self.payload(), path)
        self.assert_verified(report)
        expected = hashlib.sha256(text.encode("utf-8")).hexdigest()
        self.assertEqual(report.policy_version, "2.0")
        self.assertEqual(report.policy_sha256, expected)
        data = json.loads(render_json_report(report))
        self.assertEqual(data["policy_version"], "2.0")
        self.assertEqual(data["policy_sha256"], expected)
        markdown = render_markdown_report(report)
        self.assertIn("**Policy Version:** " + chr(96) + "2.0" + chr(96), markdown)
        self.assertIn(expected, markdown)

        changed = self.write_policy(text + " ")
        self.assertNotEqual(
            self.verify_file(self.payload(), changed).policy_sha256, expected
        )

    def test_in_memory_policy_hash_is_canonical(self) -> None:
        policy = self.policy()
        original = copy.deepcopy(policy)
        canonical = json.dumps(
            policy, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        expected = hashlib.sha256(canonical).hexdigest()
        report = self.verify(self.payload(), policy)
        self.assert_verified(report)
        self.assertEqual(report.policy_sha256, expected)
        reordered = dict(reversed(list(policy.items())))
        self.assertEqual(self.verify(self.payload(), reordered).policy_sha256, expected)
        self.assertEqual(policy, original)

    def test_omitted_and_invalid_policy_versions(self) -> None:
        policy = self.policy()
        del policy["policy_version"]
        report = self.verify(self.payload(), policy)
        self.assert_verified(report)
        self.assertEqual(report.policy_version, "unversioned")
        self.assertIn("unversioned", render_markdown_report(report))

        for value in (None, "", "   ", 1, True, [], {}):
            with self.subTest(value=value):
                policy["policy_version"] = value
                self.assert_invalid_policy(self.verify(self.payload(), policy))

        no_policy = self.verify(self.payload())
        self.assertIsNone(no_policy.policy_version)
        self.assertIsNone(no_policy.policy_sha256)

    def test_policy_identity_survives_rejected_input(self) -> None:
        path = self.write_policy(json.dumps(self.policy()))
        report = verify_report_file(self.root / "absent.json", policy_path=path)
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertEqual(report.policy_version, "2.0")
        self.assertEqual(report.policy_sha256, hashlib.sha256(path.read_bytes()).hexdigest())

        malformed = self.write_policy("{")
        loaded = load_evidence_policy(malformed)
        self.assertTrue(loaded.parse_errors)
        self.assertEqual(loaded.policy_sha256, hashlib.sha256(b"{").hexdigest())

        direct = self.verify(self.payload(), EvidencePolicy(required_benchmarks=(BENCH,)))
        self.assertEqual(direct.policy_version, "unversioned")
        self.assertEqual(len(direct.policy_sha256 or ""), 64)


class TestUnitRegistry(AcceptanceTestBase):
    def test_registered_units_and_explicit_aliases(self) -> None:
        units = (
            "m", "mm", "cm", "km", "um", "µm", "in", "ft",
            "N", "kN", "MN", "mN", "lbf", "kip",
            "Pa", "kPa", "MPa", "GPa", "bar", "psi", "ksi",
            "J", "kJ", "N*m", "N·m", "kN*m", "ft*lbf",
            "kg", "g", "mg", "lbm", "slug", "s", "ms", "us", "min", "h",
            "m/s", "mm/s", "ft/s", "m/s^2", "g0", "K", "R",
            "rad", "deg", "°", "Hz", "kHz", "MHz", "rad/s",
            "W", "kW", "MW", "kg/m^3", "1", "dimensionless", "ratio", "%",
            "strain", "Mach",
        )
        for unit in units:
            with self.subTest(unit=unit):
                self.assertIsNotNone(canonical_unit(unit))
                self.assert_verified(
                    self.verify(
                        self.payload(unit=unit),
                        self.policy(max_relative_error=0.05, expected_unit=unit),
                    )
                )
        for alias in ("N.m", "N·m", "N*m"):
            with self.subTest(alias=alias):
                self.assert_verified(
                    self.verify(
                        self.payload(metric="moment_Nm", unit=alias),
                        self.policy("moment_Nm", max_relative_error=0.05, expected_unit="N*m"),
                    )
                )

    def test_placeholder_and_malformed_units_are_rejected(self) -> None:
        for unit in ("units", "N/A", "TBD", "?", "123", "m m", " mm", "mm\n", 5, True, ["mm"]):
            with self.subTest(unit=unit):
                report = self.verify(self.payload(unit=unit), self.legacy_policy())
                self.assert_rejected(report, "INVALID_UNIT")
                self.assertFalse(self.metric(report).passed)

    def test_si_prefixes_are_case_sensitive(self) -> None:
        cases = [
            ("axial_force_mN", "MN"),
            ("axial_force_MN", "mN"),
            ("axial_force_mn", "MN"),
            ("axial_force_mn", "mN"),
            ("stress_mpa", "mpa"),
            ("deflection_mm", "Mm"),
            ("force_kn", "KN"),
            ("deflection_MM", "mm"),
        ]
        for metric, unit in cases:
            with self.subTest(metric=metric, unit=unit):
                report = self.verify(self.payload(metric=metric, unit=unit))
                self.assert_rejected(report)
                self.assertFalse(self.metric(report).passed)
        self.assertEqual(infer_unit_from_key("axial_force_mN"), "mN")
        self.assertEqual(infer_unit_from_key("axial_force_MN"), "MN")
        for metric, unit in (("axial_force_mN", "mN"), ("axial_force_MN", "MN")):
            with self.subTest(metric=metric, unit=unit):
                self.assert_verified(
                    self.verify(
                        self.payload(metric=metric, unit=unit),
                        self.policy(metric, max_relative_error=0.05, expected_unit=unit),
                    )
                )
        self.assertNotEqual(canonical_unit("mN"), canonical_unit("MN"))

    def test_separate_measured_and_reference_units(self) -> None:
        for field in (
            "analytical_units", "reference_units", "measured_units",
            "analytical_unit", "reference_unit", "measured_unit",
        ):
            with self.subTest(field=field):
                good = self.payload(**{field: {"response": "mm"}})
                self.assert_verified(self.verify(good, self.policy()))
                bad = self.payload(**{field: {"response": "m"}})
                report = self.verify(bad, self.policy())
                self.assert_rejected(report, "UNIT_CONFLICT")
                self.assertFalse(self.metric(report).passed)

        malformed = self.payload(analytical_units="mm")
        self.assert_rejected(self.verify(malformed, self.policy()), "INVALID_UNIT")
        orphan = self.payload(reference_units={"other": "mm"})
        self.assert_rejected(self.verify(orphan, self.policy()), "UNIT_CONFLICT")
        hidden = self.payload(details={"units": {"response": "m"}})
        self.assert_rejected(self.verify(hidden, self.policy()), "UNIT_CONFLICT")

    def test_csv_separate_reference_units(self) -> None:
        self.assert_verified(
            self.verify_csv([self.csv_row(analytical_unit="mm")], self.policy())
        )
        report = self.verify_csv([self.csv_row(analytical_unit="m")], self.policy())
        self.assert_rejected(report, "UNIT_CONFLICT")
        self.assertFalse(self.metric(report).passed)

    def direct_payload(self, units: dict[str, Any], **extra: Any) -> dict[str, Any]:
        payload = self.payload()
        bench = payload["benchmarks"][BENCH]
        bench.update(
            measured={"velocity_profile_l2_error": 0.001},
            analytical={},
            relative_error={"velocity_profile_l2": 0.001},
            tolerance={"velocity_profile_l2": 0.01},
            units=units,
        )
        bench.update(extra)
        return payload

    def test_direct_error_units_must_agree(self) -> None:
        good = self.direct_payload({
            "velocity_profile_l2": "dimensionless",
            "velocity_profile_l2_error": "1",
        })
        policy = self.policy(
            "velocity_profile_l2", max_relative_error=0.01, expected_unit="dimensionless"
        )
        self.assert_verified(self.verify(good, policy))
        self.assert_verified(self.verify(self.direct_payload({}), policy))

        bad_cases = [
            self.direct_payload({
                "velocity_profile_l2": "dimensionless",
                "velocity_profile_l2_error": "mm",
            }),
            self.direct_payload({"velocity_profile_l2_error": "mm"}),
            self.direct_payload({"velocity_profile_l2": "TBD"}),
            self.direct_payload({
                "velocity_profile_l2": "dimensionless",
                "velocity_profile_l2_error": "",
            }),
            self.direct_payload(
                {"velocity_profile_l2": "dimensionless"},
                analytical_units={"velocity_profile_l2": "mm"},
            ),
            self.direct_payload(
                {"velocity_profile_l2": "dimensionless"},
                reference_units={"velocity_profile_l2_error": "%"},
            ),
        ]
        for payload in bad_cases:
            with self.subTest(payload=payload["benchmarks"][BENCH]):
                report = self.verify(payload, policy)
                self.assert_rejected(report)
                self.assertFalse(self.metric(report).passed)

    def test_direct_error_uses_auditor_tolerance(self) -> None:
        payload = self.direct_payload({})
        strict = self.policy(
            "velocity_profile_l2", max_relative_error=0.0005, expected_unit="dimensionless"
        )
        report = self.verify(payload, strict)
        self.assert_rejected(report, "TOLERANCE_EXCEEDED")
        self.assertIn("CONTRADICTORY_TOLERANCE", self.codes(report))

        absolute = self.policy(
            "velocity_profile_l2", max_absolute_error=0.002, expected_unit="dimensionless"
        )
        self.assert_verified(self.verify(payload, absolute))

        payload["benchmarks"][BENCH]["tolerance"]["velocity_profile_l2"] = 5
        self.assert_rejected(self.verify(payload), "TOLERANCE_CEILING_EXCEEDED")

    def test_policy_expected_unit_is_enforced(self) -> None:
        policy = self.policy(
            "max_bending_stress", max_relative_error=0.05, expected_unit="MPa"
        )
        self.assert_verified(
            self.verify(self.payload(metric="max_bending_stress", unit="MPa"), policy)
        )
        for unit in ("mm", "kPa", "mpa"):
            with self.subTest(unit=unit):
                report = self.verify(
                    self.payload(metric="max_bending_stress", unit=unit), policy
                )
                self.assert_rejected(report)
                self.assertFalse(self.metric(report).passed)

    def test_unit_failures_never_show_metric_pass(self) -> None:
        cases = [
            (self.payload(metric="deflection_mm", unit="m"), "UNIT_CONFLICT"),
            (self.payload(unit=OMIT), "MISSING_UNIT"),
            (self.payload(unit=""), "MISSING_UNIT"),
            (self.payload(unit="TBD"), "INVALID_UNIT"),
        ]
        for payload, code in cases:
            with self.subTest(code=code, payload=payload["benchmarks"][BENCH]["units"]):
                report = self.verify(payload, self.legacy_policy())
                self.assert_rejected(report, code)
                self.assertFalse(self.metric(report).passed)
                self.assertNotIn("METRIC_VERIFIED", {f.code for f in report.passed})
                section = render_markdown_report(report).split(
                    "## Independent Metric Verification", 1
                )[1].split("## Provenance Audit", 1)[0]
                rows = [
                    line for line in section.splitlines()
                    if line.startswith("| " + chr(96) + "case_a" + chr(96) + " |")
                    and "**" in line
                ]
                self.assertTrue(rows)
                self.assertTrue(all("**PASS**" not in line for line in rows))


class TestAbsoluteTolerances(AcceptanceTestBase):
    def test_zero_baseline_with_absolute_tolerance(self) -> None:
        policy = self.policy(max_absolute_error=1e-9, expected_unit="mm")
        for measured in (0.0, 1e-12, -1e-12, 1e-9):
            with self.subTest(measured=measured):
                report = self.verify(
                    self.payload(measured=measured, analytical=0.0, tolerance=OMIT),
                    policy,
                )
                self.assert_verified(report)
                self.assertIsNone(self.metric(report).tolerance)
                self.assertIn("Auditor Absolute Tolerances", render_markdown_report(report))

        outside = self.verify(
            self.payload(measured=2e-9, analytical=0.0, tolerance=OMIT), policy
        )
        self.assert_rejected(outside, "TOLERANCE_EXCEEDED")
        self.assertFalse(self.metric(outside).passed)

        legacy = self.verify(self.payload(measured=1e-12, analytical=0.0))
        self.assert_rejected(legacy, "ZERO_ANALYTICAL_BASELINE")

    def test_near_zero_and_combined_tolerances(self) -> None:
        payload = self.payload(measured=1e-12, analytical=2e-12, tolerance=OMIT)
        self.assert_verified(
            self.verify(payload, self.policy(max_absolute_error=1e-12, expected_unit="mm"))
        )
        combined = self.policy(
            max_relative_error=0.05, max_absolute_error=1e-12, expected_unit="mm"
        )
        self.assert_verified(self.verify(payload, combined))
        relative = self.payload(measured=10.4, analytical=10.0, tolerance=OMIT)
        self.assert_verified(self.verify(relative, combined))
        neither = self.payload(measured=11.0, analytical=10.0, tolerance=OMIT)
        self.assert_rejected(self.verify(neither, combined), "TOLERANCE_EXCEEDED")

    def test_offset_temperatures_require_absolute_tolerance(self) -> None:
        for unit in ("C", "°C", "degC", "F", "°F", "degF"):
            with self.subTest(unit=unit):
                payload = self.payload(metric="temperature", unit=unit,
                                       measured=20.5, analytical=20.0)
                self.assert_rejected(
                    self.verify(payload, self.legacy_policy()),
                    "ABSOLUTE_TOLERANCE_REQUIRED",
                )
                relative = self.policy(
                    "temperature", max_relative_error=0.05, expected_unit=unit
                )
                self.assert_invalid_policy(self.verify(payload, relative))
                combined = self.policy(
                    "temperature", max_relative_error=0.05,
                    max_absolute_error=1.0, expected_unit=unit,
                )
                self.assert_invalid_policy(self.verify(payload, combined))

                absolute = self.policy(
                    "temperature", max_absolute_error=1.0, expected_unit=unit
                )
                self.assert_verified(self.verify(payload, absolute))
                outside = self.payload(metric="temperature", unit=unit,
                                       measured=22.0, analytical=20.0)
                self.assert_rejected(self.verify(outside, absolute), "TOLERANCE_EXCEEDED")

    def test_kelvin_supports_relative_and_absolute_tolerances(self) -> None:
        payload = self.payload(metric="temperature_k", unit="K",
                               measured=294.15, analytical=293.15)
        for limits in (
            {"max_relative_error": 0.05},
            {"max_absolute_error": 1.0},
        ):
            with self.subTest(limits=limits):
                policy = self.policy("temperature_k", expected_unit="K", **limits)
                self.assert_verified(self.verify(payload, policy))


class TestExistingDemonstrations(unittest.TestCase):
    def test_cantilever_beam_remains_numerically_consistent(self) -> None:
        report = verify_report_file(GUARDIAN / "examples" / "cantilever_beam_phase5_ci.json")
        self.assertEqual(report.verdict, VERDICT_INCOMPLETE)
        self.assertTrue(report.independent_math_ok)
        metric = report.benchmarks[0].metrics[0]
        self.assertFalse(metric.passed)
        self.assertEqual(metric.acceptance_source, "missing")
        self.assertIn(
            "MISSING_AUDITOR_ACCEPTANCE_CRITERIA", {f.code for f in report.missing}
        )

    def test_steel_beam_and_grounded_explanation(self) -> None:
        report = verify_report_file(
            DEMO / "steel_beam_results.csv",
            metadata_path=DEMO / "steel_beam_metadata.json",
            artifacts_dir=DEMO,
            policy_path=DEMO / "steel_beam_policy.json",
        )
        self.assertEqual(report.verdict, VERDICT_VERIFIED)
        self.assertEqual(report.assessment.evidence_completeness.status, "COMPLETE")
        self.assertEqual(report.acceptance_criteria_source, "auditor")
        self.assertEqual(
            {m.metric: m.unit for m in report.benchmarks[0].metrics},
            {
                "midspan_deflection_mm": "mm",
                "max_bending_stress_mpa": "MPa",
                "support_reaction_kn": "kN",
            },
        )
        explanation = explain_verification_report(report)
        self.assertEqual(explanation.status, "GROUNDED")
        self.assertFalse(explanation.violations)

    def test_policy_with_only_acceptance_criteria_is_concrete(self) -> None:
        parsed = parse_evidence_policy({
            "acceptance_criteria": {
                BENCH: {"response": {"max_relative_error": 0.01, "expected_unit": "mm"}}
            }
        })
        self.assertFalse(parsed.parse_errors)
        self.assertEqual(len(parsed.acceptance_criteria), 1)


if __name__ == "__main__":
    unittest.main()
