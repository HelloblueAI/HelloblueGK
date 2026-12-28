"""Explicit, configurable, provider-neutral required-evidence policy for GK Guardian.

A policy declares what evidence a verification target is expected to include
(evidence types, provenance fields, benchmarks, metrics per benchmark, artifact roles, artifact paths,
and directory-coverage requirements). Guardian core never hardcodes solver- or
provider-specific requirements; callers supply a policy JSON file or object.

Any unrecognized requirement key, custom requirement entry, unknown provenance
field, or unknown evidence type is never silently ignored and never marked
passed: it is recorded as an unverified policy requirement that blocks a
VERIFIED_REQUIRES_HUMAN_REVIEW verdict.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
import hashlib
from pathlib import Path
from typing import Any

from .io_safety import (
    MAX_ARTIFACTS,
    MAX_POLICY_BYTES,
    canonical_relative_path,
    parse_json,
    read_regular_file,
)
from .acceptance import (
    UNVERSIONED_POLICY,
    AcceptanceCriterion,
    canonical_policy_sha256,
    matches_benchmark,
    parse_acceptance_criteria,
)
from .vv_traceability import parse_vv_policy, vv_policy_errors
from .auditor_specs import expected_policy_error, parse_expected_policy
from .models import (
    EVIDENCE_HYBRID,
    EVIDENCE_PHYSICAL,
    EVIDENCE_SIMULATED,
    STATUS_FAIL,
    STATUS_PASS,
    ArtifactAuditEntry,
    EvidenceClassification,
    Finding,
    NormalizedBenchmark,
    NormalizedEvidenceInput,
    ProvenanceCheck,
)

KNOWN_POLICY_KEYS = frozenset(
    {
        "policy_version",
        "name",
        "description",
        "required_evidence_types",
        "required_provenance_fields",
        "required_benchmarks",
        "required_metrics",
        "acceptance_criteria",
        "required_artifact_roles",
        "required_artifact_paths",
        "require_complete_directory_coverage",
        "require_full_artifacts_scan",
        "requirements",
        "optional_provenance_fields",
        "required_vv_activities",
        "require_solver_convergence",
        "max_residual",
        "require_mesh_metadata",
        "require_physical_uncertainty",
        "require_spec_traceability",
        "expected_spec_sha256",
    }
)

KNOWN_EVIDENCE_TYPES = frozenset(
    {
        EVIDENCE_SIMULATED,
        EVIDENCE_PHYSICAL,
        EVIDENCE_HYBRID,
    }
)

PROVENANCE_FIELD_ALIASES: dict[str, str] = {
    "commit_sha": "git.commit_sha",
    "git.commit_sha": "git.commit_sha",
    "ci_run_url": "ci.run_url",
    "ci.run_url": "ci.run_url",
    "timestamp": "timestamp",
    "generated_at_utc": "timestamp",
    "host_environment": "environment.host",
    "environment.host": "environment.host",
    "solver_version": "environment.solver",
    "environment.solver": "environment.solver",
}


@dataclass(frozen=True)
class ArtifactRoleRequirement:
    """One required artifact role, optionally scoped to a specific benchmark."""

    role: str
    benchmark: str | None = None


@dataclass(frozen=True)
class UnknownPolicyRequirement:
    """A policy requirement that Guardian does not know how to verify."""

    key: str
    reason: str
    raw_value: Any = None


@dataclass(frozen=True)
class EvidencePolicy:
    """Provider-neutral required-evidence policy."""

    policy_version: str | None = None
    name: str | None = None
    description: str | None = None
    required_evidence_types: tuple[str, ...] = ()
    required_provenance_fields: tuple[str, ...] = ()
    required_benchmarks: tuple[str, ...] = ()
    required_artifact_roles: tuple[ArtifactRoleRequirement, ...] = ()
    required_artifact_paths: tuple[str, ...] = ()
    require_complete_directory_coverage: bool = True
    unknown_requirements: tuple[UnknownPolicyRequirement, ...] = field(default_factory=tuple)
    parse_errors: tuple[str, ...] = field(default_factory=tuple)
    source_path: str | None = None
    optional_provenance_fields: tuple[str, ...] = ()
    required_metrics: tuple[tuple[str, tuple[str, ...]], ...] = ()
    acceptance_criteria: tuple[AcceptanceCriterion, ...] = ()
    policy_sha256: str | None = None
    require_full_artifacts_scan: bool = False
    required_vv_activities: tuple[str, ...] = ()
    require_solver_convergence: bool = False
    require_mesh_metadata: bool = False
    require_physical_uncertainty: bool = False
    require_spec_traceability: bool = False
    expected_spec_sha256: Any = None
    max_residual: float | None = None


def _normalize_policy_rel_path(raw: str) -> str | None:
    return canonical_relative_path(raw)


def _parse_optional_str(
    data: Mapping[str, Any],
    key: str,
    errors: list[str],
) -> str | None:
    if key not in data or data[key] is None:
        return None
    val = data[key]
    if isinstance(val, str) and val.strip():
        return val.strip()
    errors.append(f"Policy field '{key}' must be a non-empty string, got {type(val).__name__}.")
    return None


def _parse_string_list(
    data: Mapping[str, Any],
    key: str,
    errors: list[str],
) -> list[str]:
    if key not in data or data[key] is None:
        return []
    raw = data[key]
    if not isinstance(raw, list):
        errors.append(f"Policy field '{key}' must be a list of strings, got {type(raw).__name__}.")
        return []
    out: list[str] = []
    for idx, item in enumerate(raw):
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        else:
            errors.append(
                f"Policy field '{key}[{idx}]' must be a non-empty string, got {item!r}."
            )
    return out


def _parse_required_roles(
    raw: Any,
    errors: list[str],
    unknown: list[UnknownPolicyRequirement],
) -> list[ArtifactRoleRequirement]:
    if raw is None:
        return []
    out: list[ArtifactRoleRequirement] = []
    if isinstance(raw, list):
        for idx, item in enumerate(raw):
            if isinstance(item, str) and item.strip():
                out.append(ArtifactRoleRequirement(role=item.strip()))
            elif isinstance(item, Mapping):
                role_val = item.get("role")
                bench_val = item.get("benchmark")
                extra_keys = sorted(set(item.keys()) - {"role", "benchmark"})
                if extra_keys:
                    unknown.append(
                        UnknownPolicyRequirement(
                            key=f"required_artifact_roles[{idx}]",
                            reason=(
                                "Unrecognized constraint keys on artifact role requirement: "
                                + ", ".join(extra_keys)
                            ),
                            raw_value=dict(item),
                        )
                    )
                if not isinstance(role_val, str) or not role_val.strip():
                    errors.append(
                        f"Policy field 'required_artifact_roles[{idx}].role' must be a non-empty string."
                    )
                    continue
                if bench_val is not None and (not isinstance(bench_val, str) or not bench_val.strip()):
                    errors.append(
                        f"Policy field 'required_artifact_roles[{idx}].benchmark' must be a non-empty string."
                    )
                    continue
                out.append(
                    ArtifactRoleRequirement(
                        role=role_val.strip(),
                        benchmark=bench_val.strip() if isinstance(bench_val, str) else None,
                    )
                )
            else:
                errors.append(
                    f"Policy field 'required_artifact_roles[{idx}]' must be a string or object, "
                    f"got {type(item).__name__}."
                )
        return out

    if isinstance(raw, Mapping):
        for bench_key, roles_val in raw.items():
            if not isinstance(bench_key, str) or not bench_key.strip():
                errors.append("Policy field 'required_artifact_roles' mapping keys must be non-empty strings.")
                continue
            if not isinstance(roles_val, list):
                errors.append(
                    f"Policy field 'required_artifact_roles.{bench_key}' must be a list of role strings."
                )
                continue
            for idx, role_item in enumerate(roles_val):
                if isinstance(role_item, str) and role_item.strip():
                    out.append(
                        ArtifactRoleRequirement(
                            role=role_item.strip(),
                            benchmark=bench_key.strip(),
                        )
                    )
                else:
                    errors.append(
                        f"Policy field 'required_artifact_roles.{bench_key}[{idx}]' must be a non-empty string."
                    )
        return out

    errors.append(
        "Policy field 'required_artifact_roles' must be a list or benchmark-to-roles mapping, "
        f"got {type(raw).__name__}."
    )
    return out


def _parse_metric_names(
    bench: str,
    raw: Any,
    errors: list[str],
) -> tuple[str, ...]:
    label = f"required_metrics.{bench}"
    if not isinstance(raw, list) or not raw:
        errors.append(
            f"Policy field '{label}' must be a non-empty list of metric name strings."
        )
        return ()
    metrics: list[str] = []
    for idx, item in enumerate(raw):
        if isinstance(item, str) and item.strip():
            name = item.strip()
            if name not in metrics:
                metrics.append(name)
        else:
            errors.append(
                f"Policy field '{label}[{idx}]' must be a non-empty string, got {item!r}."
            )
    return tuple(metrics)


def _parse_required_metrics(
    data: Mapping[str, Any],
    errors: list[str],
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Parse optional benchmark-to-metric requirements without ignoring malformed entries."""
    if "required_metrics" not in data:
        return ()
    raw = data["required_metrics"]
    if not isinstance(raw, Mapping):
        errors.append(
            "Policy field 'required_metrics' must be a mapping from benchmark names "
            f"to lists of metric names, got {type(raw).__name__}."
        )
        return ()
    out: dict[str, tuple[str, ...]] = {}
    for bench_key, metrics_val in raw.items():
        if not isinstance(bench_key, str) or not bench_key.strip():
            errors.append(
                "Policy field 'required_metrics' mapping keys must be non-empty strings."
            )
            continue
        bench = bench_key.strip()
        if bench in out:
            errors.append(
                f"Policy field 'required_metrics' repeats benchmark '{bench}'."
            )
            continue
        out[bench] = _parse_metric_names(bench, metrics_val, errors)
    return tuple(out.items())


