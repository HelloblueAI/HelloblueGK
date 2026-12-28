"""Regression tests for source protection, provider authorization, and explanation accuracy."""

from __future__ import annotations

import contextlib
import copy
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gk_guardian import mesh_studies
from gk_guardian.__main__ import main as cli_main
from gk_guardian.explainer import (
    DeterministicOfflineExplainer,
    build_grounded_prompt_bundle,
    explain_verification_report,
    requires_external_ai_authorization,
)
from gk_guardian.explanation_models import extract_evidence_catalog
from gk_guardian.explanation_recorded import (
    RECORDED_WITHHELD,
    recorded_text_unsafe,
    render_identifier,
    safe_anchor_statement,
)
from gk_guardian.explanation_safety import WITHHELD, unsafe_text
from gk_guardian.explanation_templates import TemplateBindingError, render_template_claim
from gk_guardian.grounding import validate_explanation_grounding
from gk_guardian.report import UnsafeOutputPathError, check_output_path_safety
from gk_guardian.verifier import verify_report_data

import test_guardian_hardening as hardening
import test_typed_comparisons_pr5 as typed
import test_vv_traceability_pr4 as vv

FORMATS = ("json", "csv")
OUTPUT_FLAGS = (
    "--json-out", "--md-out", "--explain-json", "--explain-markdown", "--prompt-bundle",
)


def run_cli(args: list[str]) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli_main(args)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 2
    return code, out.getvalue() + err.getvalue()


