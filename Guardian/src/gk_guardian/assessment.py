"""Separate evidence-integrity, numerical-consistency, and evidence-completeness assessments."""

from __future__ import annotations

from dataclasses import replace

from .models import (
    STATUS_FAIL,
    STATUS_PASS,
    ArtifactAuditEntry,
    AssessmentSummary,
    AxisAssessment,
    BenchmarkVerification,
    Finding,
    ProvenanceCheck,
)
from .policy import EvidencePolicy
from .vv_traceability import has_vv_requirements

_OPTIONAL_PROVENANCE_CODES = {
    "MISSING_COMMIT_SHA": "git.commit_sha",
    "MISSING_CI_RUN_URL": "ci.run_url",
    "MISSING_TIMESTAMP": "timestamp",
    "MISSING_HOST_ENVIRONMENT": "environment.host",
    "MISSING_SOLVER_VERSION": "environment.solver",
}

_ENGINEERING_FAILURE_CODES = frozenset(
    {
        "SOLVER_NONCONVERGENCE",
        "SOLVER_RESIDUAL_EXCEEDED",
        "INVALID_CONVERGENCE_METADATA",
        "INVALID_MEASUREMENT_UNCERTAINTY",
        "CONFLICTING_MEASUREMENT_UNCERTAINTY",
        "INVALID_MATERIAL_PROPERTY",
        "INVALID_MESH_METADATA",
        "MESH_STUDY_FAILED",
        "MESH_TRAVERSAL_LIMIT_EXCEEDED",
    }
)

_ARTIFACT_STRUCTURE = frozenset(
    {"MALFORMED_ARTIFACTS_CONTAINER", "MALFORMED_ARTIFACT_ENTRY"}
)

_COMPLETENESS_ARTIFACT_CODES = frozenset(
    {
        "MISSING_ARTIFACT_MANIFEST",
        "EPHEMERAL_SOURCE_ARTIFACT",
        "UNHASHED_SOURCE_ARTIFACT",
        "UNAVAILABLE_ARTIFACT_FILE",
        "UNACCOUNTED_SOURCE_ARTIFACT",
        "UNVERIFIED_DIRECTORY_CONTENTS",
        "EMPTY_SOURCE_DIRECTORY",
        "INCOMPLETE_DIRECTORY_COVERAGE",
        "DIRECTORY_COMPLETENESS_RELAXED",
        "SOURCE_ARTIFACT_NOT_VERIFIED",
        "ARTIFACT_NOT_LOCALLY_VERIFIED",
        "UNSAFE_ARTIFACT_PATH",
        "UNSAFE_SOURCE_ARTIFACT_PATH",
        "CSV_INPUT_NOT_IN_MANIFEST",
    }
)


def _codes(findings: list[Finding]) -> list[str]:
    return list(dict.fromkeys(f.code for f in findings))


def _problems(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.category in ("failed", "missing")]


def apply_optional_provenance(
    policy: EvidencePolicy | None,
    provenance: list[ProvenanceCheck],
    findings: list[Finding],
) -> tuple[list[ProvenanceCheck], list[Finding]]:
    """Make absent provenance non-blocking only when an explicit auditor policy allows it.

    Corrupted or abbreviated values are never waived.
    """
    if policy is None or not policy.optional_provenance_fields or policy.parse_errors:
        return provenance, findings
    optional = set(policy.optional_provenance_fields)
    waived: set[str] = set()
    updated: list[Finding] = []
    for finding in findings:
        field_name = _OPTIONAL_PROVENANCE_CODES.get(finding.code)
        if field_name is not None and field_name in optional:
            waived.add(field_name)
            updated.append(
                Finding(
                    code="OPTIONAL_PROVENANCE_NOT_SUPPLIED",
                    category="human_review",
                    subject=finding.subject,
                    message=(
                        f"Provenance field '{field_name}' was not supplied; the explicit "
                        "required-evidence policy declares this field optional."
                    ),
                )
            )
        else:
            updated.append(finding)
    checks = [
        replace(check, message=check.message + " Declared optional by the supplied policy.")
        if check.field in waived
        else check
        for check in provenance
    ]
    return checks, updated


