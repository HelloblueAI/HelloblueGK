"""Required artifact content, artifact-to-benchmark bindings, and specification traceability."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
import hashlib
from pathlib import Path
import re
from typing import Any

from .evidence_consistency import dedupe
from .io_safety import (
    MAX_REPORT_BYTES,
    InputSafetyError,
    canonical_relative_path,
    open_regular_file,
    parse_json,
    validate_filesystem_path,
)
from .spec_declarations import (
    Declaration,
    collect,
    conflicts,
    local_declarations,
    manifest_declarations,
    report_declarations,
)
from .models import (
    STATUS_FAIL,
    STATUS_PASS,
    ArtifactAuditEntry,
    Finding,
    NormalizedBenchmark,
    NormalizedEvidenceInput,
)

TRACE_IDS = ("case_id", "revision", "load_case_id")
TRACE_FIELDS = frozenset(TRACE_IDS + ("spec_artifact", "spec_sha256"))
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
_SHA256 = re.compile(r"[0-9a-fA-F]{64}")


def _f(code: str, category: str, subject: str, message: str) -> Finding:
    return Finding(code=code, category=category, subject=subject, message=message)


def is_specification_role(role: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", "_", role.strip().lower()).strip("_")
    parts = set(normalized.split("_"))
    return bool(parts & {"spec", "specs", "specification", "specifications"})


def manifest_path(item: Mapping[str, Any]) -> str:
    value = item.get("path")
    if value is None:
        value = item.get("relative_path")
    return str(value)


def benchmark_names(bench: NormalizedBenchmark) -> set[str]:
    names = {bench.name}
    alias = bench.raw.get("benchmark")
    if isinstance(alias, str) and alias.strip():
        names.add(alias.strip())
    return names


def declared_bindings(item: Mapping[str, Any]) -> tuple[bool, list[str], bool]:
    """Return whether a binding is declared, its benchmark names, and whether its shape is valid."""
    declared = "benchmark" in item or "benchmarks" in item
    names: list[str] = []
    valid = True
    if "benchmark" in item:
        value = item["benchmark"]
        if isinstance(value, str) and value.strip():
            names.append(value)
        else:
            valid = False
    if "benchmarks" in item:
        values = item["benchmarks"]
        if isinstance(values, list) and values:
            for value in values:
                if isinstance(value, str) and value.strip():
                    names.append(value)
                else:
                    valid = False
        else:
            valid = False
    return declared, list(dict.fromkeys(names)), valid


def _binding_problem(item: Mapping[str, Any], known: set[str]) -> str | None:
    declared, names, valid = declared_bindings(item)
    if not declared:
        return None
    if not valid:
        return (
            "Artifact binding must declare a non-empty 'benchmark' string and/or "
            "a non-empty 'benchmarks' list of benchmark names."
        )
    unknown = [name for name in names if name not in known]
    if unknown:
        return (
            "Artifact is bound to benchmark(s) not present in the report: "
            + ", ".join(repr(name) for name in unknown) + "."
        )
    return None


def _trace_locations(
    payload: Mapping[str, Any], data: NormalizedEvidenceInput
) -> list[tuple[str, Mapping[str, Any], NormalizedBenchmark | None]]:
    locations: list[tuple[str, Mapping[str, Any], NormalizedBenchmark | None]] = [
        ("traceability", payload, None)
    ]
    for bench in data.benchmarks:
        if data.input_format == "single_benchmark_report":
            locations.append((f"{bench.name}.details.traceability", bench.details, bench))
            continue
        locations.append((f"{bench.name}.traceability", bench.raw, bench))
        locations.append((f"{bench.name}.details.traceability", bench.details, bench))
    return locations


def _all_declarations(
    payload: Mapping[str, Any], data: NormalizedEvidenceInput
) -> list[Declaration]:
    out = report_declarations(payload)
    for bench in data.benchmarks:
        out.extend(local_declarations(data, bench))
    return out


def _linked_paths(payload: Mapping[str, Any], data: NormalizedEvidenceInput) -> set[str]:
    return {
        item.value
        for item in _all_declarations(payload, data)
        if item.key == "spec_artifact" and isinstance(item.value, str)
    }


def _required_artifact(
    item: Mapping[str, Any], policy: Any, linked: set[str]
) -> bool:
    path = manifest_path(item)
    role = str(item.get("role") or "artifact")
    if is_specification_role(role) or path in linked:
        return True
    if policy is None:
        return False
    if path in policy.required_artifact_paths:
        return True
    return any(req.role == role for req in policy.required_artifact_roles)


def _is_empty(item: Mapping[str, Any], entries: list[ArtifactAuditEntry]) -> bool:
    path = manifest_path(item)
    matching = [e for e in entries if e.path == path]
    if any(e.actual_sha256 == EMPTY_SHA256 for e in matching):
        return True
    size = item.get("size_bytes")
    return not isinstance(size, bool) and isinstance(size, int) and size == 0


def _mark_failed(
    entries: list[ArtifactAuditEntry], path: str, message: str
) -> None:
    for idx, entry in enumerate(entries):
        if entry.path == path:
            entries[idx] = replace(entry, status=STATUS_FAIL, message=message)


def _attach_plural(entries: list[ArtifactAuditEntry], item: Mapping[str, Any]) -> None:
    declared, names, valid = declared_bindings(item)
    if not declared or not valid or "benchmarks" not in item:
        return
    path = manifest_path(item)
    for idx, entry in enumerate(entries):
        if entry.path == path:
            primary = entry.benchmark
            if "benchmark" not in item:
                primary = names[0]
            entries[idx] = replace(entry, benchmark=primary, benchmarks=list(names))


def enforce_artifact_requirements(
    payload: Mapping[str, Any],
    data: NormalizedEvidenceInput,
    policy: Any,
    entries: list[ArtifactAuditEntry],
    findings: list[Finding],
) -> tuple[list[ArtifactAuditEntry], list[Finding]]:
    """Reject empty required artifacts and manifest bindings to absent benchmarks."""
    updated = list(entries)
    added: list[Finding] = []
    known: set[str] = set()
    for bench in data.benchmarks:
        known.update(benchmark_names(bench))
    linked = _linked_paths(payload, data)
    rejected: set[str] = set()
    for idx, item in enumerate(data.artifacts):
        path = manifest_path(item)
        subject = f"artifacts[{idx}]"
        _attach_plural(updated, item)
        problem = _binding_problem(item, known)
        if problem:
            added.append(_f("ARTIFACT_BENCHMARK_MISMATCH", "failed", subject, f"'{path}': {problem}"))
            _mark_failed(updated, path, problem)
            rejected.add(path)
        if _required_artifact(item, policy, linked) and _is_empty(item, updated):
            message = f"Required artifact '{path}' is empty (0 bytes) and cannot provide evidence."
            added.append(_f("EMPTY_REQUIRED_ARTIFACT", "failed", subject, message))
            _mark_failed(updated, path, message)
            rejected.add(path)
    if rejected:
        findings = [
            f for f in findings
            if not (
                f.code == "ARTIFACT_SHA256_VERIFIED"
                and any(f.message.startswith(f"Verified artifact '{path}' SHA-256") for path in rejected)
            )
        ]
    return updated, findings + added


def _identifier(key: str, value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if key == "revision" and isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return str(value)
    return None


def _extract_trace(
    subject: str, record: Mapping[str, Any], findings: list[Finding]
) -> dict[str, Any] | None:
    flat = {key: record[key] for key in TRACE_IDS + ("spec_sha256",) if key in record}
    if "traceability" not in record and not flat:
        return None
    structured: Mapping[str, Any] = {}
    if "traceability" in record:
        raw = record["traceability"]
        if not isinstance(raw, Mapping):
            findings.append(
                _f("INVALID_SPEC_TRACEABILITY", "failed", subject, "Field 'traceability' must be an object.")
            )
            return dict(flat)
        structured = raw
    unknown = sorted(str(k) for k in structured if k not in TRACE_FIELDS)
    if unknown:
        findings.append(
            _f(
                "INVALID_SPEC_TRACEABILITY",
                "failed",
                subject,
                "Unsupported traceability field(s): " + ", ".join(unknown) + ".",
            )
        )
    combined = dict(structured)
    for key, value in flat.items():
        if key in combined and _comparable(key, combined[key]) != _comparable(key, value):
            code = "SPEC_SHA256_MISMATCH" if key == "spec_sha256" else "SPEC_TRACEABILITY_MISMATCH"
            findings.append(
                _f(code, "failed", subject, f"Conflicting recorded values for '{key}'.")
            )
        combined.setdefault(key, value)
    _validate_trace_values(subject, combined, findings)
    return combined


def _comparable(key: str, value: Any) -> Any:
    if key == "spec_sha256" and isinstance(value, str):
        return value.strip().lower()
    if key in TRACE_IDS:
        normalized = _identifier(key, value)
        return normalized if normalized is not None else repr(value)
    return value


def _validate_trace_values(
    subject: str, trace: Mapping[str, Any], findings: list[Finding]
) -> None:
    for key in TRACE_IDS:
        if key in trace and _identifier(key, trace[key]) is None:
            findings.append(
                _f(
                    "INVALID_SPEC_TRACEABILITY",
                    "failed",
                    subject,
                    f"Traceability field '{key}' must be a non-empty identifier.",
                )
            )
    if "spec_sha256" in trace:
        value = trace["spec_sha256"]
        if not isinstance(value, str) or not _SHA256.fullmatch(value.strip()):
            findings.append(
                _f(
                    "SPEC_SHA256_MISMATCH",
                    "failed",
                    subject,
                    "Recorded spec_sha256 is not a valid SHA-256 digest.",
                )
            )
    if "spec_artifact" in trace:
        value = trace["spec_artifact"]
        if not isinstance(value, str) or canonical_relative_path(value) is None:
            findings.append(
                _f(
                    "INVALID_SPEC_TRACEABILITY",
                    "failed",
                    subject,
                    "Traceability field 'spec_artifact' must be a canonical relative artifact path.",
                )
            )


def _extract_all_trace(
    subject: str, record: Mapping[str, Any], findings: list[Finding], strict: bool
) -> dict[str, Any] | None:
    local: list[Finding] = []
    trace = _extract_trace(subject, record, local)
    declarations = collect(record)
    local.extend(conflicts(subject, declarations))
    if declarations:
        combined = dict(trace or {})
        for item in declarations:
            combined.setdefault(item.key, item.value)
        for item in declarations:
            _validate_trace_values(subject, {item.key: item.value}, local)
        trace = combined
    if strict and trace is not None and _hash_absent(trace):
        local = [
            f for f in local
            if not (
                f.code == "SPEC_SHA256_MISMATCH"
                and f.message == "Recorded spec_sha256 is not a valid SHA-256 digest."
                and not _has_malformed_hash(declarations)
            )
        ]
        trace.pop("spec_sha256", None)
    findings.extend(local)
    return trace


def _hash_absent(trace: Mapping[str, Any]) -> bool:
    value = trace.get("spec_sha256")
    return value is None or (isinstance(value, str) and not value.strip())


def _has_malformed_hash(declarations: list[Declaration]) -> bool:
    for item in declarations:
        if item.key != "spec_sha256":
            continue
        value = item.value
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        if not isinstance(value, str) or not _SHA256.fullmatch(value.strip()):
            return True
    return False


def entry_applies(entry: ArtifactAuditEntry, bench: NormalizedBenchmark, bound: bool) -> bool:
    if not bound:
        return True
    names = benchmark_names(bench)
    return entry.benchmark in names or any(name in names for name in entry.benchmarks)


def _bound_paths(data: NormalizedEvidenceInput) -> set[str]:
    return {
        manifest_path(item)
        for item in data.artifacts
        if declared_bindings(item)[0]
    }


def _select_spec(
    subject: str,
    trace: Mapping[str, Any],
    entries: list[ArtifactAuditEntry],
    bench: NormalizedBenchmark | None,
    bound: set[str],
    findings: list[Finding],
) -> ArtifactAuditEntry | None:
    if "spec_artifact" in trace:
        path = trace["spec_artifact"]
        candidates = [e for e in entries if isinstance(path, str) and e.path == path]
    else:
        candidates = [e for e in entries if is_specification_role(e.role)]
        if bench is not None and len(candidates) > 1:
            candidates = [
                e for e in candidates if entry_applies(e, bench, e.path in bound)
            ]
    if len(candidates) != 1:
        code = "MISSING_SPEC_TRACEABILITY"
        message = (
            "Traceability must identify exactly one specification artifact in the manifest."
            if not candidates
            else "Multiple specification artifacts are present; set traceability.spec_artifact."
        )
        findings.append(_f(code, "missing", subject, message))
        return None
    entry = candidates[0]
    if not is_specification_role(entry.role):
        findings.append(
            _f(
                "SPEC_TRACEABILITY_MISMATCH",
                "failed",
                subject,
                f"Linked artifact '{entry.path}' has role '{entry.role}', not a specification role.",
            )
        )
        return None
    return entry


def _read_spec(
    entry: ArtifactAuditEntry, artifacts_dir: str | Path | None
) -> bytes:
    if artifacts_dir is None:
        raise InputSafetyError("Artifact directory was not supplied.")
    base = validate_filesystem_path(artifacts_dir).resolve()
    if canonical_relative_path(entry.path) is None:
        raise InputSafetyError("Specification path is not canonical.")
    with open_regular_file(
        base / entry.path,
        limit=MAX_REPORT_BYTES,
        reject_hardlinks=True,
        base_dir=base,
    ) as (handle, _):
        content = handle.read(MAX_REPORT_BYTES + 1)
    if len(content) > MAX_REPORT_BYTES:
        raise InputSafetyError("Specification exceeds the traceability reading limit.")
    if hashlib.sha256(content).hexdigest() != entry.actual_sha256:
        raise InputSafetyError("Specification changed after its integrity was verified.")
    return content


def _parse_json_spec(
    text: str, subject: str, findings: list[Finding]
) -> dict[str, str] | None:
    stripped = text.lstrip()
    if not stripped.startswith("{"):
        return None
    try:
        value = parse_json(stripped)
    except (ValueError, RecursionError):
        return None
    if not isinstance(value, dict):
        return None
    declarations = collect(value, "specification")
    findings.extend(conflicts(subject, declarations))
    out: dict[str, str] = {}
    for item in declarations:
        if item.key in TRACE_IDS:
            identifier = _identifier(item.key, item.value)
            out.setdefault(item.key, identifier if identifier is not None else "")
    return out


def _spec_headers(
    subject: str, content: bytes, findings: list[Finding]
) -> dict[str, str]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return {}
    parsed = _parse_json_spec(text, subject, findings)
    if parsed is not None:
        return parsed
    if text.lstrip().startswith("{"):
        findings.append(
            _f(
                "INVALID_SPEC_TRACEABILITY",
                "failed",
                subject,
                "JSON specification is malformed or contains duplicate keys.",
            )
        )
        return {}
    headers: dict[str, str] = {}
    for line in text.splitlines():
        key, separator, value = line.partition(":")
        key = key.strip()
        if not separator or key not in TRACE_IDS:
            continue
        if key in headers:
            findings.append(
                _f(
                    "INVALID_SPEC_TRACEABILITY",
                    "failed",
                    subject,
                    f"Specification contains duplicate traceability field '{key}'.",
                )
            )
            continue
        headers[key] = value.strip()
    return headers


def _check_hash(
    subject: str,
    trace: Mapping[str, Any],
    entry: ArtifactAuditEntry,
    findings: list[Finding],
) -> None:
    if "spec_sha256" not in trace:
        return
    value = trace["spec_sha256"]
    recorded = value.strip().lower() if isinstance(value, str) else None
    actual = entry.actual_sha256
    if actual is not None and recorded != actual:
        findings.append(
            _f(
                "SPEC_SHA256_MISMATCH",
                "failed",
                subject,
                f"Recorded spec_sha256 does not match specification artifact '{entry.path}'.",
            )
        )
    elif actual is None and recorded != entry.expected_sha256:
        findings.append(
            _f(
                "SPEC_SHA256_MISMATCH",
                "failed",
                subject,
                f"Recorded spec_sha256 does not match the manifest hash for '{entry.path}'.",
            )
        )


def _check_ids(
    subject: str,
    trace: Mapping[str, Any],
    headers: Mapping[str, str],
    strict: bool,
    findings: list[Finding],
) -> None:
    for key in TRACE_IDS:
        recorded = _identifier(key, trace.get(key))
        specified = headers.get(key)
        if key in trace and key in headers and recorded != specified:
            findings.append(
                _f(
                    "SPEC_TRACEABILITY_MISMATCH",
                    "failed",
                    subject,
                    f"Traceability field '{key}' differs between results ({recorded!r}) "
                    f"and specification ({specified!r}).",
                )
            )
        elif strict and (recorded is None or not specified):
            findings.append(
                _f(
                    "MISSING_SPEC_TRACEABILITY",
                    "missing",
                    subject,
                    f"Policy requires non-empty '{key}' in both results and the linked specification.",
                )
            )


def _strict_hash(
    subject: str, trace: Mapping[str, Any], findings: list[Finding]
) -> None:
    if _hash_absent(trace):
        findings.append(
            _f(
                "MISSING_SPEC_TRACEABILITY",
                "missing",
                subject,
                "Policy requires a valid, non-empty result-side 'spec_sha256' in the report "
                "or benchmark traceability; a manifest hash alone is not sufficient.",
            )
        )


def _strict_missing(
    subject: str, trace: Mapping[str, Any], findings: list[Finding]
) -> None:
    for key in TRACE_IDS:
        if _identifier(key, trace.get(key)) is None:
            findings.append(
                _f(
                    "MISSING_SPEC_TRACEABILITY",
                    "missing",
                    subject,
                    f"Policy requires non-empty traceability field '{key}'.",
                )
            )


def _check_link(
    subject: str,
    trace: Mapping[str, Any],
    bench: NormalizedBenchmark | None,
    data: NormalizedEvidenceInput,
    entries: list[ArtifactAuditEntry],
    artifacts_dir: str | Path | None,
    strict: bool,
    findings: list[Finding],
    verified_fields: list[str] | None = None,
) -> ArtifactAuditEntry | None:
    bound = _bound_paths(data)
    entry = _select_spec(subject, trace, entries, bench, bound, findings)
    if entry is None:
        if strict:
            _strict_missing(subject, trace, findings)
        return None
    _check_hash(subject, trace, entry, findings)
    if bench is not None and not entry_applies(entry, bench, entry.path in bound):
        findings.append(
            _f(
                "ARTIFACT_BENCHMARK_MISMATCH",
                "failed",
                subject,
                f"Specification '{entry.path}' is not bound to benchmark '{bench.name}'.",
            )
        )
    if entry.status != STATUS_PASS or entry.actual_sha256 is None:
        findings.append(
            _f(
                "MISSING_SPEC_TRACEABILITY",
                "missing",
                subject,
                f"Linked specification '{entry.path}' was not verified as a non-empty artifact.",
            )
        )
        if strict:
            _strict_missing(subject, trace, findings)
        return entry
    try:
        content = _read_spec(entry, artifacts_dir)
    except (InputSafetyError, OSError, ValueError) as exc:
        findings.append(
            _f(
                "MISSING_SPEC_TRACEABILITY",
                "missing",
                subject,
                f"Linked specification '{entry.path}' could not be read safely: {exc}",
            )
        )
        return entry
    headers = _spec_headers(subject, content, findings)
    _check_ids(subject, trace, headers, strict, findings)
    if verified_fields is not None:
        verified_fields.extend(_verified_fields(trace, entry, headers))
    return entry


FULL_TRACE_FIELDS = TRACE_IDS + ("spec_sha256",)


def _verified_fields(
    trace: Mapping[str, Any], entry: ArtifactAuditEntry, headers: Mapping[str, str]
) -> list[str]:
    out: list[str] = []
    if "spec_artifact" in trace and trace["spec_artifact"] == entry.path:
        out.append("spec_artifact")
    for key in TRACE_IDS:
        recorded = _identifier(key, trace.get(key))
        if recorded is not None and headers.get(key) == recorded:
            out.append(key)
    value = trace.get("spec_sha256")
    if (
        isinstance(value, str)
        and _SHA256.fullmatch(value.strip())
        and entry.actual_sha256 is not None
        and value.strip().lower() == entry.actual_sha256.lower()
    ):
        out.append("spec_sha256")
    return out


def _partial_finding(
    subject: str, verified_fields: list[str], unchecked: list[str]
) -> Finding:
    checked_text = ", ".join(verified_fields) if verified_fields else "none"
    return _f(
        "PARTIAL_SPEC_TRACEABILITY",
        "missing",
        subject,
        f"Specification traceability is incomplete or unverified. "
        f"Fields checked and matched: {checked_text}. "
        f"Fields not verified: {', '.join(unchecked)}.",
    )


def _claim_locations(
    payload: Mapping[str, Any], data: NormalizedEvidenceInput
) -> list[tuple[str, Mapping[str, Any], NormalizedBenchmark | None]]:
    locations = _trace_locations(payload, data)
    if data.input_format != "single_benchmark_report":
        for key in ("details", "metadata", "provenance"):
            child = payload.get(key)
            if isinstance(child, Mapping):
                locations.append((f"report.{key}.traceability", child, None))
    return locations


def _merge_report(claims: list[tuple[str, dict[str, Any], NormalizedBenchmark | None]]) -> dict[str, Any]:
    report: dict[str, Any] = {}
    for _, trace, bench in claims:
        if bench is None:
            for key, value in trace.items():
                report.setdefault(key, value)
    return report


def _collect_claims(
    payload: Mapping[str, Any],
    data: NormalizedEvidenceInput,
    findings: list[Finding],
    strict: bool = False,
) -> list[tuple[str, dict[str, Any], NormalizedBenchmark | None]]:
    claims: list[tuple[str, dict[str, Any], NormalizedBenchmark | None]] = []
    for subject, record, bench in _claim_locations(payload, data):
        trace = _extract_all_trace(subject, record, findings, strict)
        if trace is not None:
            claims.append((subject, trace, bench))
    report = _merge_report(claims)
    for _, trace, bench in claims:
        if bench is not None:
            for key, value in report.items():
                trace.setdefault(key, value)
        elif report:
            for key, value in report.items():
                trace.setdefault(key, value)
    return claims


def _manifest_conflicts(
    payload: Mapping[str, Any],
    data: NormalizedEvidenceInput,
    item: Mapping[str, Any],
    index: int,
) -> list[Finding]:
    declared = manifest_declarations(item, index)
    if not declared:
        return []
    subject = f"artifacts[{index}]"
    out = conflicts(subject, declared)
    bound, names, valid = declared_bindings(item)
    report = report_declarations(payload)
    out.extend(conflicts(subject, declared + report))
    for bench in data.benchmarks:
        if not bound or (valid and benchmark_names(bench) & set(names)):
            out.extend(conflicts(subject, declared + local_declarations(data, bench)))
    return out


def _cross_conflicts(
    payload: Mapping[str, Any], data: NormalizedEvidenceInput
) -> list[Finding]:
    report = report_declarations(payload)
    out = conflicts("traceability", report)
    for bench in data.benchmarks:
        local = local_declarations(data, bench)
        out.extend(conflicts(f"{bench.name}.traceability", report + local))
    for index, item in enumerate(data.artifacts):
        if is_specification_role(str(item.get("role") or "artifact")):
            out.extend(_manifest_conflicts(payload, data, item, index))
    return out


def _coverage(
    data: NormalizedEvidenceInput,
    checked: list[tuple[NormalizedBenchmark | None, ArtifactAuditEntry | None]],
) -> list[Finding]:
    bound = _bound_paths(data)
    out: list[Finding] = []
    for bench in data.benchmarks:
        covered = any(
            entry is not None
            and (scope is None or scope.name == bench.name)
            and entry_applies(entry, bench, entry.path in bound)
            for scope, entry in checked
        )
        if not covered:
            out.append(
                _f(
                    "MISSING_SPEC_TRACEABILITY",
                    "missing",
                    f"{bench.name}.traceability",
                    f"Policy requires verified specification traceability for benchmark '{bench.name}'.",
                )
            )
    return out


def _link_status(new_findings: list[Finding], entry: ArtifactAuditEntry | None, unchecked: list[str]) -> str:
    if any(f.category == "failed" for f in new_findings):
        return "failed"
    if new_findings or entry is None or unchecked:
        return "unverified"
    return "verified"


def _optional_coverage(
    data: NormalizedEvidenceInput,
    checked: list[tuple[NormalizedBenchmark | None, ArtifactAuditEntry | None]],
) -> list[Finding]:
    out: list[Finding] = []
    for gap in _coverage(data, checked):
        out.append(
            _f(
                "PARTIAL_SPEC_TRACEABILITY",
                "missing",
                gap.subject,
                f"No fully verified specification traceability covers {gap.subject}. "
                "Fields checked and matched: none. "
                "Fields not verified: case_id, revision, load_case_id, spec_sha256.",
            )
        )
    return out


def _link_summary(
    subject: str,
    trace: Mapping[str, Any],
    entry: ArtifactAuditEntry | None,
    verified_fields: list[str],
    status: str,
) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "subject": subject,
        "spec_artifact": entry.path if entry is not None else None,
        "spec_sha256": entry.actual_sha256 if entry is not None else None,
    }
    for key in TRACE_IDS:
        if key in trace:
            summary[key] = _identifier(key, trace[key])
    summary["status"] = status
    summary["checked_fields"] = verified_fields
    summary["unchecked_fields"] = [key for key in FULL_TRACE_FIELDS if key not in verified_fields]
    return summary


def _uncovered_optional(
    data: NormalizedEvidenceInput,
    claims: list[tuple[str, dict[str, Any], NormalizedBenchmark | None]],
    checked: list[tuple[NormalizedBenchmark | None, ArtifactAuditEntry | None]],
) -> list[Finding]:
    if not claims or any(bench is None for _, _, bench in claims):
        return []
    declared = {f"{bench.name}.traceability" for _, _, bench in claims if bench is not None}
    return [gap for gap in _optional_coverage(data, checked) if gap.subject not in declared]


def _overall_status(findings: list[Finding], summaries: list[dict[str, Any]]) -> str:
    if any(f.category == "failed" for f in findings):
        return "failed"
    if findings or not summaries or any(item["status"] != "verified" for item in summaries):
        return "unverified"
    return "verified"


def verify_traceability(
    payload: Mapping[str, Any],
    data: NormalizedEvidenceInput,
    policy: Any,
    entries: list[ArtifactAuditEntry],
    artifacts_dir: str | Path | None,
) -> tuple[dict[str, Any] | None, list[Finding]]:
    """Verify recorded links between results and specification artifacts."""
    strict = policy is not None and policy.require_spec_traceability is True
    findings: list[Finding] = _cross_conflicts(payload, data)
    claims = _collect_claims(payload, data, findings, strict)
    initial_conflicts = bool(findings)
    checked: list[tuple[NormalizedBenchmark | None, ArtifactAuditEntry | None]] = []
    summaries: list[dict[str, Any]] = []
    for subject, trace, bench in claims:
        before = len(findings)
        if strict:
            _strict_hash(subject, trace, findings)
        verified_fields: list[str] = []
        entry = _check_link(
            subject, trace, bench, data, entries, artifacts_dir, strict, findings,
            verified_fields,
        )
        unchecked = [key for key in FULL_TRACE_FIELDS if key not in verified_fields]
        if unchecked and not strict:
            findings.append(_partial_finding(subject, verified_fields, unchecked))
        if not unchecked:
            checked.append((bench, entry))
        status = "failed" if initial_conflicts else _link_status(findings[before:], entry, unchecked)
        summaries.append(_link_summary(subject, trace, entry, verified_fields, status))
    if strict:
        findings.extend(_coverage(data, checked))
    else:
        findings.extend(_uncovered_optional(data, claims, checked))
    findings = dedupe(findings)
    if not claims and not findings:
        return None, []
    overall = _overall_status(findings, summaries)
    if overall == "verified":
        findings.append(
            _f(
                "SPEC_TRACEABILITY_VERIFIED",
                "passed",
                "traceability",
                "Verified case_id, revision, load_case_id, and spec_sha256 against the "
                "verified specification.",
            )
        )
    return {"status": overall, "links": summaries}, findings