def _parse_custom_requirements(
    raw: Any,
    errors: list[str],
    unknown: list[UnknownPolicyRequirement],
) -> None:
    if raw is None:
        return
    if not isinstance(raw, list):
        errors.append(
            f"Policy field 'requirements' must be a list of requirement objects, got {type(raw).__name__}."
        )
        return
    for idx, item in enumerate(raw):
        if isinstance(item, Mapping):
            kind = item.get("kind") or item.get("type") or item.get("id") or f"requirements[{idx}]"
            unknown.append(
                UnknownPolicyRequirement(
                    key=f"requirements[{idx}]({kind})",
                    reason=(
                        f"Custom/unknown policy requirement '{kind}' is not implemented by "
                        "Guardian core and remains unverified."
                    ),
                    raw_value=dict(item),
                )
            )
        elif isinstance(item, str) and item.strip():
            unknown.append(
                UnknownPolicyRequirement(
                    key=f"requirements[{idx}]({item.strip()})",
                    reason=(
                        f"Custom/unknown policy requirement '{item.strip()}' is not implemented by "
                        "Guardian core and remains unverified."
                    ),
                    raw_value=item.strip(),
                )
            )
        else:
            errors.append(
                f"Policy field 'requirements[{idx}]' must be an object or non-empty string, "
                f"got {type(item).__name__}."
            )


