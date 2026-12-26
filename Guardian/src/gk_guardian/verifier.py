"""Top-level read-only verification orchestrator for GK Guardian Phase 1."""

from __future__ import annotations

from collections.abc import Mapping
import json
from pathlib import Path
from typing import Any

from .adapters import normalize_input
from .checks import (
    classify_evidence,
    verify_artifacts,
    verify_benchmark,
    verify_provenance,
)
from .policy import (
    EvidencePolicy,
    evaluate_evidence_policy,
    load_evidence_policy,
    parse_evidence_policy,
)
from .models import (
    EVIDENCE_UNKNOWN,
    GUARDIAN_SCHEMA_VERSION,
    VERDICT_FAILED,
    VERDICT_INCOMPLETE,
    VERDICT_VERIFIED,
    EvidenceClassification,
    Finding,
    GuardianReport,
)

DOCUMENTED_LIMITATIONS: list[str] = [
    "Read-only audit only: Guardian does not re-run solvers (CalculiX, OpenFOAM, etc.) or validate physics assumptions, boundary conditions, or mesh convergence.",
    "Offline-only checks: Guardian does not query GitHub/CI APIs to confirm that a recorded commit SHA or CI URL exists remotely.",
    "Unit checking relies on explicit unit metadata or recognized metric-key suffixes; custom unitless keys require human verification.",
    "Phase 1 has no LLM, no automated sign-off, and no authority to approve hardware, flight, or safety-critical decisions; qualified human engineering review is always required.",
]


def _corrupted_report(
    message: str,
    *,
    source_path: str | None = None,
    code: str = "CORRUPTED_INPUT",
) -> GuardianReport:
    fail_finding = Finding(
        code=code,
        category="failed",
        subject="input",
        message=message,
    )
    review_finding = Finding(
        code="HUMAN_REVIEW_CORRUPTED_INPUT",
        category="human_review",
        subject="input",
        message="Input payload is corrupted or unreadable and must be inspected by a human engineer.",
    )
    return GuardianReport(
        guardian_schema_version=GUARDIAN_SCHEMA_VERSION,
        input_format="invalid",
        source_path=source_path,
        verdict=VERDICT_FAILED,
        claimed_overall_ok=None,
        independent_math_ok=False,
        evidence_classification=EvidenceClassification(
            classification=EVIDENCE_UNKNOWN,
            declared_type=None,
            inferred_type=EVIDENCE_UNKNOWN,
            is_physical_measurement=False,
            contradiction=False,
            signals=[],
            summary="Input could not be parsed; evidence type is unknown.",
        ),
        benchmarks=[],
        provenance=[],
        artifacts=[],
        passed=[],
        failed=[fail_finding],
        missing=[],
        human_review=[review_finding],
        limitations=list(DOCUMENTED_LIMITATIONS),
    )


def _coerce_policy(
    policy: EvidencePolicy | Mapping[str, Any] | None,
) -> EvidencePolicy | None:
    if policy is None:
        return None
    if isinstance(policy, EvidencePolicy):
        return policy
    return parse_evidence_policy(policy)