def _integrity(
    artifacts: list[ArtifactAuditEntry],
    findings: list[Finding],
) -> AxisAssessment:
    problems = _problems(findings)
    failed = [f for f in problems if f.category == "failed"]
    if failed or any(a.status == STATUS_FAIL for a in artifacts):
        return AxisAssessment(
            "FAILED",
            "One or more input files, artifact paths, or integrity checks failed.",
            _codes(failed),
        )
    if not artifacts:
        return AxisAssessment(
            "UNVERIFIED",
            "No artifact bytes were verified against a SHA-256 manifest.",
            _codes(problems) or ["NO_VERIFIED_ARTIFACTS"],
        )
    if problems or any(a.status != STATUS_PASS for a in artifacts):
        return AxisAssessment(
            "UNVERIFIED",
            "Some evidence files have not been verified against SHA-256 hashes.",
            _codes(problems),
        )
    return AxisAssessment(
        "PASSED",
        f"All {len(artifacts)} artifact audit entries passed local integrity verification. "
        "Matching hashes do not establish that the evidence set is complete.",
        [],
    )


def _numerical(
    benchmarks: list[BenchmarkVerification],
    findings: list[Finding],
) -> AxisAssessment:
    problems = _problems(findings)
    failed = [f for f in problems if f.category == "failed"]
    if failed:
        return AxisAssessment(
            "FAILED",
            "Independent numerical, unit, or pass/fail consistency checks failed.",
            _codes(failed),
        )
    metric_count = sum(len(b.metrics) for b in benchmarks)
    if problems or metric_count == 0 or not all(b.independent_ok for b in benchmarks):
        return AxisAssessment(
            "UNVERIFIED",
            "Numerical consistency could not be fully verified because required values, "
            "units, or claims are missing.",
            _codes(problems),
        )
    return AxisAssessment(
        "PASSED",
        f"Independently recomputed {metric_count} metric(s); values, units, tolerances, "
        "and claims are consistent.",
        [],
    )


def has_concrete_requirements(policy: EvidencePolicy) -> bool:
    """Return True when a policy declares at least one concrete evidence requirement."""
    return any(
        (
            policy.required_evidence_types,
            policy.required_provenance_fields,
            policy.required_benchmarks,
            policy.required_metrics,
            policy.acceptance_criteria,
            policy.required_artifact_roles,
            policy.required_artifact_paths,
            policy.require_full_artifacts_scan is True,
            has_vv_requirements(policy),
            policy.expected_spec_sha256 is not None,
        )
    )


def _completeness(
    policy: EvidencePolicy | None,
    gaps: list[Finding],
) -> AxisAssessment:
    if policy is None:
        return AxisAssessment(
            "UNVERIFIED",
            "NO_REQUIRED_EVIDENCE_POLICY: no required-evidence policy was supplied; "
            "completeness cannot be established.",
            ["NO_REQUIRED_EVIDENCE_POLICY"],
        )
    if policy.parse_errors:
        return AxisAssessment(
            "UNVERIFIED",
            "INVALID_POLICY: the required-evidence policy is invalid; completeness cannot "
            "be established.",
            ["INVALID_POLICY"],
        )
    unknown = [f for f in gaps if f.code == "UNVERIFIED_POLICY_REQUIREMENT"]
    definite = [f for f in gaps if f.code != "UNVERIFIED_POLICY_REQUIREMENT"]
    if not has_concrete_requirements(policy):
        if policy.unknown_requirements:
            return AxisAssessment(
                "UNVERIFIED",
                "UNVERIFIED_POLICY_REQUIREMENT: the policy contains only unknown requirements; "
                "completeness cannot be established.",
                ["UNVERIFIED_POLICY_REQUIREMENT"],
            )
        return AxisAssessment(
            "UNVERIFIED",
            "EMPTY_REQUIRED_EVIDENCE_POLICY: the policy defines no concrete evidence "
            "requirements; completeness cannot be established.",
            ["EMPTY_REQUIRED_EVIDENCE_POLICY"],
        )
    if definite:
        return AxisAssessment(
            "INCOMPLETE",
            "Required evidence, provenance, or directory coverage is missing, failed, "
            "or unverified.",
            _codes(definite + unknown),
        )
    if unknown or policy.unknown_requirements:
        return AxisAssessment(
            "UNVERIFIED",
            "UNVERIFIED_POLICY_REQUIREMENT: one or more policy requirements are unknown "
            "to Guardian and remain unverified.",
            ["UNVERIFIED_POLICY_REQUIREMENT"],
        )
    return AxisAssessment(
        "COMPLETE",
        "All requirements of the supplied policy, provenance checks, and referenced "
        "directory coverage are satisfied.",
        [],
    )