def parse_evidence_policy(
    data: Any,
    *,
    source_path: str | None = None,
) -> EvidencePolicy:
    """Parse an in-memory JSON object into an EvidencePolicy without silently ignoring unknown keys."""
    if not isinstance(data, Mapping):
        return EvidencePolicy(
            parse_errors=(
                f"Expected policy JSON root to be an object, got {type(data).__name__}.",
            ),
            source_path=source_path,
        )

    errors: list[str] = []
    unknown: list[UnknownPolicyRequirement] = []

    for key in sorted(data.keys()):
        if key not in KNOWN_POLICY_KEYS:
            unknown.append(
                UnknownPolicyRequirement(
                    key=str(key),
                    reason=(
                        f"Unrecognized policy requirement key '{key}' is not supported by "
                        "Guardian core and remains unverified."
                    ),
                    raw_value=data[key],
                )
            )

    policy_version = _parse_policy_version(data, errors)
    name = _parse_optional_str(data, "name", errors)
    description = _parse_optional_str(data, "description", errors)

    raw_evidence_types = _parse_string_list(data, "required_evidence_types", errors)
    known_evidence_types: list[str] = []
    for ev_type in raw_evidence_types:
        lowered = ev_type.lower()
        if lowered in KNOWN_EVIDENCE_TYPES:
            known_evidence_types.append(lowered)
        else:
            unknown.append(
                UnknownPolicyRequirement(
                    key=f"required_evidence_types.{ev_type}",
                    reason=(
                        f"Unrecognized required evidence type '{ev_type}' cannot be verified "
                        "by Guardian core and remains unverified."
                    ),
                    raw_value=ev_type,
                )
            )

    raw_prov_fields = _parse_string_list(data, "required_provenance_fields", errors)
    canonical_prov_fields: list[str] = []
    for field_name in raw_prov_fields:
        canonical = PROVENANCE_FIELD_ALIASES.get(field_name)
        if canonical is not None:
            if canonical not in canonical_prov_fields:
                canonical_prov_fields.append(canonical)
        else:
            unknown.append(
                UnknownPolicyRequirement(
                    key=f"required_provenance_fields.{field_name}",
                    reason=(
                        f"Unrecognized provenance requirement '{field_name}' cannot be verified "
                        "by Guardian core and remains unverified."
                    ),
                    raw_value=field_name,
                )
            )

    required_benchmarks = _parse_string_list(data, "required_benchmarks", errors)
    required_metrics = _parse_required_metrics(data, errors)
    acceptance_criteria = parse_acceptance_criteria(data, required_metrics, errors)
    policy_sha256 = None
    try:
        policy_sha256 = canonical_policy_sha256(data)
    except (TypeError, ValueError, RecursionError) as exc:
        errors.append(f"Policy cannot be represented as canonical JSON: {exc}.")
    required_roles = _parse_required_roles(data.get("required_artifact_roles"), errors, unknown)

    normalized_paths = _parse_policy_artifact_paths(data, errors)
    full_scan = _parse_full_scan(data, errors)
    vv_options = parse_vv_policy(data, errors)
    vv_options.update(parse_expected_policy(data, errors))

    dir_cov_raw = data.get("require_complete_directory_coverage", True)
    if not isinstance(dir_cov_raw, bool):
        errors.append(
            "Policy field 'require_complete_directory_coverage' must be a boolean, "
            f"got {type(dir_cov_raw).__name__}."
        )
        require_dir_cov = True
    else:
        require_dir_cov = dir_cov_raw

    _parse_custom_requirements(data.get("requirements"), errors, unknown)
    optional_provenance = _parse_optional_provenance(
        data, canonical_prov_fields, errors, unknown
    )

    return EvidencePolicy(
        policy_version=policy_version,
        name=name,
        description=description,
        required_evidence_types=tuple(known_evidence_types),
        required_provenance_fields=tuple(canonical_prov_fields),
        required_benchmarks=tuple(required_benchmarks),
        required_artifact_roles=tuple(required_roles),
        required_artifact_paths=tuple(normalized_paths),
        require_complete_directory_coverage=require_dir_cov,
        require_full_artifacts_scan=full_scan,
        unknown_requirements=tuple(unknown),
        parse_errors=tuple(errors),
        source_path=source_path,
        optional_provenance_fields=tuple(optional_provenance),
        required_metrics=required_metrics,
        acceptance_criteria=acceptance_criteria,
        policy_sha256=policy_sha256,
        **vv_options,
    )