def verify_report_data(
    payload: Any,
    *,
    source_path: str | None = None,
    artifacts_dir: str | Path | None = None,
    policy: EvidencePolicy | Mapping[str, Any] | None = None,
) -> GuardianReport:
    """Verify an in-memory JSON object without mutating it or fabricating missing fields."""
    if not isinstance(payload, Mapping):
        return _corrupted_report(
            f"Expected a top-level JSON object, got {type(payload).__name__}.",
            source_path=source_path,
            code="CORRUPTED_JSON_ROOT",
        )

    normalized = normalize_input(payload, source_path=source_path)

    all_findings: list[Finding] = []
    for issue in normalized.structural_issues:
        all_findings.append(
            Finding(
                code=issue["code"],
                category="failed",
                subject=issue["subject"],
                message=issue["message"],
            )
        )
    bench_verifications = []
    for bench in normalized.benchmarks:
        bv, b_findings = verify_benchmark(bench)
        bench_verifications.append(bv)
        all_findings.extend(b_findings)

    if not bench_verifications:
        all_findings.append(
            Finding(
                code="NO_BENCHMARKS",
                category="failed",
                subject="benchmarks",
                message="Report contains zero benchmark entries.",
            )
        )

    independent_math_ok = bool(bench_verifications) and all(
        b.independent_ok for b in bench_verifications
    )

    claimed_overall_ok: bool | None = (
        normalized.claimed_overall_ok
        if isinstance(normalized.claimed_overall_ok, bool)
        else None
    )
    if normalized.claimed_overall_ok is not None and not isinstance(
        normalized.claimed_overall_ok, bool
    ):
        all_findings.append(
            Finding(
                code="CORRUPTED_OVERALL_OK",
                category="failed",
                subject="overall.ok",
                message=(
                    "Top-level 'ok' field must be a boolean, got "
                    f"{normalized.claimed_overall_ok!r}."
                ),
            )
        )
    elif (
        normalized.input_format != "single_benchmark_report"
        and claimed_overall_ok is True
        and not independent_math_ok
    ):
        all_findings.append(
            Finding(
                code="CONTRADICTORY_OVERALL_OK_TRUE",
                category="failed",
                subject="overall.ok",
                message=(
                    "CONTRADICTION: Top-level report claimed ok=true, but one or more "
                    "benchmarks failed independent Guardian verification."
                ),
            )
        )
    elif (
        normalized.input_format != "single_benchmark_report"
        and claimed_overall_ok is False
        and independent_math_ok
    ):
        all_findings.append(
            Finding(
                code="CONTRADICTORY_OVERALL_OK_FALSE",
                category="failed",
                subject="overall.ok",
                message=(
                    "CONTRADICTION: Top-level report claimed ok=false, but all "
                    "benchmarks passed independent verification."
                ),
            )
        )

    evidence_cls, cls_findings = classify_evidence(normalized)
    all_findings.extend(cls_findings)

    provenance_checks, prov_findings = verify_provenance(normalized)
    all_findings.extend(prov_findings)

    resolved_policy = _coerce_policy(policy)
    require_complete_dir = (
        resolved_policy.require_complete_directory_coverage
        if resolved_policy is not None
        else True
    )
    artifact_entries, art_findings = verify_artifacts(
        normalized,
        artifacts_dir=artifacts_dir,
        require_complete_directory_coverage=require_complete_dir,
    )
    all_findings.extend(art_findings)

    policy_findings = evaluate_evidence_policy(
        resolved_policy,
        data=normalized,
        evidence_cls=evidence_cls,
        provenance=provenance_checks,
        artifacts=artifact_entries,
    )
    all_findings.extend(policy_findings)

    # Always require explicit human engineering sign-off on model/domain assumptions
    all_findings.append(
        Finding(
            code="ENGINEERING_DOMAIN_REVIEW",
            category="human_review",
            subject="engineering_review",
            message=(
                "Human engineering review is required to validate boundary conditions, "
                "material properties, mesh adequacy, and fitness for intended use."
            ),
        )
    )

    passed = [f for f in all_findings if f.category == "passed"]
    failed = [f for f in all_findings if f.category == "failed"]
    missing = [f for f in all_findings if f.category == "missing"]
    human_review = [f for f in all_findings if f.category == "human_review"]

    if failed:
        verdict = VERDICT_FAILED
    elif missing:
        verdict = VERDICT_INCOMPLETE
    else:
        verdict = VERDICT_VERIFIED

    return GuardianReport(
        guardian_schema_version=GUARDIAN_SCHEMA_VERSION,
        input_format=normalized.input_format,
        source_path=source_path,
        verdict=verdict,
        claimed_overall_ok=claimed_overall_ok,
        independent_math_ok=independent_math_ok,
        evidence_classification=evidence_cls,
        benchmarks=bench_verifications,
        provenance=provenance_checks,
        artifacts=artifact_entries,
        passed=passed,
        failed=failed,
        missing=missing,
        human_review=human_review,
        limitations=list(DOCUMENTED_LIMITATIONS),
    )


def verify_report_file(
    report_path: str | Path,
    *,
    artifacts_dir: str | Path | None = None,
    policy: EvidencePolicy | Mapping[str, Any] | None = None,
    policy_path: str | Path | None = None,
) -> GuardianReport:
    """Read and verify a JSON report file on disk without modifying any files."""
    path = Path(report_path)
    source_str = str(report_path)
    if not path.is_file():
        return _corrupted_report(
            f"Report file not found: {source_str}",
            source_path=source_str,
            code="REPORT_FILE_NOT_FOUND",
        )
    try:
        raw_text = path.read_text(encoding="utf-8")
        payload = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return _corrupted_report(
            f"Failed to parse JSON report '{source_str}': {exc}",
            source_path=source_str,
            code="CORRUPTED_JSON",
        )
    effective_policy: EvidencePolicy | Mapping[str, Any] | None = policy
    if effective_policy is None and policy_path is not None:
        effective_policy = load_evidence_policy(policy_path)
    return verify_report_data(
        payload,
        source_path=source_str,
        artifacts_dir=artifacts_dir,
        policy=effective_policy,
    )