class TestSpecificationOverwriteProtection(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.spec = self.root / "unmanifested-spec.txt"
        self.spec.write_text("original specification\n", encoding="utf-8")
        self.report = self.root / "report.json"
        self.payload: dict[str, Any] = {
            "schema_version": "1.0.0",
            "benchmarks": {"beam": {
                "measured": {"deflection_mm": 1.0},
                "analytical": {"deflection_mm": 1.0},
                "tolerance": {"deflection_mm": 0.01},
                "units": {"deflection_mm": "mm"},
            }},
            "artifacts": [],
            "traceability": {"spec_artifact": self.spec.name},
        }
        self.save()

    def save(self) -> None:
        self.report.write_text(json.dumps(self.payload), encoding="utf-8")

    def test_all_output_flags_preserve_unmanifested_specification(self) -> None:
        for flag in OUTPUT_FLAGS:
            with self.subTest(flag=flag):
                args = ["verify", str(self.report), flag, str(self.spec)]
                if flag in ("--explain-json", "--explain-markdown"):
                    args.append("--explain")
                code, output = run_cli(args)
                self.assertNotEqual(code, 0, output)
                self.assertIn("Refusing to write", output)
                self.assertEqual(self.spec.read_text(encoding="utf-8"), "original specification\n")

    def test_separate_output_is_written(self) -> None:
        output = self.root / "result.json"
        code, text = run_cli(["verify", str(self.report), "--json-out", str(output)])
        self.assertTrue(output.exists(), text)
        self.assertIn("verdict", json.loads(output.read_text(encoding="utf-8")))
        self.assertEqual(self.spec.read_text(encoding="utf-8"), "original specification\n")

    def test_related_and_nested_specification_keys_are_protected(self) -> None:
        keys = (
            "spec_artifact", "spec_artifacts", "specification_artifact",
            "specification_artifacts", "spec_path", "specification_path",
            "spec_file", "specification_file", "input_specification",
            "traceability_path", "traceability_file", "artifact_path",
        )
        for key in keys:
            for value in (self.spec.name, {"path": self.spec.name}, [self.spec.name]):
                with self.subTest(key=key, value=value):
                    self.payload.pop("traceability", None)
                    self.payload["benchmarks"]["beam"]["details"] = {key: value}
                    self.save()
                    with self.assertRaises(UnsafeOutputPathError):
                        check_output_path_safety(self.spec, input_path=self.report)

    def test_csv_sidecar_and_policy_specifications_are_protected(self) -> None:
        csv_path = self.root / "results.csv"
        csv_path.write_text(
            "benchmark,metric,unit,measured,analytical,tolerance\n"
            "beam,deflection_mm,mm,1,1,0.01\n",
            encoding="utf-8",
        )
        meta = self.root / "metadata.json"
        meta.write_text(json.dumps({
            "schema_version": "1.0.0",
            "benchmark_metadata": {"beam": {"traceability": {"spec_artifact": self.spec.name}}},
        }), encoding="utf-8")
        code, output = run_cli([
            "verify", str(csv_path), "--metadata", str(meta), "--json-out", str(self.spec),
        ])
        self.assertNotEqual(code, 0, output)
        self.assertEqual(self.spec.read_text(encoding="utf-8"), "original specification\n")

        self.payload.pop("traceability")
        self.save()
        policy = self.root / "policy.json"
        policy.write_text(json.dumps({"required_artifact_paths": [self.spec.name]}), encoding="utf-8")
        with self.assertRaises(UnsafeOutputPathError):
            check_output_path_safety(self.spec, input_path=self.report, policy_path=policy)

    def test_duplicate_keys_and_filesystem_aliases_are_protected(self) -> None:
        self.report.write_text(
            '{"traceability":{"spec_artifact":"unmanifested-spec.txt",'
            '"spec_artifact":"other.txt"}}',
            encoding="utf-8",
        )
        hardlink = self.root / "hardlink.txt"
        os.link(self.spec, hardlink)
        symlink = self.root / "symlink.txt"
        symlink.symlink_to(self.spec)
        for target in (self.spec, hardlink, symlink):
            with self.subTest(target=target.name):
                with self.assertRaises(UnsafeOutputPathError):
                    check_output_path_safety(target, input_path=self.report)
        self.assertEqual(self.spec.read_text(encoding="utf-8"), "original specification\n")


class LocalProvider:
    name = "custom-local-provider"
    is_external = False

    def __init__(self, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail

    def generate(self, report: Any, catalog: Any) -> Any:
        self.calls += 1
        if self.fail:
            raise RuntimeError("provider failure")
        return DeterministicOfflineExplainer().generate(report, catalog)


class TestProviderAllowlist(vv.TraceabilityFixture):
    def setUp(self) -> None:
        super().setUp()
        self.report = self.verify()

    def assert_rejected(self, result: Any, code: str) -> None:
        self.assertEqual(result.status, "REJECTED_UNGROUNDED")
        self.assertIsNone(result.explanation)
        self.assertIn(code, [v.code for v in result.violations])

    def test_default_builtin_provider_remains_available(self) -> None:
        for provider in (None, DeterministicOfflineExplainer()):
            result = explain_verification_report(self.report, provider)
            self.assertEqual(result.status, "GROUNDED", result.violations)

    def test_self_declared_local_provider_is_blocked(self) -> None:
        class Subclass(DeterministicOfflineExplainer):
            is_external = False

        provider = LocalProvider()
        self.assertTrue(requires_external_ai_authorization(provider))
        self.assert_rejected(
            explain_verification_report(self.report, provider), "EXTERNAL_AI_NOT_AUTHORIZED"
        )
        self.assertEqual(provider.calls, 0)
        self.assert_rejected(
            explain_verification_report(self.report, Subclass()), "EXTERNAL_AI_NOT_AUTHORIZED"
        )

    def test_operator_allowlist_is_exact_and_limited_to_one_call(self) -> None:
        provider = LocalProvider()
        result = explain_verification_report(
            self.report, provider, trusted_local_providers=(LocalProvider,)
        )
        self.assertEqual(result.status, "GROUNDED", result.violations)
        self.assertEqual(provider.calls, 1)
        self.assert_rejected(
            explain_verification_report(self.report, provider), "EXTERNAL_AI_NOT_AUTHORIZED"
        )

        class Child(LocalProvider):
            pass

        child = Child()
        self.assert_rejected(
            explain_verification_report(
                self.report, child, trusted_local_providers=(LocalProvider,)
            ),
            "EXTERNAL_AI_NOT_AUTHORIZED",
        )
        self.assertEqual(child.calls, 0)

    def test_local_allowlist_does_not_authorize_external_transmission(self) -> None:
        for value in (True, "false", None):
            with self.subTest(value=value):
                provider = LocalProvider()
                provider.is_external = value  # type: ignore[assignment]
                self.assert_rejected(
                    explain_verification_report(
                        self.report, provider, trusted_local_providers=(LocalProvider,)
                    ),
                    "EXTERNAL_AI_NOT_AUTHORIZED",
                )
                self.assertEqual(provider.calls, 0)
        provider = LocalProvider()
        provider.is_external = True
        result = explain_verification_report(self.report, provider, allow_external_ai=True)
        self.assertEqual(result.status, "GROUNDED", result.violations)

    def test_invalid_allowlist_and_report_content_do_not_grant_trust(self) -> None:
        for allowlist in ("LocalProvider", None, [LocalProvider()], {"LocalProvider": LocalProvider}):
            with self.subTest(allowlist=allowlist):
                provider = LocalProvider()
                self.assert_rejected(
                    explain_verification_report(
                        self.report, provider,
                        trusted_local_providers=allowlist,  # type: ignore[arg-type]
                    ),
                    "INVALID_LOCAL_PROVIDER_ALLOWLIST",
                )
                self.assertEqual(provider.calls, 0)
        self.payload["trusted_local_providers"] = ["LocalProvider"]
        report = verify_report_data(self.payload, artifacts_dir=self.artifacts)
        provider = LocalProvider()
        self.assert_rejected(
            explain_verification_report(report, provider), "EXTERNAL_AI_NOT_AUTHORIZED"
        )
        self.assertEqual(provider.calls, 0)

    def test_allowlisted_provider_failure_is_reported(self) -> None:
        provider = LocalProvider(fail=True)
        self.assert_rejected(
            explain_verification_report(
                self.report, provider, trusted_local_providers=(LocalProvider,)
            ),
            "PROVIDER_ERROR",
        )


UNSAFE_IDENTIFIERS = (
    "flight_ready",
    "flight-ready",
    "FlightReady",
    "FAA type certificate granted",
    "approval_status granted for flight",
    "approval_status=granted",
    "certification_status: issued",
    "permission to fly granted",
    "OK to fly",
    "fit for purpose",
    "No human review is needed",
    "The beam passed all tests",
    "mesh convergence is fully proven",
    "%61pproved",
    "%2561pproved",
    "The beam underwent a successful physical trial",
    "validated against real-world measurements",
    "готово к полету",
    "genehmigt für den Flug",
    "production_ready",
    "EASA accepted",
)


class TestApprovalParaphrases(vv.TraceabilityFixture):
    def test_paraphrases_are_withheld_from_recorded_identifiers(self) -> None:
        for text in UNSAFE_IDENTIFIERS:
            with self.subTest(text=text):
                self.assertTrue(recorded_text_unsafe(text))
                self.assertEqual(render_identifier(text), RECORDED_WITHHELD)

                payload = copy.deepcopy(self.payload)
                payload["benchmarks"] = {text: copy.deepcopy(self.bench)}
                payload["traceability"]["load_case_id"] = text
                payload["benchmarks"][text]["details"] = {"mesh_study": {"status": text}}
                report = verify_report_data(payload, artifacts_dir=self.artifacts)
                result = explain_verification_report(report)
                self.assertEqual(result.status, "GROUNDED", result.violations)
                assert result.explanation is not None
                rendered = "\n".join(claim.text for claim in result.explanation.claims)
                self.assertNotIn(text, rendered)
                bundle = build_grounded_prompt_bundle(report)
                prompt = bundle["messages"][1]["content"]
                self.assertNotIn(json.dumps(text, ensure_ascii=False), prompt)

    def test_neutral_identifiers_are_preserved(self) -> None:
        for text in (
            "add_load", "remove_support", "approval_status", "certification_status",
            "approval_pending", "flight_load_case_1", "beam_01",
            "lower_bound", "mesh_refinement_2",
        ):
            with self.subTest(text=text):
                self.assertFalse(recorded_text_unsafe(text))
                self.assertEqual(render_identifier(text), text)

    def test_generated_approval_paraphrases_are_rejected(self) -> None:
        for text in ("flight ready", "FAA type certificate granted", "OK to fly"):
            with self.subTest(text=text):
                self.assertTrue(unsafe_text(text))

    def test_excessively_encoded_identifier_is_withheld(self) -> None:
        text = "%252525252561pproved"
        self.assertTrue(recorded_text_unsafe(text))
        self.assertTrue(recorded_text_unsafe("x" * 70_000))


class TestScopedExplanationWording(typed.TypedComparisonFixture):
    def benchmark_text(self, report: Any) -> str:
        catalog = extract_evidence_catalog(report)
        claim = render_template_claim("benchmark_status", "evidence", ("benchmark:0",), catalog)
        anchor = next(a for a in catalog if a.anchor_id == "benchmark:0")
        self.assertEqual(safe_anchor_statement(anchor, catalog), claim.text)
        self.assertEqual(anchor.statement, claim.text)
        return claim.text

    def equality(self, measured: float = 100, criteria: bool = True, **kwargs: Any) -> Any:
        return self.verify(
            "json",
            {"metric": "stress_mpa", "unit": "MPa", "measured": measured,
             "analytical": 100, "tolerance": 0.05},
            typed.EQUAL if criteria else None,
            **kwargs,
        )

    def test_verified_report_retains_benchmark_pass(self) -> None:
        report = self.equality()
        self.assert_verified(report)
        self.assertEqual(
            self.benchmark_text(report), "Benchmark 'beam' passed independent verification."
        )

    def test_failed_and_incomplete_reports_use_scoped_wording(self) -> None:
        reports = [
            self.equality(measured=200, ok=False),
            self.equality(criteria=False),
            self.equality(benchmark_metadata={"mesh_study": {"values": [1.0, 2.0, 5.0]}}),
        ]
        for report in reports:
            with self.subTest(verdict=report.verdict):
                self.assertIn(report.verdict, (typed.FAILED, typed.INCOMPLETE))
                text = self.benchmark_text(report)
                self.assertNotIn("passed independent verification", text)
                self.assertIn("verification remains unconfirmed", text)
                self.assertIn(report.verdict, text)
                result = explain_verification_report(report)
                self.assertEqual(result.status, "GROUNDED", result.violations)
                assert result.explanation is not None
                self.assertNotIn(WITHHELD, [claim.text for claim in result.explanation.claims])

    def test_missing_auditor_criteria_is_stated(self) -> None:
        text = self.benchmark_text(self.equality(criteria=False))
        self.assertIn("auditor acceptance criteria are unavailable", text)

    def test_provider_cannot_restore_overstated_benchmark_claim(self) -> None:
        report = self.equality(criteria=False)
        catalog = extract_evidence_catalog(report)
        base = DeterministicOfflineExplainer().generate(report, catalog)
        claims = tuple(
            replace(c, text="Benchmark 'beam' passed independent verification.")
            if c.template_id == "benchmark_status" else c
            for c in base.claims
        )
        validation = validate_explanation_grounding(report, replace(base, claims=claims))
        self.assertFalse(validation.grounded)

    def test_passing_typed_metrics_show_acceptance_criteria(self) -> None:
        cases = [
            (dict(unit="MPa", measured=100), typed.UPPER,
             ("comparison=upper_bound", "measured <= auditor upper bound 250")),
            (dict(unit="MPa", measured=150), typed.LOWER,
             ("comparison=lower_bound", "measured >= auditor lower bound 100")),
            (dict(unit="MPa", measured=100), typed.MARGIN,
             ("comparison=margin_of_safety", "auditor allowable=300", "safety_factor=1.5",
              "margin_of_safety=1", "required minimum margin=0")),
            (dict(metric="l2", unit="dimensionless", error=0.005), typed.DIRECT,
             ("comparison=direct_error", "error=0.5000%", "auditor maximum error 1.0000%")),
        ]
        for fmt in FORMATS:
            for row, criteria, expected in cases:
                with self.subTest(fmt=fmt, criteria=criteria):
                    report = self.verify(fmt, row, criteria)
                    self.assert_verified(report)
                    catalog = extract_evidence_catalog(report)
                    anchor = next(a for a in catalog if a.kind == "metric")
                    claim = render_template_claim(
                        "metric_evidence_summary", "evidence", (anchor.anchor_id,), catalog
                    )
                    for text in (claim.text, anchor.statement, safe_anchor_statement(anchor, catalog)):
                        for fragment in expected:
                            self.assertIn(fragment, text)
                        self.assertNotIn("analytical=unavailable", text)
                        self.assertIn("independent check passed", text)
                    result = explain_verification_report(report)
                    self.assertEqual(result.status, "GROUNDED", result.violations)
                    with self.assertRaises(TemplateBindingError):
                        render_template_claim(
                            "metric_agreement", "evidence", (anchor.anchor_id,), catalog
                        )

    def test_failed_and_missing_typed_criteria_are_reported(self) -> None:
        failed = self.verify("json", dict(unit="MPa", measured=300), typed.UPPER, ok=False)
        catalog = extract_evidence_catalog(failed)
        anchor = next(a for a in catalog if a.kind == "metric")
        self.assertIn("auditor upper bound 250", anchor.statement)
        self.assertIn("independent check failed", anchor.statement)

        missing = self.verify(
            "json", dict(unit="MPa", measured=100, comparison_mode="upper_bound"), None
        )
        catalog = extract_evidence_catalog(missing)
        anchor = next(a for a in catalog if a.kind == "metric")
        self.assertIn("upper bound unavailable", anchor.statement)
        self.assertNotIn("independent check passed", anchor.statement)

    def test_equality_metric_wording_is_unchanged(self) -> None:
        report = self.equality()
        catalog = extract_evidence_catalog(report)
        claim = render_template_claim(
            "metric_evidence_summary", "evidence", ("metric:0:0",), catalog
        )
        self.assertIn("analytical=100", claim.text)
        self.assertIn("tolerance=5.0000%", claim.text)


class TestReviewFollowUp(vv.TraceabilityFixture):
    def test_local_residual_takes_precedence_over_report_default(self) -> None:
        self.bench["details"] = {"converged": True, "residual_norm": 1e-6}
        self.payload["residual_norm"] = 5
        for fmt in FORMATS:
            for policy in ({}, {"require_solver_convergence": True}):
                with self.subTest(fmt=fmt, policy=policy):
                    self.assert_verified(self.verify(fmt, **policy))

    def test_inherited_and_contradictory_residuals_still_fail(self) -> None:
        cases = [
            ({"converged": True}, {"residual_norm": 5}, {}),
            ({"converged": True, "residual_norm": 1e-6},
             {"converged": True, "residual_norm": 5}, {}),
            ({"converged": True, "residual_norm": 5}, {"residual_norm": 1e-6}, {}),
            ({"residual_norm": 5}, {"converged": True}, {}),
            ({"converged": True, "residual_norm": 1e-6},
             {"residual_norm": 5}, {"max_residual": 1}),
        ]
        for fmt in FORMATS:
            for local, shared, policy in cases:
                with self.subTest(fmt=fmt, local=local, shared=shared, policy=policy):
                    original = copy.deepcopy(self.payload)
                    try:
                        self.bench["details"] = copy.deepcopy(local)
                        self.payload.update(copy.deepcopy(shared))
                        self.assert_blocked(
                            self.verify(fmt, **policy), "SOLVER_RESIDUAL_EXCEEDED", vv.FAILED
                        )
                    finally:
                        self.payload = original

    def test_required_convergence_with_large_unclaimed_residual_fails_closed(self) -> None:
        self.bench["details"] = {"residual_norm": 5}
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.verify(fmt, require_solver_convergence=True)
                self.assert_blocked(report, "SOLVER_RESIDUAL_EXCEEDED", vv.FAILED)
                self.assertIn("MISSING_SOLVER_CONVERGENCE", self.codes(report))
        self.bench["details"] = {"residual_norm": 1e-6}
        report = self.verify(require_solver_convergence=True)
        self.assert_blocked(report, "MISSING_SOLVER_CONVERGENCE", vv.INCOMPLETE)

    def test_many_ordinary_mesh_studies_are_fully_checked(self) -> None:
        def study(last: float = 1.0) -> dict[str, Any]:
            return {"mesh_study": {"converged": True, "levels": [
                {"elements": 10 * (i + 1), "value": 1.0 if i < 11 else last}
                for i in range(12)
            ]}}

        payload = {"items": [study() for _ in range(4000)]}
        findings = mesh_studies.check_mesh_studies(payload)
        self.assertTrue(findings)
        self.assertEqual({f.category for f in findings}, {"passed"})

        payload["items"][-1] = study(last=3.0)
        findings = mesh_studies.check_mesh_studies(payload)
        self.assertIn("MESH_CONVERGENCE_REVIEW_REQUIRED", {f.code for f in findings})
        self.assertNotIn("MESH_TRAVERSAL_LIMIT_EXCEEDED", {f.code for f in findings})

    def test_mesh_study_limit_still_fails_closed(self) -> None:
        original = mesh_studies.MAX_MESH_STUDY_NODES
        mesh_studies.MAX_MESH_STUDY_NODES = 2
        try:
            findings = mesh_studies.check_mesh_studies({
                "mesh_studies": [{"converged": True}, {"converged": True}, {"converged": True}]
            })
        finally:
            mesh_studies.MAX_MESH_STUDY_NODES = original
        self.assertIn("MESH_TRAVERSAL_LIMIT_EXCEEDED", {f.code for f in findings})


class TestAuxiliaryUncertaintyCoverage(hardening.TestUncertaintyCoverage):
    # Reuse fixture helpers only; inherited tests are disabled below.
    def scalar_rows(self) -> list[dict[str, Any]]:
        rows = self.rows(second=False)
        rows[0].pop("uncertainty")
        return rows

    def test_auxiliary_channel_mapping_does_not_replace_scalar(self) -> None:
        for fmt in FORMATS:
            for location in ("instrument", "calibration"):
                with self.subTest(fmt=fmt, location=location):
                    report = self.run_rows(
                        fmt, self.scalar_rows(),
                        metadata={"measurement_uncertainty": 1},
                        benchmark_metadata={location: {"uncertainty": {"channel_1": 1}}},
                    )
                    self.assert_verified(report)

    def test_auxiliary_per_metric_mapping_still_requires_coverage(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.run_rows(
                    fmt, self.scalar_rows(),
                    metadata={"measurement_uncertainty": 1},
                    benchmark_metadata={"instrument": {"uncertainty": {"stress_mpa": 1}}},
                )
                self.assertNotEqual(report.verdict, typed.VERIFIED)
                self.assertIn("MISSING_PHYSICAL_UNCERTAINTY", self.codes(report))

    def test_auxiliary_mapping_without_scalar_is_incomplete(self) -> None:
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                report = self.run_rows(
                    fmt, self.scalar_rows(),
                    benchmark_metadata={"calibration": {"uncertainty": {"channel_1": 1}}},
                )
                self.assertNotEqual(report.verdict, typed.VERIFIED)
                self.assertIn("MISSING_PHYSICAL_UNCERTAINTY", self.codes(report))

    def test_auxiliary_conflicting_metric_uncertainty_fails(self) -> None:
        report = self.run_rows(
            "json", self.scalar_rows(),
            metadata={"measurement_uncertainty": 1},
            benchmark_metadata={"instrument": {"uncertainty": {
                "stress_mpa": 2, "other_stress_mpa": 1,
            }}},
        )
        self.assert_failed(report, "CONFLICTING_MEASUREMENT_UNCERTAINTY")


# Avoid rerunning the parent class's tests under this subclass.
for _name in list(vars(hardening.TestUncertaintyCoverage)):
    if _name.startswith("test_"):
        setattr(TestAuxiliaryUncertaintyCoverage, _name, None)