def _parse_policy_artifact_paths(data: Mapping[str, Any], errors: list[str]) -> list[str]:
    raw = data.get("required_artifact_paths")
    if raw is None:
        return []
    if not isinstance(raw, list):
        errors.append(
            "Policy field 'required_artifact_paths' must be a list of strings, "
            f"got {type(raw).__name__}."
        )
        return []
    if len(raw) > MAX_ARTIFACTS:
        errors.append(
            f"Policy field 'required_artifact_paths' exceeds the limit of {MAX_ARTIFACTS} paths."
        )
        return []
    paths: list[str] = []
    seen: set[str] = set()
    for item in raw:
        norm = _normalize_policy_rel_path(item) if isinstance(item, str) else None
        if norm is None:
            errors.append(
                "Policy field 'required_artifact_paths' contains unsafe or non-canonical "
                f"relative path {item!r}."
            )
        elif norm in seen:
            errors.append(
                f"Policy field 'required_artifact_paths' repeats artifact path '{norm}'."
            )
        else:
            seen.add(norm)
            paths.append(norm)
    return paths


def _parse_full_scan(data: Mapping[str, Any], errors: list[str]) -> bool:
    if "require_full_artifacts_scan" not in data:
        return False
    value = data["require_full_artifacts_scan"]
    if not isinstance(value, bool):
        errors.append(
            "Policy field 'require_full_artifacts_scan' must be a boolean, "
            f"got {type(value).__name__}."
        )
        return False
    if value and data.get("require_complete_directory_coverage", True) is False:
        errors.append(
            "Policy field 'require_full_artifacts_scan' cannot be enabled when "
            "'require_complete_directory_coverage' is false."
        )
    return value