def assess(
    *,
    policy: EvidencePolicy | None,
    benchmarks: list[BenchmarkVerification],
    artifacts: list[ArtifactAuditEntry],
    structural: list[Finding],
    numerical: list[Finding],
    classification: list[Finding],
    provenance: list[Finding],
    integrity: list[Finding],
    policy_findings: list[Finding],
    extra_completeness: list[Finding],
) -> AssessmentSummary:
    """Build the three independent assessments from existing verification findings."""
    artifact_structure = [f for f in structural if f.code in _ARTIFACT_STRUCTURE]
    benchmark_structure = [f for f in structural if f.code not in _ARTIFACT_STRUCTURE]

    integrity_findings = [
        f for f in integrity
        if f.code not in (
            "DIRECTORY_COMPLETENESS_RELAXED",
            "MISSING_SPEC_TRACEABILITY",
            "PARTIAL_SPEC_TRACEABILITY",
            "MISSING_EXPECTED_SPECIFICATION",
        )
    ] + artifact_structure

    completeness_gaps: list[Finding] = []
    completeness_gaps.extend(structural)
    completeness_gaps.extend(f for f in numerical if f.category == "missing")
    completeness_gaps.extend(f for f in numerical if f.code in ("NO_BENCHMARKS", "NO_METRICS"))
    completeness_gaps.extend(_problems(classification))
    completeness_gaps.extend(_problems(provenance))
    completeness_gaps.extend(
        f
        for f in integrity
        if f.code in _COMPLETENESS_ARTIFACT_CODES or f.category in ("failed", "missing")
    )
    completeness_gaps.extend(_problems(policy_findings))
    completeness_gaps.extend(_problems(extra_completeness))
    completeness_gaps.extend(
        f for f in extra_completeness if f.code == "MESH_CONVERGENCE_REVIEW_REQUIRED"
    )

    return AssessmentSummary(
        evidence_integrity=_integrity(artifacts, integrity_findings),
        numerical_consistency=_numerical(
            benchmarks,
            [
                f for f in numerical
                if f.code != "MISSING_AUDITOR_ACCEPTANCE_CRITERIA"
            ] + benchmark_structure + [
                f for f in extra_completeness if f.code in _ENGINEERING_FAILURE_CODES
            ],
        ),
        evidence_completeness=_completeness(policy, completeness_gaps),
    )


def assess_rejected_input(
    code: str,
    policy: EvidencePolicy | None,
) -> AssessmentSummary:
    """Assess an input that was rejected before normal verification."""
    integrity = AxisAssessment(
        "FAILED",
        "The input could not be read or parsed as a valid report.",
        [code],
    )
    numerical = AxisAssessment(
        "UNVERIFIED",
        "Numerical consistency was not assessed because the input was rejected.",
        [code],
    )
    if code == "INVALID_CSV_NUMBER":
        integrity = AxisAssessment(
            "UNVERIFIED",
            "Artifact integrity was not assessed because the CSV contains an invalid number.",
            [code],
        )
        numerical = AxisAssessment("FAILED", "The CSV contains an invalid numeric value.", [code])
    elif code == "MISSING_CSV_UNIT":
        integrity = AxisAssessment(
            "UNVERIFIED",
            "Artifact integrity was not assessed because the CSV is missing a unit.",
            [code],
        )
    elif code == "INVALID_CSV_BOOLEAN":
        integrity = AxisAssessment(
            "UNVERIFIED",
            "Artifact integrity was not assessed because the CSV contains an invalid claim.",
            [code],
        )
        numerical = AxisAssessment("FAILED", "The CSV contains an invalid pass/fail claim.", [code])

    gap = Finding(
        code=code,
        category="failed",
        subject="input",
        message="Input was rejected.",
    )
    return AssessmentSummary(
        evidence_integrity=integrity,
        numerical_consistency=numerical,
        evidence_completeness=_completeness(policy, [gap]),
    )
