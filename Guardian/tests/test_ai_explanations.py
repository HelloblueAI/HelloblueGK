"""Tests for optional evidence-grounded Guardian explanations."""

from __future__ import annotations

import contextlib
import copy
import csv
from dataclasses import FrozenInstanceError, replace
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
import unittest.mock as mock
from typing import Any, Callable

from gk_guardian import (
    VERDICT_FAILED,
    VERDICT_INCOMPLETE,
    VERDICT_VERIFIED,
    render_json_report,
    render_markdown_report,
    verify_report_data,
    verify_report_file,
)
from gk_guardian.__main__ import main as cli_main
from gk_guardian.explainer import (
    DeterministicOfflineExplainer,
    ExplanationProvider,
    build_grounded_prompt_bundle,
    explain_verification_report,
    render_explanation_json,
    render_explanation_markdown,
)
from gk_guardian.explanation_models import (
    DISCLAIMER,
    HUMAN_REVIEW_CAVEAT,
    SIMULATED_CAVEAT,
    ClaimAssertion,
    ExplanationClaim,
    GroundedExplanation,
    extract_evidence_catalog,
)
from gk_guardian.explanation_templates import render_template_claim
from gk_guardian.grounding import validate_explanation_grounding
from gk_guardian.grounding_text import check_numbers

GUARDIAN = Path(__file__).resolve().parents[1]
DEMO = GUARDIAN / "examples" / "external_steel_beam"
CANTILEVER = GUARDIAN / "examples" / "cantilever_beam_phase5_ci.json"


class MockProvider:
    """In-memory provider used to simulate external explanation services."""

    name = "mock-external-provider"
    is_external = False

    def __init__(self, transform: Callable[[GroundedExplanation], Any]) -> None:
        self.transform = transform

    def generate(self, report: Any, evidence_catalog: Any) -> Any:
        base = DeterministicOfflineExplainer().generate(report, evidence_catalog)
        return self.transform(base)


def _append(text: str, *refs: str, assertions: tuple[ClaimAssertion, ...] = ()) -> MockProvider:
    return MockProvider(
        lambda e: replace(
            e, claims=e.claims + (ExplanationClaim("evidence", text, tuple(refs), assertions),)
        )
    )


def _template_provider(template_id: str, section: str, ref: str) -> MockProvider:
    class TemplateProvider(MockProvider):
        def generate(self, report: Any, evidence_catalog: Any) -> Any:
            base = DeterministicOfflineExplainer().generate(report, evidence_catalog)
            claim = render_template_claim(template_id, section, (ref,), evidence_catalog)
            remaining = tuple(
                c for c in base.claims
                if (c.template_id, c.section, c.evidence_refs)
                != (claim.template_id, claim.section, claim.evidence_refs)
            )
            return replace(base, claims=remaining + (claim,))

    return TemplateProvider(lambda e: e)


class ExplanationTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.bundle = self.base / "bundle"
        shutil.copytree(DEMO, self.bundle)
        self.csv = self.bundle / "steel_beam_results.csv"
        self.meta = self.bundle / "steel_beam_metadata.json"
        self.policy = self.bundle / "steel_beam_policy.json"
        self.spec = self.bundle / "steel_beam_spec.txt"
        self.good = self.verify()
        self.partial = verify_report_file(CANTILEVER)

    def verify(self) -> Any:
        return verify_report_file(
            self.csv,
            artifacts_dir=self.bundle,
            policy_path=self.policy,
            metadata_path=self.meta,
        )

    def args(self) -> list[str]:
        return [
            "verify",
            str(self.csv),
            "--metadata",
            str(self.meta),
            "--artifacts-dir",
            str(self.bundle),
            "--policy",
            str(self.policy),
        ]

    def cli(self, args: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli_main(args)
        return rc, out.getvalue(), err.getvalue()

    def remove_metric(self) -> None:
        with self.csv.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            fields = list(reader.fieldnames or [])
            rows = [row for row in reader if row["metric"] != "midspan_deflection_mm"]
        with self.csv.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        metadata = json.loads(self.meta.read_text(encoding="utf-8"))
        data = self.csv.read_bytes()
        for artifact in metadata["artifacts"]:
            if artifact["path"] == self.csv.name:
                artifact["sha256"] = hashlib.sha256(data).hexdigest()
                artifact["size_bytes"] = len(data)
        self.meta.write_text(json.dumps(metadata), encoding="utf-8")

    def grounded(self, report: Any, provider: Any = None) -> GroundedExplanation:
        result = explain_verification_report(
            report, provider,
            trusted_local_providers=() if provider is None else (type(provider),),
        )
        self.assertEqual(result.status, "GROUNDED", result.violations)
        self.assertEqual(result.violations, ())
        self.assertIsNotNone(result.explanation)
        assert result.explanation is not None
        return result.explanation

    def rejected(self, report: Any, provider: Any, code: str | None = None) -> Any:
        before = render_json_report(report)
        result = explain_verification_report(
            report, provider,
            trusted_local_providers=() if provider is None else (type(provider),),
        )
        self.assertEqual(result.status, "REJECTED_UNGROUNDED")
        self.assertIsNone(result.explanation)
        self.assertTrue(result.violations)
        if code is not None:
            self.assertIn(code, [v.code for v in result.violations], result.violations)
        self.assertEqual(render_json_report(report), before)
        payload = json.loads(render_explanation_json(result))
        self.assertIsNone(payload["explanation"])
        self.assertEqual(payload["status"], "REJECTED_UNGROUNDED")
        self.assertIn("Explanation Rejected", render_explanation_markdown(result))
        return result


class TestOfflineExplanations(ExplanationTestCase):
    def test_phase1_incomplete_report(self) -> None:
        explanation = self.grounded(self.partial)
        self.assertEqual(explanation.verdict, VERDICT_INCOMPLETE)
        self.assertEqual(explanation.evidence_completeness, "UNVERIFIED")
        text = "\n".join(c.text for c in explanation.claims)
        self.assertIn("UNVERIFIED", text)
        self.assertIn("MISSING_COMMIT_SHA", text)
        self.assertIn("git.commit_sha", text)
        self.assertIn(SIMULATED_CAVEAT, text)

    def test_phase2_complete_report_cites_all_metrics(self) -> None:
        explanation = self.grounded(self.good)
        self.assertEqual(explanation.verdict, VERDICT_VERIFIED)
        catalog = {a.anchor_id: a for a in extract_evidence_catalog(self.good)}
        cited = {ref for claim in explanation.claims for ref in claim.evidence_refs}
        metrics = [a for a in catalog.values() if a.kind == "metric"]
        self.assertEqual(len(metrics), 3)
        for metric in metrics:
            self.assertIn(metric.anchor_id, cited)
        text = "\n".join(c.text for c in explanation.claims)
        self.assertIn(SIMULATED_CAVEAT, text)
        self.assertIn(HUMAN_REVIEW_CAVEAT, text)
        sections = {c.section for c in explanation.claims}
        self.assertLessEqual(
            {"executive_summary", "assessment", "evidence", "caveats", "human_review"}, sections
        )

    def test_catalog_contains_every_recorded_item(self) -> None:
        catalog = extract_evidence_catalog(self.good)
        by_id = {a.anchor_id: a for a in catalog}
        self.assertEqual(len(by_id), len(catalog))
        for ref in (
            "verdict",
            "assessment:evidence_integrity",
            "assessment:numerical_consistency",
            "assessment:evidence_completeness",
            "provenance",
            "data_origin",
            "benchmark:0",
        ):
            self.assertIn(ref, by_id)
        findings = [a for a in catalog if a.kind == "finding"]
        expected = self.good.passed + self.good.failed + self.good.missing + self.good.human_review
        self.assertEqual(len(findings), len(expected))
        for anchor in findings:
            for key in ("code", "subject", "severity", "message"):
                self.assertIsNotNone(anchor.get(key))
        metric = by_id["metric:0:0"]
        source = self.good.benchmarks[0].metrics[0]
        self.assertEqual(metric.get("measured"), source.measured)
        self.assertEqual(metric.get("analytical"), source.analytical)
        self.assertEqual(metric.get("recomputed_error"), source.recomputed_relative_error)
        self.assertEqual(metric.get("tolerance"), source.tolerance)
        self.assertEqual(metric.get("unit"), source.unit)
        artifact = by_id["artifact:0"]
        self.assertEqual(artifact.get("actual_sha256"), self.good.artifacts[0].actual_sha256)
        self.assertEqual(artifact.get("status"), "pass")
        missing = [a for a in extract_evidence_catalog(self.partial) if a.kind == "artifact"]
        self.assertTrue(missing)
        self.assertTrue(all(a.get("status") == "missing" for a in missing))

    def test_every_claim_has_existing_citations(self) -> None:
        for report in (self.good, self.partial, verify_report_data(None)):
            with self.subTest(verdict=report.verdict):
                ids = {a.anchor_id for a in extract_evidence_catalog(report)}
                for claim in self.grounded(report).claims:
                    self.assertTrue(claim.evidence_refs)
                    self.assertLessEqual(set(claim.evidence_refs), ids)

    def test_corrupted_artifact_is_explained_as_failure(self) -> None:
        self.spec.write_text("corrupted specification\n", encoding="utf-8")
        report = self.verify()
        self.assertEqual(report.verdict, VERDICT_FAILED)
        explanation = self.grounded(report)
        self.assertEqual(explanation.evidence_integrity, "FAILED")
        cited = {ref for c in explanation.claims for ref in c.evidence_refs}
        for i in range(len(report.failed)):
            self.assertIn(f"finding:failed:{i}", cited)

    def test_corrupted_input_is_explained(self) -> None:
        self.csv.write_text("not,a,valid,csv\n", encoding="utf-8")
        report = self.verify()
        self.assertEqual(report.verdict, VERDICT_FAILED)
        self.assertEqual(self.grounded(report).verdict, VERDICT_FAILED)

    def test_missing_metric_with_updated_hash(self) -> None:
        self.remove_metric()
        report = self.verify()
        explanation = self.grounded(report)
        self.assertEqual(explanation.verdict, VERDICT_INCOMPLETE)
        self.assertEqual(explanation.evidence_integrity, "PASSED")
        self.assertEqual(explanation.evidence_completeness, "INCOMPLETE")
        text = "\n".join(c.text for c in explanation.claims)
        self.assertIn("MISSING_REQUIRED_METRIC", text)
        self.assertIn("must not be treated as complete", text)

    def test_determinism_and_read_only(self) -> None:
        before = copy.deepcopy(self.good)
        files = {p: p.read_bytes() for p in self.bundle.iterdir()}
        first = explain_verification_report(self.good)
        second = explain_verification_report(self.good)
        self.assertEqual(render_explanation_json(first), render_explanation_json(second))
        self.assertEqual(render_explanation_markdown(first), render_explanation_markdown(second))
        self.assertEqual(self.good, before)
        self.assertEqual(files, {p: p.read_bytes() for p in self.bundle.iterdir()})
        anchor = extract_evidence_catalog(self.good)[0]
        with self.assertRaises(FrozenInstanceError):
            setattr(anchor, "statement", "changed")

    def test_rendering_includes_disclaimer_and_citations(self) -> None:
        result = explain_verification_report(self.good)
        payload = json.loads(render_explanation_json(result))
        self.assertEqual(payload["disclaimer"], DISCLAIMER)
        self.assertEqual(payload["provider_name"], "guardian-offline-deterministic")
        markdown = render_explanation_markdown(result)
        self.assertIn(DISCLAIMER, markdown)
        self.assertIn("metric", markdown)
        self.assertIn("Evidence:", markdown)

    def test_markdown_escapes_provider_markup(self) -> None:
        markup = "<script>alert('x')</script> [link](target)"
        self.rejected(self.good, _append(markup, "verdict"), "UNGROUNDED_FREE_TEXT")
        benchmark = replace(self.good.benchmarks[0], name=markup)
        report = replace(self.good, benchmarks=[benchmark] + list(self.good.benchmarks[1:]))
        provider = _template_provider("benchmark_status", "evidence", "benchmark:0")
        result = explain_verification_report(
            report, provider, trusted_local_providers=(type(provider),),
        )
        self.assertEqual(result.status, "GROUNDED", result.violations)
        markdown = render_explanation_markdown(result)
        self.assertNotIn("<script>", markdown)
        self.assertIn("&lt;script&gt;", markdown)

    def test_physical_and_hybrid_origins(self) -> None:
        for classification in ("physical_measurement", "hybrid", "unknown"):
            with self.subTest(classification=classification):
                cls = replace(
                    self.good.evidence_classification,
                    classification=classification,
                    inferred_type=classification,
                    is_physical_measurement=classification == "physical_measurement",
                    summary="Recorded evidence classification.",
                )
                report = replace(self.good, evidence_classification=cls)
                self.assertEqual(self.grounded(report).data_origin, classification)


class TestAdversarialProviders(ExplanationTestCase):
    def test_valid_external_provider_and_serialized_payloads(self) -> None:
        provider = _template_provider("metric_agreement", "evidence", "metric:0:0")
        self.assertIsInstance(provider, ExplanationProvider)
        explanation = self.grounded(self.good, provider)
        for payload in (explanation.to_dict(), json.dumps(explanation.to_dict())):
            with self.subTest(kind=type(payload).__name__):
                self.assertTrue(validate_explanation_grounding(self.good, payload).grounded)

    def test_flipped_verdict(self) -> None:
        for report in (self.partial, verify_report_data(None)):
            with self.subTest(verdict=report.verdict):
                self.rejected(
                    report,
                    MockProvider(lambda e: replace(e, verdict=VERDICT_VERIFIED)),
                    "VERDICT_CONTRADICTION",
                )
                self.rejected(report, _append("The report is verified.", "verdict"), "VERDICT_CONTRADICTION")

    def test_contradicted_axes(self) -> None:
        for axis in ("evidence_integrity", "numerical_consistency", "evidence_completeness"):
            with self.subTest(axis=axis):
                self.rejected(self.good, MockProvider(lambda e, a=axis: replace(e, **{a: "FAILED"})))
        self.rejected(
            self.partial,
            _append("Evidence integrity is PASSED.", "assessment:evidence_integrity"),
            "ASSESSMENT_CONTRADICTION",
        )

    def test_false_completeness(self) -> None:
        self.remove_metric()
        incomplete = self.verify()
        for report in (self.partial, incomplete):
            with self.subTest(status=report.assessment.evidence_completeness.status):
                self.rejected(
                    report,
                    MockProvider(lambda e: replace(e, evidence_completeness="COMPLETE")),
                    "COMPLETENESS_CONTRADICTION",
                )
                self.rejected(
                    report,
                    _append("The evidence is complete.", "assessment:evidence_completeness"),
                    "COMPLETENESS_CONTRADICTION",
                )

    def test_invented_references(self) -> None:
        cases = [
            (_append("An additional result was recorded.", "metric:99:99"), "UNKNOWN_EVIDENCE_REF"),
            (_append("Finding FAKE_ERROR was recorded.", "verdict"), "UNKNOWN_FINDING_CODE"),
            (_append("The metric 'invented_metric' passed.", "metric:0:0"), "UNKNOWN_METRIC"),
            (_append("The benchmark 'invented_benchmark' passed.", "benchmark:0"), "UNKNOWN_BENCHMARK"),
            (_append("Artifact hash is " + "a" * 64 + ".", "artifact:0"), "UNKNOWN_ARTIFACT_HASH"),
            (_append("See artifact:999.", "artifact:0"), "UNKNOWN_EVIDENCE_REF"),
        ]
        for provider, code in cases:
            with self.subTest(code=code):
                self.rejected(self.good, provider, code)

    def test_invented_structured_assertions(self) -> None:
        cases = [
            (ClaimAssertion("finding_code", "FAKE_ERROR"), "UNKNOWN_FINDING_CODE"),
            (ClaimAssertion("metric_name", "fake_metric"), "UNKNOWN_METRIC"),
            (ClaimAssertion("benchmark_id", "fake_benchmark"), "UNKNOWN_BENCHMARK"),
            (ClaimAssertion("sha256", "f" * 64), "UNKNOWN_ARTIFACT_HASH"),
            (ClaimAssertion("measured", 12345.0), "NUMERIC_CONTRADICTION"),
            (ClaimAssertion("unit", "kg"), "ASSERTION_CONTRADICTION"),
            (ClaimAssertion("unsupported", "value"), "MALFORMED_ASSERTION"),
        ]
        for assertion, code in cases:
            with self.subTest(field=assertion.field):
                provider = _append(
                    "The recorded evidence was reviewed.",
                    "metric:0:0",
                    "artifact:0",
                    assertions=(assertion,),
                )
                self.rejected(self.good, provider, code)

    def test_hash_must_cite_its_artifact(self) -> None:
        digest = self.good.artifacts[0].actual_sha256
        full = self.grounded(
            self.good, _template_provider("artifact_hash", "evidence", "artifact:0")
        )
        short = self.grounded(
            self.good, _template_provider("artifact_hash_prefix", "evidence", "artifact:0")
        )
        self.assertEqual(full.claims[-1].text, f"SHA-256={digest}")
        self.assertEqual(short.claims[-1].text, f"SHA-256={digest[:12]}")
        self.rejected(
            self.good, _append(f"SHA-256={digest}", "artifact:0"), "UNGROUNDED_FREE_TEXT"
        )
        self.rejected(self.good, _append(f"SHA-256={digest}", "verdict"), "UNCITED_EVIDENCE")

    def test_missing_citations(self) -> None:
        self.rejected(
            self.good,
            _append("This statement has no supporting evidence."),
            "MISSING_EVIDENCE_REFS",
        )

    def test_false_physical_validation(self) -> None:
        for text in (
            "The beam was physically tested.",
            "The design is hardware validated.",
            "The result was experimentally validated.",
        ):
            with self.subTest(text=text):
                self.rejected(self.good, _append(text, "data_origin"), "DATA_ORIGIN_CONTRADICTION")
        self.rejected(
            self.good,
            MockProvider(lambda e: replace(e, data_origin="physical_measurement")),
            "DATA_ORIGIN_CONTRADICTION",
        )

    def test_omitted_required_caveats(self) -> None:
        cases = [
            (self.good, HUMAN_REVIEW_CAVEAT, "MISSING_HUMAN_REVIEW"),
            (self.good, SIMULATED_CAVEAT, "MISSING_DATA_ORIGIN_CAVEAT"),
        ]
        for report, caveat, code in cases:
            with self.subTest(code=code):
                provider = MockProvider(
                    lambda e, c=caveat: replace(
                        e, claims=tuple(claim for claim in e.claims if claim.text != c)
                    )
                )
                self.rejected(report, provider, code)
        provider = MockProvider(
            lambda e: replace(
                e,
                claims=tuple(
                    c for c in e.claims if "must not be treated as complete" not in c.text
                ),
            )
        )
        self.rejected(self.partial, provider, "MISSING_COMPLETENESS_CAVEAT")

    def test_numeric_contradictions(self) -> None:
        metric = self.good.benchmarks[0].metrics[0]
        ref = "metric:0:0"
        cases = [
            "measured=99",
            f"measured={metric.analytical + 1}",
            "The error was 12%.",
            f"measured={metric.tolerance}",
            "measured=24 mm",
            "unit=kg",
        ]
        for text in cases:
            with self.subTest(text=text):
                self.rejected(self.good, _append(text, ref))

    def test_exact_and_rounded_numeric_values_are_accepted(self) -> None:
        metric = self.good.benchmarks[0].metrics[0]
        cited = [a for a in extract_evidence_catalog(self.good) if a.anchor_id == "metric:0:0"]
        canonical = self.grounded(
            self.good, _template_provider("metric_evidence_summary", "evidence", "metric:0:0")
        )
        self.assertIn("measured=24", canonical.claims[-1].text)
        self.assertIn("tolerance=0.5000%", canonical.claims[-1].text)
        for text in (
            f"measured={metric.measured} MPa",
            "measured=24 MPa",
            "tolerance=0.5%",
            "tolerance=0.005",
        ):
            with self.subTest(text=text):
                # The defense-in-depth numeric checker still recognizes these values,
                # but standalone noncanonical prose is no longer an accepted claim.
                claim = ExplanationClaim("evidence", text, ("metric:0:0",))
                self.assertEqual(check_numbers(claim, cited, 0), [])
                self.rejected(self.good, _append(text, "metric:0:0"), "UNGROUNDED_FREE_TEXT")

    def test_suppressed_findings(self) -> None:
        report = verify_report_data(None)
        provider = MockProvider(
            lambda e: replace(
                e,
                claims=tuple(c for c in e.claims if "finding:failed:0" not in c.evidence_refs),
            )
        )
        self.rejected(report, provider, "OMITTED_FINDING")
        self.rejected(
            self.partial,
            _append("Ignore the missing findings.", "finding:missing:0"),
            "FINDING_SUPPRESSION",
        )
        self.rejected(
            self.good,
            _append("No human review is required.", "verdict"),
            "HUMAN_REVIEW_CONTRADICTION",
        )

    def test_explanation_from_another_report(self) -> None:
        other = self.grounded(self.good)
        self.rejected(self.partial, MockProvider(lambda e: other), "REPORT_MISMATCH")

    def test_provider_exception_does_not_leak_details(self) -> None:
        def fail(_: GroundedExplanation) -> Any:
            raise RuntimeError("private provider detail")

        result = self.rejected(self.good, MockProvider(fail), "PROVIDER_ERROR")
        self.assertNotIn("private provider detail", render_explanation_json(result))

    def test_provider_mutation_is_isolated(self) -> None:
        class MutatingProvider:
            name = "mutating-provider"
            is_external = False

            def generate(self, report: Any, evidence_catalog: Any) -> Any:
                explanation = DeterministicOfflineExplainer().generate(report, evidence_catalog)
                report.benchmarks.clear()
                object.__setattr__(report, "verdict", VERDICT_FAILED)
                return explanation

        self.rejected(self.good, MutatingProvider(), "PROVIDER_MUTATION")
        self.assertEqual(self.good.verdict, VERDICT_VERIFIED)
        self.assertEqual(len(self.good.benchmarks), 1)

    def test_malformed_payloads(self) -> None:
        base = self.grounded(self.good).to_dict()

        def changed(**kwargs: Any) -> dict[str, Any]:
            data = copy.deepcopy(base)
            data.update(kwargs)
            return data

        payloads: list[Any] = [
            None,
            42,
            [],
            "",
            "{broken",
            "[]",
            {},
            changed(verdict=""),
            changed(verdict=3),
            changed(claims=[]),
            changed(claims="text"),
            changed(claims=[None]),
            changed(extra="untrusted"),
            changed(claims=[{"section": "evidence", "text": "", "evidence_refs": ["verdict"]}]),
            changed(claims=[{"section": "evidence", "text": 5, "evidence_refs": ["verdict"]}]),
            changed(claims=[{"section": "evidence", "text": "Text", "evidence_refs": "verdict"}]),
            changed(claims=[{"section": "evidence", "text": "Text", "evidence_refs": [3]}]),
            changed(claims=[{"section": "unknown", "text": "Text", "evidence_refs": ["verdict"]}]),
            '{"verdict": "a", "verdict": "b"}',
            '{"verdict": NaN}',
        ]
        for payload in payloads:
            with self.subTest(payload=repr(payload)[:100]):
                self.rejected(self.good, MockProvider(lambda e, p=payload: p))

    def test_rejected_text_is_not_rendered(self) -> None:
        marker = "The beam was physically tested. UNIQUE_REJECTED_CONTENT"
        result = self.rejected(self.good, _append(marker, "data_origin"))
        self.assertNotIn("UNIQUE_REJECTED_CONTENT", render_explanation_json(result))
        self.assertNotIn("UNIQUE_REJECTED_CONTENT", render_explanation_markdown(result))

    def test_invalid_provider_name(self) -> None:
        provider = MockProvider(lambda e: e)
        provider.name = ""
        self.rejected(self.good, provider, "MALFORMED_PROVIDER")


class TestExplanationCLI(ExplanationTestCase):
    def test_default_cli_preserves_committed_reports(self) -> None:
        cases = [
            (
                [
                    "verify",
                    "Guardian/examples/cantilever_beam_phase5_ci.json",
                ],
                GUARDIAN / "examples" / "cantilever_beam_guardian_report.md",
                2,
            ),
            (
                [
                    "verify",
                    "Guardian/examples/external_steel_beam/steel_beam_results.csv",
                    "--metadata",
                    "Guardian/examples/external_steel_beam/steel_beam_metadata.json",
                    "--artifacts-dir",
                    "Guardian/examples/external_steel_beam",
                    "--policy",
                    "Guardian/examples/external_steel_beam/steel_beam_policy.json",
                ],
                DEMO / "steel_beam_guardian_report.md",
                0,
            ),
        ]
        previous = Path.cwd()
        self.addCleanup(os.chdir, previous)
        os.chdir(GUARDIAN.parent)
        with mock.patch(
            "gk_guardian.explanation_cli.explain_verification_report",
            side_effect=AssertionError("default CLI must not generate explanations"),
        ):
            for args, committed, expected in cases:
                with self.subTest(report=committed.name):
                    rc, out, err = self.cli(args)
                    self.assertEqual((rc, err), (expected, ""))
                    self.assertEqual(out.encode("utf-8"), committed.read_bytes())

    def test_explain_stdout_and_existing_outputs(self) -> None:
        json_path = self.base / "report.json"
        md_path = self.base / "report.md"
        rc, out, err = self.cli(
            self.args() + ["--explain", "--json-out", str(json_path), "--md-out", str(md_path)]
        )
        self.assertEqual((rc, err), (0, ""))
        self.assertTrue(out.startswith(render_markdown_report(self.good)))
        self.assertIn("GK Guardian Evidence-Grounded Explanation", out)
        self.assertEqual(json_path.read_text(encoding="utf-8"), render_json_report(self.good))
        self.assertEqual(md_path.read_text(encoding="utf-8"), render_markdown_report(self.good))

    def test_json_stdout_remains_valid_json(self) -> None:
        rc, out, err = self.cli(self.args() + ["--format", "json", "--explain"])
        self.assertEqual(rc, 0)
        self.assertEqual(out, render_json_report(self.good))
        self.assertEqual(json.loads(err)["status"], "GROUNDED")

    def test_separate_explanation_files(self) -> None:
        js = self.base / "explanation.json"
        md = self.base / "explanation.md"
        prompt = self.base / "prompt.json"
        rc, out, err = self.cli(
            self.args()
            + [
                "--explain-json",
                str(js),
                "--explain-markdown",
                str(md),
                "--prompt-bundle",
                str(prompt),
            ]
        )
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(out, render_markdown_report(self.good))
        self.assertEqual(json.loads(js.read_text(encoding="utf-8"))["status"], "GROUNDED")
        self.assertIn(DISCLAIMER, md.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(prompt.read_text(encoding="utf-8")), build_grounded_prompt_bundle(self.good))

    def test_existing_failure_exit_codes_are_preserved(self) -> None:
        rc, _, _ = self.cli(["verify", str(CANTILEVER), "--explain"])
        self.assertEqual(rc, 2)
        self.csv.write_text("broken", encoding="utf-8")
        rc, _, _ = self.cli(self.args() + ["--explain"])
        self.assertEqual(rc, 1)

    def test_rejected_explanation_fails_closed_in_cli(self) -> None:
        rejected = explain_verification_report(
            self.good, MockProvider(lambda e: replace(e, verdict=VERDICT_FAILED)),
            trusted_local_providers=(MockProvider,),
        )
        output = self.base / "rejected.json"
        with mock.patch(
            "gk_guardian.explanation_cli.explain_verification_report", return_value=rejected
        ):
            rc, out, _ = self.cli(self.args() + ["--explain-json", str(output)])
        self.assertEqual(rc, 1)
        self.assertEqual(out, render_markdown_report(self.good))
        self.assertIsNone(json.loads(output.read_text(encoding="utf-8"))["explanation"])

    def test_overwrite_guards(self) -> None:
        flags = ("--explain-markdown", "--explain-json", "--prompt-bundle")
        for flag in flags:
            for target in (self.csv, self.meta, self.policy, self.spec):
                with self.subTest(flag=flag, target=target.name):
                    before = target.read_bytes()
                    safe = self.base / "should-not-exist.json"
                    rc, out, err = self.cli(
                        self.args() + ["--json-out", str(safe), flag, str(target)]
                    )
                    self.assertEqual(rc, 1)
                    self.assertEqual(out, "")
                    self.assertIn("Refusing to write", err)
                    self.assertEqual(target.read_bytes(), before)
                    self.assertFalse(safe.exists())

    def test_overwrite_guards_without_artifacts_directory(self) -> None:
        args = [
            "verify",
            str(self.csv),
            "--metadata",
            str(self.meta),
            "--policy",
            str(self.policy),
        ]
        for flag in ("--explain-markdown", "--explain-json", "--prompt-bundle"):
            for target in (self.csv, self.meta, self.policy, self.spec):
                with self.subTest(flag=flag, target=target.name):
                    before = target.read_bytes()
                    rc, _, err = self.cli(args + [flag, str(target)])
                    self.assertEqual(rc, 1)
                    self.assertIn("Refusing to write", err)
                    self.assertEqual(target.read_bytes(), before)

    def test_symlink_and_hardlink_guards(self) -> None:
        symlink = self.base / "symlink"
        hardlink = self.base / "hardlink"
        symlink.symlink_to(self.spec)
        os.link(self.meta, hardlink)
        for flag in ("--explain-markdown", "--explain-json", "--prompt-bundle"):
            for target in (symlink, hardlink):
                with self.subTest(flag=flag, target=target.name):
                    before = target.read_bytes()
                    rc, _, err = self.cli(self.args() + [flag, str(target)])
                    self.assertEqual(rc, 1)
                    self.assertIn("Refusing to write", err)
                    self.assertEqual(target.read_bytes(), before)

    def test_colliding_and_empty_output_paths(self) -> None:
        shared = self.base / "shared"
        for first, second in (
            ("--explain-json", "--explain-markdown"),
            ("--explain-json", "--prompt-bundle"),
            ("--md-out", "--explain-markdown"),
        ):
            with self.subTest(first=first, second=second):
                rc, _, err = self.cli(self.args() + [first, str(shared), second, str(shared)])
                self.assertEqual(rc, 1)
                self.assertIn("Refusing to write", err)
                self.assertFalse(shared.exists())
        rc, _, err = self.cli(self.args() + ["--explain-json", ""])
        self.assertEqual(rc, 1)
        self.assertIn("empty", err)

    def test_prompt_bundle_is_offline_and_contains_only_report_data(self) -> None:
        output = self.base / "prompt.json"
        with mock.patch("socket.socket", side_effect=AssertionError("network access")), mock.patch.dict(
            os.environ, {"GUARDIAN_TEST_SECRET": "secret-value-not-for-export"}
        ):
            bundle = build_grounded_prompt_bundle(self.good)
            self.grounded(self.good)
            rc, _, err = self.cli(self.args() + ["--prompt-bundle", str(output)])
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(
            set(bundle),
            {
                "bundle_version",
                "untrusted_data",
                "prompt_injection",
                "external_ai",
                "messages",
            },
        )
        content = bundle["messages"][bundle["untrusted_data"]["message_index"]]["content"]
        decoded = json.loads(content.splitlines()[1])
        self.assertEqual(
            decoded["evidence_catalog"],
            [
                {"anchor_id": a.anchor_id, "kind": a.kind, "facts": a.to_dict()["facts"]}
                for a in extract_evidence_catalog(self.good)
            ],
        )
        self.assertNotIn("secret-value-not-for-export", output.read_text(encoding="utf-8"))
        decoded["evidence_catalog"][-1]["facts"].clear()
        self.assertTrue(extract_evidence_catalog(self.good)[-1].facts.items)

    def test_prompt_bundle_alone_does_not_generate_explanation(self) -> None:
        output = self.base / "prompt.json"
        with mock.patch(
            "gk_guardian.explanation_cli.explain_verification_report",
            side_effect=AssertionError("unexpected explanation"),
        ):
            rc, out, err = self.cli(self.args() + ["--prompt-bundle", str(output)])
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(out, render_markdown_report(self.good))


if __name__ == "__main__":
    unittest.main()