def directory_policy_errors(policy: EvidencePolicy) -> list[str]:
    """Validate directory-scan flags, including directly constructed policy objects."""
    errors: list[str] = []
    for name in ("require_full_artifacts_scan", "require_complete_directory_coverage"):
        value = getattr(policy, name)
        if not isinstance(value, bool):
            errors.append(
                f"Policy field '{name}' must be a boolean, got {type(value).__name__}."
            )
    errors.extend(vv_policy_errors(policy))
    if policy.expected_spec_sha256 is not None:
        expected_error = expected_policy_error(policy.expected_spec_sha256)
        if expected_error:
            errors.append(expected_error)
    if policy.require_full_artifacts_scan is True and policy.require_complete_directory_coverage is False:
        errors.append(
            "Policy field 'require_full_artifacts_scan' cannot be enabled when "
            "'require_complete_directory_coverage' is false."
        )
    return errors


def _parse_policy_version(data: Mapping[str, Any], errors: list[str]) -> str | None:
    if "policy_version" not in data:
        return UNVERSIONED_POLICY
    value = data["policy_version"]
    if isinstance(value, str) and value.strip():
        return value
    errors.append(
        "Policy field 'policy_version' must be a non-empty string, "
        f"got {value!r}."
    )
    return None


def _parse_optional_provenance(
    data: Mapping[str, Any],
    required: list[str],
    errors: list[str],
    unknown: list[UnknownPolicyRequirement],
) -> list[str]:
    """Parse provenance fields the auditor explicitly declares unnecessary (for example, offline runs)."""
    optional: list[str] = []
    for field_name in _parse_string_list(data, "optional_provenance_fields", errors):
        canonical = PROVENANCE_FIELD_ALIASES.get(field_name)
        if canonical is None:
            unknown.append(
                UnknownPolicyRequirement(
                    key=f"optional_provenance_fields.{field_name}",
                    reason=(
                        f"Unrecognized optional provenance field '{field_name}' cannot be "
                        "verified by Guardian core and remains unverified."
                    ),
                    raw_value=field_name,
                )
            )
        elif canonical in required:
            errors.append(
                f"Policy field '{canonical}' cannot be both required and optional."
            )
        elif canonical not in optional:
            optional.append(canonical)
    return optional


def load_evidence_policy(policy_path: str | Path) -> EvidencePolicy:
    """Load and parse a required-evidence policy JSON file without mutating it."""
    path = Path(policy_path)
    source_str = str(policy_path)
    duplicates: dict[int, tuple[dict[str, Any], list[str]]] = {}

    def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result = dict(pairs)
        if len(result) != len(pairs):
            seen: set[str] = set()
            repeated: list[str] = []
            for key, _ in pairs:
                if key in seen and key not in repeated:
                    repeated.append(key)
                seen.add(key)
            duplicates[id(result)] = (result, repeated)
        return result

    digest: str | None = None
    try:
        content = read_regular_file(path, limit=MAX_POLICY_BYTES)
        digest = hashlib.sha256(content).hexdigest()
        payload = parse_json(
            content.decode("utf-8"),
            object_hook=_object,
            allow_nonfinite=True,
            max_bytes=MAX_POLICY_BYTES,
        )
    except FileNotFoundError:
        return EvidencePolicy(
            parse_errors=(f"Policy file not found: {source_str}",),
            source_path=source_str,
        )
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        return EvidencePolicy(
            parse_errors=(f"Failed to parse policy JSON '{source_str}': {exc}",),
            source_path=source_str,
            policy_sha256=digest,
        )
    policy = replace(
        parse_evidence_policy(payload, source_path=source_str),
        policy_sha256=digest,
    )
    errors = _duplicate_policy_errors(payload, duplicates)
    if errors:
        return replace(policy, parse_errors=policy.parse_errors + tuple(errors))
    return policy


