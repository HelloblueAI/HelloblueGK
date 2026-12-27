"""Regression tests for V&V activities, evidence consistency, and specification traceability."""

from __future__ import annotations

import copy
import csv
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from typing import Any

from gk_guardian.assessment import has_concrete_requirements
from gk_guardian.csv_adapter import ExternalInputError, parse_csv_report
from gk_guardian.explanation_models import extract_evidence_catalog
from gk_guardian.explanation_templates import render_template_claim
from gk_guardian.policy import parse_evidence_policy
from gk_guardian.report import render_json_report, render_markdown_report
from gk_guardian.verifier import verify_report_data, verify_report_file

VERIFIED = "VERIFIED_REQUIRES_HUMAN_REVIEW"
FAILED = "FAILED"
INCOMPLETE = "INCOMPLETE_EVIDENCE"
SPEC = "case_id: CASE-1\nrevision: 2\nload_case_id: LC-1\nApplied load: 20000 N\n"
FORMATS = ("json", "csv")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TraceabilityFixture(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()
        self.write_spec(SPEC)
        self.payload: dict[str, Any] = {
            "schema_version": "1.0.0",
            "evidence_type": "simulated",
            "vv_activity": "code_verification",
            "generated_at_utc": "2026-12-26T00:00:00Z",
            "git": {"commit_sha": "a" * 40},
            "ci": {"run_url": "https://ci.example/run/1"},
            "environment": {"os": "Linux", "machine": "x86_64", "python_version": "3.12.0"},
            "benchmarks": {"beam": self.simulation()},
            "artifacts": [self.entry()],
            "traceability": {
                "case_id": "CASE-1",
                "revision": "2",
                "load_case_id": "LC-1",
                "spec_artifact": "spec.txt",
                "spec_sha256": digest(SPEC.encode()),
            },
        }
        self.policy: dict[str, Any] = {
            "required_artifact_roles": ["input_specification"],
            "required_artifact_paths": ["spec.txt"],
        }

    def simulation(self) -> dict[str, Any]:
        return {
            "ok": True,
            "solver": "calculix",
            "solver_version": "2.21",
            "measured": {"deflection_mm": 1.6},
            "analytical": {"deflection_mm": 1.6},
            "tolerance": {"deflection_mm": 0.01},
            "units": {"deflection_mm": "mm"},
            "details": {},
        }

    def physical(self) -> dict[str, Any]:
        bench = self.simulation()
        del bench["solver"]
        del bench["solver_version"]
        bench["evidence_type"] = "physical_measurement"
        bench["vv_activity"] = "physical_validation"
        bench["details"] = {
            "instrument_id": "INSTR-1",
            "sensor_id": "SG-1",
            "calibration_id": "CAL-1",
            "calibration_date": "2026-12-01",
            "measurement_uncertainty": 0.02,
        }
        return bench

    def write_spec(self, content: str) -> None:
        (self.artifacts / "spec.txt").write_text(content, encoding="utf-8")

    def entry(self, name: str = "spec.txt", role: str = "input_specification") -> dict[str, Any]:
        data = (self.artifacts / name).read_bytes()
        return {
            "benchmark": "beam",
            "role": role,
            "path": name,
            "size_bytes": len(data),
            "sha256": digest(data),
        }

    def replace_spec(self, content: str, *, update_trace: bool = False) -> None:
        self.write_spec(content)
        self.payload["artifacts"][0] = self.entry()
        if update_trace:
            self.payload["traceability"]["spec_sha256"] = digest(content.encode())

    @property
    def bench(self) -> dict[str, Any]:
        return self.payload["benchmarks"]["beam"]

    def make_physical(self) -> None:
        self.payload["evidence_type"] = "physical_measurement"
        self.payload["vv_activity"] = "physical_validation"
        self.payload["benchmarks"]["beam"] = self.physical()

    def make_hybrid(self) -> None:
        self.payload["evidence_type"] = "hybrid"
        self.payload["benchmarks"]["lab"] = self.physical()
        self.payload["artifacts"][0].pop("benchmark", None)
        self.payload["artifacts"][0]["benchmarks"] = ["beam", "lab"]

    def effective_policy(self, extra: dict[str, Any]) -> dict[str, Any]:
        policy = copy.deepcopy(self.policy)
        policy["acceptance_criteria"] = {
            name: {"deflection_mm": {"expected_unit": "mm", "max_relative_error": 0.01}}
            for name in self.payload["benchmarks"]
        }
        policy.update(extra)
        return policy

    def verify(self, fmt: str = "json", **extra: Any) -> Any:
        policy = self.effective_policy(extra)
        if fmt == "json":
            return verify_report_data(
                copy.deepcopy(self.payload), artifacts_dir=self.artifacts, policy=policy
            )
        return self.verify_csv(policy)

    def verify_csv(self, policy: dict[str, Any]) -> Any:
        stream = io.StringIO()
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow([
            "benchmark", "metric", "unit", "measured", "analytical",
            "tolerance", "claimed_ok", "solver", "solver_version", "evidence_type",
        ])
        metadata = {
            key: copy.deepcopy(value)
            for key, value in self.payload.items()
            if key not in ("benchmarks", "schema_version")
        }
        metadata["schema_version"] = "1.0.0"
        per_benchmark: dict[str, Any] = {}
        for name, bench in self.payload["benchmarks"].items():
            writer.writerow([
                name, "deflection_mm", "mm",
                bench["measured"]["deflection_mm"],
                bench["analytical"]["deflection_mm"],
                bench["tolerance"]["deflection_mm"],
                "true",
                bench.get("solver", ""),
                bench.get("solver_version", ""),
                bench.get("evidence_type", ""),
            ])
            values = dict(bench.get("details", {}))
            for key in ("vv_activity", "traceability", "converged", "solver_status"):
                if key in bench:
                    values[key] = bench[key]
            if values:
                per_benchmark[name] = values
        if per_benchmark:
            metadata["benchmark_metadata"] = per_benchmark
        csv_path = self.artifacts / "results.csv"
        csv_path.write_text(stream.getvalue(), encoding="utf-8")
        csv_entry = self.entry("results.csv", "results_table")
        csv_entry.pop("benchmark")
        metadata["artifacts"].append(csv_entry)
        meta_path = self.root / "metadata.json"
        meta_path.write_text(json.dumps(metadata), encoding="utf-8")
        try:
            return verify_report_file(
                csv_path,
                metadata_path=meta_path,
                artifacts_dir=self.artifacts,
                policy=policy,
            )
        finally:
            csv_path.unlink()

    def codes(self, report: Any) -> set[str]:
        return {f.code for f in report.failed + report.missing}

    def assert_verified(self, report: Any) -> None:
        details = [(f.code, f.message) for f in report.failed + report.missing]
        self.assertEqual(report.verdict, VERIFIED, details)
        self.assertEqual(report.assessment.evidence_completeness.status, "COMPLETE", details)

    def assert_blocked(self, report: Any, code: str, verdict: str | None = None) -> None:
        details = [(f.code, f.message) for f in report.failed + report.missing]
        self.assertIn(code, self.codes(report), details)
        self.assertNotEqual(report.verdict, VERIFIED, details)
        self.assertNotEqual(report.assessment.evidence_completeness.status, "COMPLETE", details)
        if verdict is not None:
            self.assertEqual(report.verdict, verdict, details)


class TestVVActivities(TraceabilityFixture):
    def test_supported_activities_are_reported(self) -> None:
        for fmt in FORMATS:
            for activity in ("code_verification", "solution_verification"):
                with self.subTest(fmt=fmt, activity=activity):
                    self.payload["vv_activity"] = activity
                    report = self.verify(fmt, required_vv_activities=[activity])
                    self.assert_verified(report)
                    data = json.loads(render_json_report(report))
                    self.assertEqual(data["vv_activity"], activity)
                    self.assertEqual(data["benchmarks"][0]["vv_activity"], activity)
                    self.assertIn(activity, render_markdown_report(report))

    def test_benchmark_activity_overrides_report_default(self) -> None:
        self.make_hybrid()
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.verify(
                    fmt, required_vv_activities=["code_verification", "physical_validation"]
                )
                self.assert_verified(report)
                self.assertEqual(
                    [b.vv_activity for b in report.benchmarks],
                    ["code_verification", "physical_validation"],
                )

    def test_invalid_activities_fail(self) -> None:
        for fmt in FORMATS:
            for value in ("validation", "", None, 3, ["code_verification"]):
                with self.subTest(fmt=fmt, value=value):
                    self.payload["vv_activity"] = value
                    self.assert_blocked(self.verify(fmt), "INVALID_VV_ACTIVITY", FAILED)
        self.payload["vv_activity"] = "code_verification"
        self.bench["details"]["vv_activity"] = "unknown"
        self.assert_blocked(self.verify(), "INVALID_VV_ACTIVITY", FAILED)

    def test_activity_must_match_evidence_origin(self) -> None:
        self.payload["vv_activity"] = "physical_validation"
        self.assert_blocked(self.verify(), "CONTRADICTORY_VV_ACTIVITY", FAILED)
        self.make_physical()
        self.bench["vv_activity"] = "solution_verification"
        self.assert_blocked(self.verify(), "CONTRADICTORY_VV_ACTIVITY", FAILED)

    def test_required_activity_policy(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.payload["vv_activity"] = "code_verification"
                self.assert_blocked(
                    self.verify(fmt, required_vv_activities=["solution_verification"]),
                    "VV_ACTIVITY_MISMATCH",
                    FAILED,
                )
                del self.payload["vv_activity"]
                self.assert_verified(self.verify(fmt))
                self.assert_blocked(
                    self.verify(fmt, required_vv_activities=["code_verification"]),
                    "MISSING_VV_ACTIVITY",
                    INCOMPLETE,
                )

    def test_invalid_policy_values(self) -> None:
        invalid = [
            {"required_vv_activities": "code_verification"},
            {"required_vv_activities": ["unknown"]},
            {"required_vv_activities": [["code_verification"]]},
            {"required_vv_activities": ["code_verification", "code_verification"]},
            {"require_solver_convergence": "true"},
            {"require_mesh_metadata": 1},
            {"require_physical_uncertainty": None},
            {"require_spec_traceability": "yes"},
        ]
        for value in invalid:
            with self.subTest(value=value):
                self.assert_blocked(self.verify(**value), "INVALID_POLICY", FAILED)
        policy = parse_evidence_policy(self.effective_policy({}))
        direct = replace(policy, require_mesh_metadata="yes")
        report = verify_report_data(self.payload, artifacts_dir=self.artifacts, policy=direct)
        self.assert_blocked(report, "INVALID_POLICY", FAILED)

    def test_new_policy_flags_are_concrete_requirements(self) -> None:
        for key in (
            "require_solver_convergence",
            "require_mesh_metadata",
            "require_physical_uncertainty",
            "require_spec_traceability",
        ):
            with self.subTest(key=key):
                self.assertTrue(has_concrete_requirements(parse_evidence_policy({key: True})))
        self.assertTrue(
            has_concrete_requirements(
                parse_evidence_policy({"required_vv_activities": ["code_verification"]})
            )
        )

    def test_recorded_nonconvergence_always_fails(self) -> None:
        cases = [
            {"converged": False},
            {"solver_status": "not converged"},
            {"solver_status": "diverged"},
            {"solver_status": "FAILED"},
            {"solver_status": "NOT_CONVERGED"},
            {"convergence": {"converged": False}},
        ]
        for fmt in FORMATS:
            for case in cases:
                for level in ("report", "benchmark"):
                    with self.subTest(fmt=fmt, case=case, level=level):
                        target = self.payload if level == "report" else self.bench["details"]
                        target.update(copy.deepcopy(case))
                        try:
                            report = self.verify(fmt)
                            self.assert_blocked(report, "SOLVER_NONCONVERGENCE", FAILED)
                            self.assertEqual(report.assessment.numerical_consistency.status, "FAILED")
                        finally:
                            for key in case:
                                del target[key]

    def test_invalid_convergence_metadata_fails(self) -> None:
        for case in (
            {"converged": "true"},
            {"residual_norm": -1},
            {"residual_norm": float("nan")},
            {"residual_norm": True},
            {"convergence": "converged"},
            {"solver_status": 4},
        ):
            with self.subTest(case=case):
                self.bench["details"] = case
                self.assert_blocked(self.verify(), "INVALID_CONVERGENCE_METADATA", FAILED)

    def test_required_solver_convergence(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.bench["details"] = {}
                self.assert_verified(self.verify(fmt))
                self.assert_blocked(
                    self.verify(fmt, require_solver_convergence=True),
                    "MISSING_SOLVER_CONVERGENCE",
                    INCOMPLETE,
                )
                self.bench["details"] = {"converged": True}
                self.assert_blocked(
                    self.verify(fmt, require_solver_convergence=True),
                    "MISSING_SOLVER_CONVERGENCE",
                )
                self.bench["details"] = {
                    "convergence": {"converged": True, "residual_norm": 1e-8, "iterations": 12}
                }
                self.assert_verified(self.verify(fmt, require_solver_convergence=True))

    def test_required_mesh_metadata(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.bench["details"] = {}
                self.assert_blocked(
                    self.verify(fmt, require_mesh_metadata=True),
                    "MISSING_MESH_METADATA",
                    INCOMPLETE,
                )
                self.bench["details"] = {"mesh": {"element_count": 8, "element_type": "B31"}}
                self.assert_verified(self.verify(fmt, require_mesh_metadata=True))
                self.bench["details"] = {"discretization": {"time_step": 0.01}}
                self.assert_verified(self.verify(fmt, require_mesh_metadata=True))
                for invalid in (
                    {"mesh": {"element_count": 0}},
                    {"mesh": "unknown"},
                    {"element_count": 8, "element_type": "unknown"},
                    {"time_step": -0.1},
                ):
                    self.bench["details"] = invalid
                    self.assert_blocked(
                        self.verify(fmt, require_mesh_metadata=True),
                        "INVALID_MESH_METADATA",
                        FAILED,
                    )

    def test_simulation_requirements_do_not_apply_to_physical_measurements(self) -> None:
        self.make_physical()
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_verified(
                    self.verify(
                        fmt,
                        require_solver_convergence=True,
                        require_mesh_metadata=True,
                        require_physical_uncertainty=True,
                    )
                )

    def test_invalid_uncertainty_always_fails(self) -> None:
        self.make_physical()
        for key in ("uncertainty", "measurement_uncertainty"):
            for value in (-5, float("nan"), float("inf"), "unknown", None, True, {}, {"a": -1}):
                with self.subTest(key=key, value=value):
                    self.bench["details"][key] = value
                    self.assert_blocked(
                        self.verify(), "INVALID_MEASUREMENT_UNCERTAINTY", FAILED
                    )
                self.bench["details"].pop(key)

    def test_invalid_uncertainty_in_csv_sidecar_fails(self) -> None:
        self.make_physical()
        for value in (-5, float("nan"), float("inf"), "unknown"):
            with self.subTest(value=value):
                self.payload["uncertainty"] = value
                report = self.verify("csv")
                self.assertEqual(report.verdict, FAILED)
                self.assertNotEqual(report.assessment.evidence_completeness.status, "COMPLETE")
                if isinstance(value, str) or value == -5:
                    self.assertIn("INVALID_MEASUREMENT_UNCERTAINTY", self.codes(report))

    def test_required_physical_uncertainty(self) -> None:
        self.make_physical()
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_verified(self.verify(fmt, require_physical_uncertainty=True))
                original = copy.deepcopy(self.bench["details"])
                for key in ("calibration_id", "calibration_date", "measurement_uncertainty"):
                    self.bench["details"] = copy.deepcopy(original)
                    del self.bench["details"][key]
                    self.assert_blocked(
                        self.verify(fmt, require_physical_uncertainty=True),
                        "MISSING_PHYSICAL_UNCERTAINTY",
                        INCOMPLETE,
                    )
                self.bench["details"] = copy.deepcopy(original)
                del self.bench["details"]["instrument_id"]
                del self.bench["details"]["sensor_id"]
                self.assert_blocked(
                    self.verify(fmt, require_physical_uncertainty=True),
                    "MISSING_PHYSICAL_UNCERTAINTY",
                )
                self.bench["details"] = original

    def test_structured_uncertainty_is_supported(self) -> None:
        self.make_physical()
        for value in (0, {"value": 0.1, "unit": "mm"}, {"deflection_mm": 0.1}):
            with self.subTest(value=value):
                self.bench["details"]["measurement_uncertainty"] = value
                self.assert_verified(self.verify(require_physical_uncertainty=True))

    def test_invalid_material_modulus_always_fails(self) -> None:
        cases = [
            {"youngs_modulus": -200},
            {"elastic_modulus": 0},
            {"material": {"young_modulus_gpa": -200}},
            {"material_properties": {"elastic_modulus": {"value": -1, "unit": "GPa"}}},
            {"materials": [{"youngs_modulus": "invalid"}]},
        ]
        for fmt in FORMATS:
            for case in cases:
                with self.subTest(fmt=fmt, case=case):
                    self.bench["details"] = case
                    self.assert_blocked(self.verify(fmt), "INVALID_MATERIAL_PROPERTY", FAILED)
        self.bench["details"] = {"material": {"youngs_modulus": 200e9}}
        self.assert_verified(self.verify())
        self.payload["material"] = {"elastic_modulus": 0}
        self.assert_blocked(self.verify(), "INVALID_MATERIAL_PROPERTY", FAILED)

    def test_csv_benchmark_metadata_rejects_unknown_benchmarks_and_fields(self) -> None:
        text = "benchmark,metric,unit,measured,analytical,tolerance\nbeam,deflection_mm,mm,1,1,0.01\n"
        for metadata in (
            {"benchmark_metadata": []},
            {"benchmark_metadata": {"other": {}}},
            {"benchmark_metadata": {"beam": {"unsupported": 1}}},
        ):
            with self.subTest(metadata=metadata):
                with self.assertRaises(ExternalInputError):
                    parse_csv_report(text, metadata=metadata)

    def test_csv_activity_column(self) -> None:
        text = (
            "benchmark,metric,unit,measured,analytical,tolerance,vv_activity\n"
            "beam,deflection_mm,mm,1,1,0.01,solution_verification\n"
        )
        payload, _ = parse_csv_report(text)
        self.assertEqual(payload["benchmarks"]["beam"]["vv_activity"], "solution_verification")

    def test_explanation_can_cite_declared_activity(self) -> None:
        report = self.verify()
        catalog = extract_evidence_catalog(report)
        claim = render_template_claim("vv_activity_summary", "evidence", ("vv_activity",), catalog)
        self.assertIn("code_verification", claim.text)
        del self.payload["vv_activity"]
        catalog = extract_evidence_catalog(self.verify())
        self.assertNotIn("vv_activity", {anchor.anchor_id for anchor in catalog})


class TestEvidenceConsistency(TraceabilityFixture):
    def test_conflicting_benchmark_declarations_fail(self) -> None:
        self.payload["benchmarks"]["lab"] = self.physical()
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.verify(fmt)
                self.assert_blocked(report, "CONTRADICTORY_EVIDENCE_TYPE", FAILED)
                self.assertTrue(report.evidence_classification.contradiction)
                self.assertNotIn(
                    "EVIDENCE_TYPE_VERIFIED", {f.code for f in report.passed}
                )

    def test_reverse_conflict_fails(self) -> None:
        self.make_physical()
        self.payload["benchmarks"]["sim"] = self.simulation()
        self.payload["benchmarks"]["sim"]["evidence_type"] = "simulated"
        self.payload["benchmarks"]["sim"]["vv_activity"] = "code_verification"
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_blocked(
                    self.verify(fmt), "CONTRADICTORY_EVIDENCE_TYPE", FAILED
                )

    def test_inferred_signals_conflict_with_declarations(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.bench["details"] = {"sensor_id": "SG-1"}
                self.assert_blocked(
                    self.verify(fmt), "CONTRADICTORY_EVIDENCE_TYPE", FAILED
                )
        self.make_physical()
        self.bench["solver"] = "calculix"
        self.assert_blocked(self.verify(), "CONTRADICTORY_EVIDENCE_TYPE", FAILED)

    def test_conflicting_nested_declarations_fail(self) -> None:
        self.bench["evidence_type"] = "simulated"
        self.bench["details"]["evidence_type"] = "physical_measurement"
        self.assert_blocked(self.verify(), "CONTRADICTORY_EVIDENCE_TYPE", FAILED)
        self.bench["details"]["evidence_type"] = "unrecognized"
        self.assert_blocked(self.verify(), "UNKNOWN_EVIDENCE_TYPE", FAILED)

    def test_hybrid_requires_both_origins(self) -> None:
        for origin in ("simulated", "physical"):
            if origin == "physical":
                self.make_physical()
            self.payload["evidence_type"] = "hybrid"
            for fmt in FORMATS:
                with self.subTest(fmt=fmt, origin=origin):
                    self.assert_blocked(
                        self.verify(fmt), "CONTRADICTORY_EVIDENCE_TYPE", FAILED
                    )

    def test_valid_hybrid_displays_each_benchmark_origin(self) -> None:
        self.make_hybrid()
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.verify(fmt)
                self.assert_verified(report)
                data = json.loads(render_json_report(report))
                self.assertEqual(
                    [b["evidence_type"] for b in data["benchmarks"]],
                    ["simulated", "physical_measurement"],
                )
                tick = chr(96)
                expected = (
                    f"| {tick}lab{tick} | {tick}physical_measurement{tick} | "
                    f"{tick}physical_validation{tick} |"
                )
                self.assertIn(expected, render_markdown_report(report))

    def test_physical_measurement_with_analytical_reference(self) -> None:
        self.make_physical()
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.verify(fmt)
                self.assert_verified(report)
                self.assertEqual(report.evidence_classification.classification, "physical_measurement")
                self.assertEqual(report.evidence_classification.inferred_type, "physical_measurement")
                self.assertNotIn("MISSING_SOLVER_VERSION", self.codes(report))
                self.assertNotIn("CONTRADICTORY_EVIDENCE_TYPE", self.codes(report))
                self.assertEqual(
                    report.benchmarks[0].physical_provenance["calibration_id"], "CAL-1"
                )
                fields = {p.field for p in report.provenance}
                self.assertIn("physical.instrument_id", fields)

    def test_physical_measurement_without_optional_instrument_metadata(self) -> None:
        self.make_physical()
        self.bench["details"] = {}
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_verified(self.verify(fmt))

    def test_explicit_policy_still_requires_solver_for_physical_data(self) -> None:
        self.make_physical()
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_blocked(
                    self.verify(fmt, required_provenance_fields=["solver_version"]),
                    "MISSING_REQUIRED_PROVENANCE",
                    INCOMPLETE,
                )

    def test_simulation_still_requires_default_solver_provenance(self) -> None:
        del self.bench["solver"]
        del self.bench["solver_version"]
        self.assert_blocked(self.verify(), "MISSING_SOLVER_VERSION", INCOMPLETE)

    def test_invalid_physical_provenance_fails(self) -> None:
        for key, value in (
            ("instrument_id", ""),
            ("sensor_id", 12),
            ("calibration_id", None),
            ("calibration_date", "not-a-date"),
        ):
            with self.subTest(key=key):
                self.make_physical()
                self.bench["details"][key] = value
                self.assert_blocked(
                    self.verify(), "INVALID_PHYSICAL_PROVENANCE", FAILED
                )


class TestSpecificationTraceability(TraceabilityFixture):
    def test_matching_traceability_verifies(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.verify(fmt, require_spec_traceability=True)
                self.assert_verified(report)
                self.assertIn("SPEC_TRACEABILITY_VERIFIED", {f.code for f in report.passed})
                self.assertEqual(report.traceability["links"][0]["case_id"], "CASE-1")
                self.assertIn("### Specification Traceability", render_markdown_report(report))

    def test_empty_required_specification_with_updated_hash_fails(self) -> None:
        self.replace_spec("", update_trace=True)
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.verify(fmt)
                self.assert_blocked(report, "EMPTY_REQUIRED_ARTIFACT", FAILED)
                self.assertEqual(report.assessment.evidence_integrity.status, "FAILED")
                self.assertEqual(report.artifacts[0].status, "fail")

    def test_empty_required_nonspecification_artifacts_fail(self) -> None:
        (self.artifacts / "output.txt").write_bytes(b"")
        self.payload["artifacts"].append(self.entry("output.txt", "solver_output"))
        self.assert_verified(self.verify())
        self.assert_blocked(
            self.verify(required_artifact_paths=["spec.txt", "output.txt"]),
            "EMPTY_REQUIRED_ARTIFACT",
            FAILED,
        )
        self.assert_blocked(
            self.verify(required_artifact_roles=["input_specification", "solver_output"]),
            "EMPTY_REQUIRED_ARTIFACT",
            FAILED,
        )

    def test_empty_specification_fails_without_artifact_policy(self) -> None:
        self.replace_spec("")
        del self.payload["traceability"]
        self.policy = {}
        self.assert_blocked(self.verify(), "EMPTY_REQUIRED_ARTIFACT", FAILED)

    def test_changed_specification_content_fails_recorded_hash(self) -> None:
        self.replace_spec(SPEC.replace("20000 N", "40000 N"))
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.verify(fmt)
                self.assert_blocked(report, "SPEC_SHA256_MISMATCH", FAILED)
                self.assertEqual(report.assessment.evidence_integrity.status, "FAILED")

    def test_changed_specification_identifiers_fail(self) -> None:
        for old, new in (
            ("case_id: CASE-1", "case_id: CASE-9"),
            ("revision: 2", "revision: 3"),
            ("load_case_id: LC-1", "load_case_id: LC-99"),
        ):
            self.replace_spec(SPEC.replace(old, new), update_trace=True)
            for fmt in FORMATS:
                with self.subTest(field=old, fmt=fmt):
                    self.assert_blocked(
                        self.verify(fmt), "SPEC_TRACEABILITY_MISMATCH", FAILED
                    )

    def test_unrelated_specification_fails_strict_policy(self) -> None:
        self.replace_spec("Unrelated aluminum panel.\n")
        del self.payload["traceability"]["spec_sha256"]
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_blocked(
                    self.verify(fmt, require_spec_traceability=True),
                    "MISSING_SPEC_TRACEABILITY",
                    INCOMPLETE,
                )

    def test_strict_policy_requires_all_identifiers(self) -> None:
        original = copy.deepcopy(self.payload["traceability"])
        for fmt in FORMATS:
            for key in ("case_id", "revision", "load_case_id"):
                with self.subTest(fmt=fmt, key=key):
                    self.payload["traceability"] = copy.deepcopy(original)
                    del self.payload["traceability"][key]
                    self.assert_blocked(
                        self.verify(fmt, require_spec_traceability=True),
                        "MISSING_SPEC_TRACEABILITY",
                    )
            self.payload["traceability"] = copy.deepcopy(original)
        del self.payload["traceability"]
        self.assert_verified(self.verify())
        self.assert_blocked(
            self.verify(require_spec_traceability=True),
            "MISSING_SPEC_TRACEABILITY",
            INCOMPLETE,
        )

    def test_invalid_traceability_structures_fail(self) -> None:
        original = copy.deepcopy(self.payload["traceability"])
        for value in (
            None,
            [],
            "CASE-1",
            dict(original, case_id=""),
            dict(original, revision=True),
            dict(original, unexpected="x"),
            dict(original, spec_artifact="../spec.txt"),
        ):
            with self.subTest(value=value):
                self.payload["traceability"] = value
                self.assert_blocked(self.verify(), "INVALID_SPEC_TRACEABILITY", FAILED)
        self.payload["traceability"] = dict(original, spec_sha256="invalid")
        self.assert_blocked(self.verify(), "SPEC_SHA256_MISMATCH", FAILED)

    def test_duplicate_specification_headers_fail(self) -> None:
        self.replace_spec(SPEC + "load_case_id: LC-1\n", update_trace=True)
        self.assert_blocked(self.verify(), "INVALID_SPEC_TRACEABILITY", FAILED)

    def test_json_specification_is_supported(self) -> None:
        content = json.dumps({"case_id": "CASE-1", "revision": 2, "load_case_id": "LC-1"})
        self.replace_spec(content, update_trace=True)
        self.assert_verified(self.verify(require_spec_traceability=True))
        self.replace_spec('{"case_id": "CASE-1", "case_id": "CASE-2"}', update_trace=True)
        self.assert_blocked(self.verify(), "INVALID_SPEC_TRACEABILITY", FAILED)

    def test_specification_selection(self) -> None:
        del self.payload["traceability"]["spec_artifact"]
        self.assert_verified(self.verify(require_spec_traceability=True))
        (self.artifacts / "other.txt").write_text(SPEC, encoding="utf-8")
        self.payload["artifacts"].append(self.entry("other.txt"))
        self.assert_blocked(self.verify(), "MISSING_SPEC_TRACEABILITY", INCOMPLETE)
        self.payload["traceability"]["spec_artifact"] = "missing.txt"
        self.assert_blocked(self.verify(), "MISSING_SPEC_TRACEABILITY", INCOMPLETE)
        self.payload["artifacts"][1]["role"] = "solver_output"
        self.payload["traceability"]["spec_artifact"] = "other.txt"
        self.assert_blocked(self.verify(), "SPEC_TRACEABILITY_MISMATCH", FAILED)

    def test_unavailable_specification_cannot_verify_traceability(self) -> None:
        report = verify_report_data(
            self.payload, policy=self.effective_policy({"require_spec_traceability": True})
        )
        self.assert_blocked(report, "MISSING_SPEC_TRACEABILITY")

    def test_unrelated_artifact_binding_fails(self) -> None:
        for binding in (
            {"benchmark": "unrelated_benchmark"},
            {"benchmarks": ["unrelated_benchmark"]},
            {"benchmarks": []},
            {"benchmark": None},
            {"benchmark": "beam", "benchmarks": ["unrelated_benchmark"]},
        ):
            for fmt in FORMATS:
                with self.subTest(binding=binding, fmt=fmt):
                    entry = self.entry()
                    del entry["benchmark"]
                    entry.update(binding)
                    self.payload["artifacts"] = [entry]
                    report = self.verify(fmt)
                    self.assert_blocked(report, "ARTIFACT_BENCHMARK_MISMATCH", FAILED)
                    self.assertNotIn(
                        "POLICY_ARTIFACT_ROLE_VERIFIED", {f.code for f in report.passed}
                    )

    def test_plural_binding_satisfies_scoped_roles(self) -> None:
        self.make_hybrid()
        roles = {"beam": ["input_specification"], "lab": ["input_specification"]}
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_verified(
                    self.verify(fmt, required_artifact_roles=roles, require_spec_traceability=True)
                )
        self.payload["artifacts"][0]["benchmarks"] = ["beam"]
        self.assert_blocked(
            self.verify(required_artifact_roles=roles),
            "MISSING_REQUIRED_ARTIFACT_ROLE",
            INCOMPLETE,
        )
        self.assert_blocked(
            self.verify(require_spec_traceability=True),
            "MISSING_SPEC_TRACEABILITY",
            INCOMPLETE,
        )

    def test_unbound_shared_specification_remains_supported(self) -> None:
        del self.payload["artifacts"][0]["benchmark"]
        self.assert_verified(self.verify(require_spec_traceability=True))

    def test_benchmark_specific_traceability(self) -> None:
        self.bench["traceability"] = self.payload.pop("traceability")
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                self.assert_verified(self.verify(fmt, require_spec_traceability=True))
        self.bench["load_case_id"] = "LC-other"
        self.assert_blocked(self.verify(), "SPEC_TRACEABILITY_MISMATCH", FAILED)

    def test_single_benchmark_report_traceability(self) -> None:
        single = copy.deepcopy(self.bench)
        for key, value in self.payload.items():
            if key != "benchmarks":
                single[key] = copy.deepcopy(value)
        single["benchmark"] = "beam"
        policy = self.effective_policy({"require_spec_traceability": True})
        report = verify_report_data(single, artifacts_dir=self.artifacts, policy=policy)
        self.assert_verified(report)
        single["converged"] = False
        report = verify_report_data(single, artifacts_dir=self.artifacts, policy=policy)
        self.assert_blocked(report, "SOLVER_NONCONVERGENCE", FAILED)


if __name__ == "__main__":
    unittest.main()
