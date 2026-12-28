"""Top-level read-only verification orchestrator for GK Guardian Phase 1."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, replace
from functools import wraps
from pathlib import Path
import stat
from typing import Any

from .acceptance import UNVERSIONED_POLICY, canonical_policy_sha256, top_level_criteria_findings
from .adapters import normalize_input
from .assessment import apply_optional_provenance, assess, assess_rejected_input
from .csv_adapter import ExternalInputError, load_metadata, parse_csv_report
from .csv_binding import check_csv_binding
from .io_safety import (
    MAX_REPORT_BYTES,
    canonical_relative_path,
    InputSafetyError,
    parse_json,
    read_regular_file,
    validate_filesystem_path,
    validate_structure,
)
from .verification_safety import (
    check_evidence_limits,
    contains_nonfinite,
    report_content_problem,
    safe_source_path,
)
from .evidence_consistency import enforce_evidence_consistency
from .vv_integration import (
    adapt_physical_provenance,
    annotate_benchmarks,
    check_artifact_traceability,
    check_engineering_metadata,
    report_activity,
)
from .checks import (
    classify_evidence,
    verify_artifacts,
    verify_benchmark,
    verify_provenance,
)
from .policy import (
    EvidencePolicy,
    directory_policy_errors,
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
    policy: EvidencePolicy | None = None,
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
    report = GuardianReport(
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
        assessment=assess_rejected_input(code, policy),
    )
    return _record_policy(report, policy)


def _policy_identity(policy: EvidencePolicy | None) -> tuple[str | None, str | None]:
    if policy is None:
        return None, None
    version = policy.policy_version
    if version is None and not policy.parse_errors:
        version = UNVERSIONED_POLICY
    digest = policy.policy_sha256
    if digest is None and policy.source_path is None and not policy.parse_errors:
        # Directly constructed EvidencePolicy objects have no original JSON document.
        data = asdict(policy)
        data.pop("policy_sha256", None)
        data.pop("source_path", None)
        if data.get("max_residual") is None:
            data.pop("max_residual", None)
        try:
            digest = canonical_policy_sha256(data)
        except (TypeError, ValueError, RecursionError):
            digest = None
    return version, digest


def _record_policy(report: GuardianReport, policy: EvidencePolicy | None) -> GuardianReport:
    version, digest = _policy_identity(policy)
    source = "exporter"
    if policy is not None and policy.parse_errors:
        source = "invalid_policy"
    elif policy is not None and policy.acceptance_criteria:
        source = "auditor"
    return replace(
        report,
        policy_version=version,
        policy_sha256=digest,
        acceptance_criteria_source=source,
    )


def _coerce_policy(
    policy: EvidencePolicy | Mapping[str, Any] | None,
) -> EvidencePolicy | None:
    if policy is None:
        return None
    if isinstance(policy, EvidencePolicy):
        errors: list[str] = []
        invalid = [
            path for path in policy.required_artifact_paths
            if canonical_relative_path(path) is None
        ]
        if invalid:
            errors.append(
                "Policy field 'required_artifact_paths' contains unsafe or non-canonical paths."
            )
        errors.extend(
            error for error in directory_policy_errors(policy)
            if error not in policy.parse_errors
        )
        if errors:
            return replace(policy, parse_errors=policy.parse_errors + tuple(errors))
        return policy
    try:
        validate_structure(policy, allow_nonfinite=True)
    except InputSafetyError as exc:
        return EvidencePolicy(parse_errors=(f"Policy input is invalid: {exc}",))
    return parse_evidence_policy(policy)


def verify_report_data(
    payload: Any,
    *,
    source_path: str | None = None,
    artifacts_dir: str | Path | None = None,
    policy: EvidencePolicy | Mapping[str, Any] | None = None,
) -> GuardianReport:
    """Verify an in-memory JSON object without mutating it or fabricating missing fields."""
    return _verify_report_data(
        payload,
        source_path=source_path,
        artifacts_dir=artifacts_dir,
        policy=policy,
    )


_INPUT_ERRORS = (OSError, ValueError, OverflowError, RecursionError, TypeError)


def _failure_for_exception(
    exc: BaseException,
    source_path: str | None,
    policy: EvidencePolicy | Mapping[str, Any] | None,
) -> GuardianReport:
    code = exc.code if isinstance(exc, InputSafetyError) else "CORRUPTED_INPUT"
    try:
        resolved = _coerce_policy(policy)
    except _INPUT_ERRORS:
        resolved = EvidencePolicy(parse_errors=("Policy could not be processed safely.",))
    message = f"Input could not be verified safely: {type(exc).__name__}: {exc}"
    return _corrupted_report(
        safe_source_path(message) or "Input could not be verified safely.",
        source_path=safe_source_path(source_path),
        code=code,
        policy=resolved,
    )


def _guard_data(fn: Any) -> Any:
    @wraps(fn)
    def wrapped(payload: Any, **kwargs: Any) -> GuardianReport:
        source = kwargs.get("source_path")
        policy = kwargs.get("policy")
        try:
            if isinstance(payload, Mapping):
                validate_structure(payload, allow_nonfinite=True)
            report = fn(payload, **kwargs)
            problem = report_content_problem(report.to_dict())
            if problem is None and isinstance(payload, Mapping) and contains_nonfinite(payload):
                if report.verdict != VERDICT_FAILED:
                    problem = "Input contains a non-finite number."
            if problem is not None:
                return _failure_for_exception(InputSafetyError(problem, "NONFINITE_OR_INVALID_DATA"), source, policy)
            return report
        except _INPUT_ERRORS as exc:
            return _failure_for_exception(exc, source, policy)
    return wrapped


@_guard_data
def _verify_report_data(
    payload: Any,
    *,
    source_path: str | None,
    artifacts_dir: str | Path | None,
    policy: EvidencePolicy | Mapping[str, Any] | None,
    csv_findings: tuple[list[Finding], list[Finding]] | None = None,
) -> GuardianReport:
    if not isinstance(payload, Mapping):
        return _corrupted_report(
            f"Expected a top-level JSON object, got {type(payload).__name__}.",
            source_path=source_path,
            code="CORRUPTED_JSON_ROOT",
            policy=_coerce_policy(policy),
        )

    normalized = normalize_input(payload, source_path=source_path)
    check_evidence_limits(normalized)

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
    all_findings.extend(top_level_criteria_findings(payload))
    structural_findings = list(all_findings)
    resolved_policy = _coerce_policy(policy)
    bench_verifications = []
    for bench in normalized.benchmarks:
        bv, b_findings = verify_benchmark(bench, policy=resolved_policy)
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

    csv_adapter_findings: list[Finding] = []
    csv_integrity_findings: list[Finding] = []
    if csv_findings is not None:
        csv_adapter_findings, csv_integrity_findings = csv_findings
        all_findings.extend(csv_adapter_findings)
        all_findings.extend(csv_integrity_findings)

    independent_math_ok = bool(bench_verifications) and all(
        b.independent_ok for b in bench_verifications
    ) and not any(f.category == "failed" for f in csv_adapter_findings)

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

    numerical_findings = [
        f
        for f in all_findings[len(structural_findings):]
        if f not in csv_integrity_findings and f.code != "MISSING_EVIDENCE_TYPE"
    ]

    evidence_cls, cls_findings = classify_evidence(normalized)
    evidence_cls, cls_findings = enforce_evidence_consistency(
        payload, normalized, evidence_cls, cls_findings
    )
    all_findings.extend(cls_findings)

    provenance_checks, prov_findings = verify_provenance(normalized)
    provenance_checks, prov_findings = adapt_physical_provenance(
        payload, normalized, provenance_checks, prov_findings
    )
    provenance_checks, prov_findings = apply_optional_provenance(
        resolved_policy, provenance_checks, prov_findings
    )
    all_findings.extend(prov_findings)
    require_complete_dir = (
        resolved_policy.require_complete_directory_coverage
        if resolved_policy is not None
        else True
    )
    artifact_entries, art_findings = verify_artifacts(
        normalized,
        artifacts_dir=artifacts_dir,
        require_complete_directory_coverage=require_complete_dir,
        require_full_artifacts_scan=bool(
            resolved_policy is not None and resolved_policy.require_full_artifacts_scan
        ),
    )
    artifact_entries, artifact_and_trace, traceability = check_artifact_traceability(
        payload, normalized, resolved_policy, artifact_entries, art_findings, artifacts_dir
    )
    art_findings = artifact_and_trace
    all_findings.extend(art_findings)
    vv_findings = check_engineering_metadata(payload, normalized, resolved_policy)
    all_findings.extend(vv_findings)
    bench_verifications = annotate_benchmarks(payload, normalized, bench_verifications)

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

    auditor_controlled = (
        resolved_policy is not None
        and not resolved_policy.parse_errors
        and bool(bench_verifications)
        and all(
            b.metrics and all(m.acceptance_source == "auditor" for m in b.metrics)
            for b in bench_verifications
        )
    )
    if failed:
        verdict = VERDICT_FAILED
    elif missing or not auditor_controlled or any(
        f.code == "MESH_CONVERGENCE_REVIEW_REQUIRED" for f in human_review
    ):
        verdict = VERDICT_INCOMPLETE
    else:
        verdict = VERDICT_VERIFIED

    assessment = assess(
        policy=resolved_policy,
        benchmarks=bench_verifications,
        artifacts=artifact_entries,
        structural=structural_findings,
        numerical=numerical_findings,
        classification=cls_findings,
        provenance=prov_findings,
        integrity=art_findings + csv_integrity_findings,
        policy_findings=policy_findings,
        extra_completeness=[
            f for f in csv_adapter_findings if f.code == "MISSING_EVIDENCE_TYPE"
        ] + vv_findings,
    )
    report = GuardianReport(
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
        assessment=assessment,
        vv_activity=report_activity(payload, bench_verifications),
        traceability=traceability,
    )
    report = _record_policy(report, resolved_policy)
    if csv_findings is not None:
        return replace(report, input_format="external_csv_v1")
    return report


def _resolve_file_policy(
    policy: EvidencePolicy | Mapping[str, Any] | None,
    policy_path: str | Path | None,
) -> EvidencePolicy | Mapping[str, Any] | None:
    if policy is None and policy_path is not None:
        return load_evidence_policy(policy_path)
    return policy


def _verify_csv_file(
    path: Path,
    *,
    source_path: str,
    artifacts_dir: str | Path | None,
    policy: EvidencePolicy | Mapping[str, Any] | None,
    metadata_path: str | Path | None,
) -> GuardianReport:
    try:
        content = read_regular_file(path, limit=MAX_REPORT_BYTES)
        text = content.decode("utf-8-sig")
    except (OSError, ValueError) as exc:
        return _corrupted_report(
            f"Failed to read CSV report '{source_path}': {exc}",
            source_path=source_path,
            code="CORRUPTED_CSV",
            policy=_coerce_policy(policy),
        )
    try:
        metadata = load_metadata(metadata_path) if metadata_path is not None else None
        payload, adapter_findings = parse_csv_report(
            text, metadata=metadata, policy=_coerce_policy(policy)
        )
    except ExternalInputError as exc:
        return _corrupted_report(
            str(exc),
            source_path=source_path,
            code=exc.code,
            policy=_coerce_policy(policy),
        )
    binding = check_csv_binding(path, content, payload, artifacts_dir)
    return _verify_report_data(
        payload,
        source_path=source_path,
        artifacts_dir=artifacts_dir,
        policy=policy,
        csv_findings=(adapter_findings, binding),
    )


def verify_report_file(
    report_path: str | Path,
    *,
    artifacts_dir: str | Path | None = None,
    policy: EvidencePolicy | Mapping[str, Any] | None = None,
    policy_path: str | Path | None = None,
    metadata_path: str | Path | None = None,
) -> GuardianReport:
    """Read and verify a JSON or CSV report file, returning structured failures for unsafe input."""
    try:
        return _verify_report_file(
            report_path,
            artifacts_dir=artifacts_dir,
            policy=policy,
            policy_path=policy_path,
            metadata_path=metadata_path,
        )
    except _INPUT_ERRORS as exc:
        effective = policy
        if effective is None and policy_path is not None:
            try:
                effective = load_evidence_policy(policy_path)
            except _INPUT_ERRORS:
                effective = EvidencePolicy(parse_errors=("Policy could not be processed safely.",))
        return _failure_for_exception(exc, str(report_path), effective)


def _verify_report_file(
    report_path: str | Path,
    *,
    artifacts_dir: str | Path | None = None,
    policy: EvidencePolicy | Mapping[str, Any] | None = None,
    policy_path: str | Path | None = None,
    metadata_path: str | Path | None = None,
) -> GuardianReport:
    """Read and verify a JSON or CSV report file on disk without modifying any files.

    Files with a .csv extension are read as provider-neutral CSV reports; all other
    files are read as JSON reports. metadata_path supplies an optional companion
    metadata/manifest JSON file for CSV reports.
    """
    path = Path(report_path)
    source_str = str(report_path)
    validate_filesystem_path(report_path)
    try:
        info = path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return _corrupted_report(
            f"Report file not found: {source_str}",
            source_path=source_str,
            code="REPORT_FILE_NOT_FOUND",
            policy=_coerce_policy(_resolve_file_policy(policy, policy_path)),
        )
    if not stat.S_ISREG(info.st_mode):
        return _corrupted_report(
            f"Report file not found or not a regular file: {source_str}",
            source_path=source_str,
            code="REPORT_FILE_NOT_FOUND",
            policy=_coerce_policy(_resolve_file_policy(policy, policy_path)),
        )
    if path.suffix.lower() == ".csv":
        return _verify_csv_file(
            path,
            source_path=source_str,
            artifacts_dir=artifacts_dir,
            policy=_resolve_file_policy(policy, policy_path),
            metadata_path=metadata_path,
        )
    try:
        raw_text = read_regular_file(path, limit=MAX_REPORT_BYTES).decode("utf-8")
        payload = parse_json(raw_text, allow_nonfinite=True)
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        code = exc.code if isinstance(exc, InputSafetyError) else "CORRUPTED_JSON"
        return _corrupted_report(
            f"Failed to parse JSON report '{source_str}': {exc}",
            source_path=source_str,
            code=code,
            policy=_coerce_policy(_resolve_file_policy(policy, policy_path)),
        )
    effective_policy = _resolve_file_policy(policy, policy_path)
    if metadata_path is not None:
        return _corrupted_report(
            "A metadata sidecar (--metadata) is supported only for CSV reports; "
            "JSON reports carry their own metadata.",
            source_path=source_str,
            code="UNSUPPORTED_METADATA_FOR_JSON",
            policy=_coerce_policy(effective_policy),
        )
    return verify_report_data(
        payload,
        source_path=source_str,
        artifacts_dir=artifacts_dir,
        policy=effective_policy,
    )