def _duplicate_policy_errors(
    payload: Any,
    duplicates: dict[int, tuple[dict[str, Any], list[str]]],
) -> list[str]:
    errors: list[str] = []
    if isinstance(payload, dict):
        if "required_metrics" in duplicates.get(id(payload), ({}, []))[1]:
            errors.append("Policy field 'required_metrics' is declared more than once.")
        metrics = payload.get("required_metrics")
        if isinstance(metrics, dict):
            for key in duplicates.get(id(metrics), ({}, []))[1]:
                errors.append(f"Policy field 'required_metrics' repeats benchmark '{key}'.")
    for obj, repeated in duplicates.values():
        for key in repeated:
            errors.append(
                f"Policy JSON contains duplicate key {key!r}; every policy key must "
                "be unique within its object."
            )
    return errors


def _evaluate_policy_evidence_types(
    policy: EvidencePolicy,
    evidence_cls: EvidenceClassification,
    findings: list[Finding],
) -> None:
    if not policy.required_evidence_types:
        return
    allowed = ", ".join(policy.required_evidence_types)
    if evidence_cls.classification in policy.required_evidence_types:
        findings.append(
            Finding(
                code="POLICY_EVIDENCE_TYPE_SATISFIED",
                category="passed",
                subject="policy.evidence_type",
                message=(
                    f"Evidence classification '{evidence_cls.classification}' satisfies "
                    f"policy required_evidence_types ({allowed})."
                ),
            )
        )
    elif evidence_cls.classification == "unknown":
        findings.append(
            Finding(
                code="MISSING_REQUIRED_EVIDENCE_TYPE",
                category="missing",
                subject="policy.evidence_type",
                message=(
                    f"Policy requires evidence type in ({allowed}), but report evidence "
                    "classification is 'unknown'."
                ),
            )
        )
    else:
        findings.append(
            Finding(
                code="POLICY_EVIDENCE_TYPE_MISMATCH",
                category="failed",
                subject="policy.evidence_type",
                message=(
                    f"Policy requires evidence type in ({allowed}), but report is classified "
                    f"as '{evidence_cls.classification}'."
                ),
            )
        )


def _evaluate_policy_provenance(
    policy: EvidencePolicy,
    provenance: list[ProvenanceCheck],
    findings: list[Finding],
) -> None:
    if not policy.required_provenance_fields:
        return
    prov_by_field = {check.field: check for check in provenance}
    for req_field in policy.required_provenance_fields:
        check = prov_by_field.get(req_field)
        subject = f"policy.provenance.{req_field}"
        if check is not None and check.status == STATUS_PASS:
            findings.append(
                Finding(
                    code="POLICY_PROVENANCE_SATISFIED",
                    category="passed",
                    subject=subject,
                    message=f"Required provenance field '{req_field}' is present and verified.",
                )
            )
        elif check is not None and check.status == STATUS_FAIL:
            findings.append(
                Finding(
                    code="POLICY_PROVENANCE_FAILED",
                    category="failed",
                    subject=subject,
                    message=f"Required provenance field '{req_field}' failed verification: {check.message}",
                )
            )
        else:
            findings.append(
                Finding(
                    code="MISSING_REQUIRED_PROVENANCE",
                    category="missing",
                    subject=subject,
                    message=f"Required provenance field '{req_field}' is missing or unverified.",
                )
            )


def _evaluate_policy_benchmarks(
    policy: EvidencePolicy,
    data: NormalizedEvidenceInput,
    findings: list[Finding],
) -> None:
    if not policy.required_benchmarks:
        return
    present_names: set[str] = set()
    for bench in data.benchmarks:
        present_names.add(bench.name)
        raw_bench = bench.raw.get("benchmark")
        if isinstance(raw_bench, str) and raw_bench.strip():
            present_names.add(raw_bench.strip())

    for req_bench in policy.required_benchmarks:
        subject = f"policy.benchmark.{req_bench}"
        if req_bench in present_names:
            findings.append(
                Finding(
                    code="POLICY_BENCHMARK_PRESENT",
                    category="passed",
                    subject=subject,
                    message=f"Required benchmark '{req_bench}' is present in the report.",
                )
            )
        else:
            findings.append(
                Finding(
                    code="MISSING_REQUIRED_BENCHMARK",
                    category="missing",
                    subject=subject,
                    message=(
                        f"Required benchmark '{req_bench}' is completely omitted from the report."
                    ),
                )
            )


def _matches_policy_benchmark(bench: NormalizedBenchmark, name: str) -> bool:
    if bench.name == name:
        return True
    raw_bench = bench.raw.get("benchmark")
    return isinstance(raw_bench, str) and bool(raw_bench.strip()) and raw_bench.strip() == name


def _has_measured_metric(bench: NormalizedBenchmark, metric: str) -> bool:
    if metric in bench.measured and bench.measured[metric] is not None:
        return True
    errors = bench.raw.get("error")
    return isinstance(errors, Mapping) and metric in errors and errors[metric] is not None


def _evaluate_policy_metrics(
    policy: EvidencePolicy,
    data: NormalizedEvidenceInput,
    findings: list[Finding],
) -> None:
    for req_bench, metrics in policy.required_metrics:
        matches = [
            bench for bench in data.benchmarks
            if _matches_policy_benchmark(bench, req_bench)
        ]
        if not matches:
            if req_bench not in policy.required_benchmarks:
                findings.append(
                    Finding(
                        code="MISSING_REQUIRED_BENCHMARK",
                        category="missing",
                        subject=f"policy.benchmark.{req_bench}",
                        message=(
                            f"Required benchmark '{req_bench}' is completely omitted from the report."
                        ),
                    )
                )
            continue
        for metric in metrics:
            subject = f"policy.metric.{req_bench}.{metric}"
            if all(_has_measured_metric(bench, metric) for bench in matches):
                findings.append(
                    Finding(
                        code="POLICY_METRIC_PRESENT",
                        category="passed",
                        subject=subject,
                        message=(
                            f"Required metric '{metric}' is present in benchmark '{req_bench}'."
                        ),
                    )
                )
            else:
                findings.append(
                    Finding(
                        code="MISSING_REQUIRED_METRIC",
                        category="missing",
                        subject=subject,
                        message=(
                            f"Required metric '{metric}' has no measured value in benchmark "
                            f"'{req_bench}'."
                        ),
                    )
                )


def _evaluate_acceptance_coverage(
    policy: EvidencePolicy,
    data: NormalizedEvidenceInput,
    findings: list[Finding],
) -> None:
    """Require every auditor criterion to correspond to submitted measured evidence."""
    for criterion in policy.acceptance_criteria:
        matches = [
            bench for bench in data.benchmarks
            if matches_benchmark(bench, criterion.benchmark)
        ]
        subject = f"policy.acceptance_criteria.{criterion.benchmark}.{criterion.metric}"
        present = bool(matches) and all(
            _criterion_present(bench, criterion.metric) for bench in matches
        )
        if not present:
            findings.append(
                Finding(
                    code="MISSING_ACCEPTANCE_METRIC",
                    category="missing",
                    subject=subject,
                    message=(
                        f"Auditor acceptance criterion for '{criterion.benchmark}."
                        f"{criterion.metric}' has no corresponding measured value."
                    ),
                )
            )
    for bench in data.benchmarks:
        names = {
            c.benchmark for c in policy.acceptance_criteria
            if matches_benchmark(bench, c.benchmark)
        }
        if len(names) > 1:
            findings.append(
                Finding(
                    code="CONTRADICTORY_ACCEPTANCE_CRITERIA",
                    category="failed",
                    subject=bench.name,
                    message=(
                        f"Benchmark '{bench.name}' matches multiple auditor benchmark "
                        f"criteria: {', '.join(sorted(names))}."
                    ),
                )
            )


def _criterion_present(bench: NormalizedBenchmark, metric: str) -> bool:
    if _has_measured_metric(bench, metric):
        return True
    error_key = f"{metric}_error"
    return (
        metric not in bench.measured
        and metric not in bench.analytical
        and _has_measured_metric(bench, error_key)
        and (metric in bench.relative_error or metric in bench.tolerance)
    )


def _evaluate_policy_artifact_roles(
    policy: EvidencePolicy,
    artifacts: list[ArtifactAuditEntry],
    findings: list[Finding],
) -> None:
    for req in policy.required_artifact_roles:
        matches = [
            entry
            for entry in artifacts
            if entry.role == req.role
            and (
                req.benchmark is None
                or entry.benchmark == req.benchmark
                or req.benchmark in entry.benchmarks
            )
        ]
        label = f"{req.benchmark}.{req.role}" if req.benchmark else req.role
        subject = f"policy.artifact_role.{label}"
        if any(entry.status == STATUS_PASS for entry in matches):
            findings.append(
                Finding(
                    code="POLICY_ARTIFACT_ROLE_VERIFIED",
                    category="passed",
                    subject=subject,
                    message=f"Required artifact role '{label}' is present and SHA-256 verified.",
                )
            )
        elif any(entry.status == STATUS_FAIL for entry in matches):
            findings.append(
                Finding(
                    code="REQUIRED_ARTIFACT_ROLE_FAILED",
                    category="failed",
                    subject=subject,
                    message=(
                        f"Required artifact role '{label}' failed integrity verification."
                    ),
                )
            )
        else:
            findings.append(
                Finding(
                    code="MISSING_REQUIRED_ARTIFACT_ROLE",
                    category="missing",
                    subject=subject,
                    message=(
                        f"Required artifact role '{label}' is missing or unverified "
                        "(omitted from manifest and/or not verified on disk)."
                    ),
                )
            )


def _evaluate_policy_artifact_paths(
    policy: EvidencePolicy,
    artifacts: list[ArtifactAuditEntry],
    findings: list[Finding],
) -> None:
    for req_path in policy.required_artifact_paths:
        matches = [
            entry
            for entry in artifacts
            if _normalize_policy_rel_path(entry.path) == req_path
        ]
        subject = f"policy.artifact_path.{req_path}"
        if any(entry.status == STATUS_PASS for entry in matches):
            findings.append(
                Finding(
                    code="POLICY_ARTIFACT_PATH_VERIFIED",
                    category="passed",
                    subject=subject,
                    message=f"Required artifact path '{req_path}' is present and SHA-256 verified.",
                )
            )
        elif any(entry.status == STATUS_FAIL for entry in matches):
            findings.append(
                Finding(
                    code="REQUIRED_ARTIFACT_PATH_FAILED",
                    category="failed",
                    subject=subject,
                    message=(
                        f"Required artifact path '{req_path}' failed integrity verification."
                    ),
                )
            )
        else:
            findings.append(
                Finding(
                    code="MISSING_REQUIRED_ARTIFACT_PATH",
                    category="missing",
                    subject=subject,
                    message=(
                        f"Required artifact path '{req_path}' is missing or unverified "
                        "(omitted from manifest and/or not verified on disk)."
                    ),
                )
            )


def evaluate_evidence_policy(
    policy: EvidencePolicy | None,
    *,
    data: NormalizedEvidenceInput,
    evidence_cls: EvidenceClassification,
    provenance: list[ProvenanceCheck],
    artifacts: list[ArtifactAuditEntry],
) -> list[Finding]:
    """Evaluate a required-evidence policy against normalized report data and audit results."""
    if policy is None:
        return [
            Finding(
                code="NO_REQUIRED_EVIDENCE_POLICY",
                category="human_review",
                subject="policy",
                message=(
                    "No explicit required-evidence policy was supplied; Guardian audited only "
                    "what the report declared and cannot prove omitted evidence was not required."
                ),
            )
        ]

    findings: list[Finding] = []
    for err in policy.parse_errors:
        findings.append(
            Finding(
                code="INVALID_POLICY",
                category="failed",
                subject="policy",
                message=err,
            )
        )

    for unk in policy.unknown_requirements:
        subject = f"policy.{unk.key}"
        findings.append(
            Finding(
                code="UNVERIFIED_POLICY_REQUIREMENT",
                category="missing",
                subject=subject,
                message=unk.reason,
            )
        )
        findings.append(
            Finding(
                code="HUMAN_REVIEW_UNVERIFIED_POLICY_REQUIREMENT",
                category="human_review",
                subject=subject,
                message=(
                    f"Human review required: policy requirement '{unk.key}' is unknown to "
                    "Guardian core and was left unverified."
                ),
            )
        )

    _evaluate_policy_evidence_types(policy, evidence_cls, findings)
    _evaluate_policy_provenance(policy, provenance, findings)
    _evaluate_policy_benchmarks(policy, data, findings)
    _evaluate_policy_metrics(policy, data, findings)
    _evaluate_acceptance_coverage(policy, data, findings)
    _evaluate_policy_artifact_roles(policy, artifacts, findings)
    _evaluate_policy_artifact_paths(policy, artifacts, findings)
    return findings
