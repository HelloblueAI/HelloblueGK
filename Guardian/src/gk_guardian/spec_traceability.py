"""Required artifact content, artifact-to-benchmark bindings, and specification traceability."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
import hashlib
from pathlib import Path
import re
from typing import Any

from .evidence_consistency import dedupe, mapping
from .io_safety import (
    MAX_REPORT_BYTES,
    InputSafetyError,
    canonical_relative_path,
    open_regular_file,
    parse_json,
    validate_filesystem_path,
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


def _linked_paths(payload: Mapping[str, Any], data: NormalizedEvidenceInput) -> set[str]:
    paths: set[str] = set()
    for _, record, _ in _trace_locations(payload, data):
        trace = mapping(record.get("traceability"))
        value = trace.get("spec_artifact")
        if isinstance(value, str):
            paths.add(value)
    return paths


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


def _parse_json_spec(text: str) -> dict[str, str] | None:
    stripped = text.lstrip()
    if not stripped.startswith("{"):
        return None
    try:
        value = parse_json(stripped)
    except (ValueError, RecursionError):
        return None
    if not isinstance(value, dict):
        return None
    nested = value.get("traceability", {})
    out: dict[str, str] = {}
    for source in (value, mapping(nested)):
        for key in TRACE_IDS:
            if key in source:
                identifier = _identifier(key, source[key])
                out[key] = identifier if identifier is not None else ""
    return out


def _spec_headers(
    subject: str, content: bytes, findings: list[Finding]
) -> dict[str, str]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return {}
    parsed = _parse_json_spec(text)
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
    if not strict and not any(key in trace for key in TRACE_IDS):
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
    return entry


def _collect_claims(
    payload: Mapping[str, Any],
    data: NormalizedEvidenceInput,
    findings: list[Finding],
) -> list[tuple[str, dict[str, Any], NormalizedBenchmark | None]]:
    claims: list[tuple[str, dict[str, Any], NormalizedBenchmark | None]] = []
    for subject, record, bench in _trace_locations(payload, data):
        trace = _extract_trace(subject, record, findings)
        if trace is not None:
            claims.append((subject, trace, bench))
    report = next((trace for _, trace, bench in claims if bench is None), None)
    if report is not None and "spec_artifact" in report:
        for _, trace, bench in claims:
            if bench is not None and "spec_artifact" not in trace:
                trace["spec_artifact"] = report["spec_artifact"]
    return claims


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


def verify_traceability(
    payload: Mapping[str, Any],
    data: NormalizedEvidenceInput,
    policy: Any,
    entries: list[ArtifactAuditEntry],
    artifacts_dir: str | Path | None,
) -> tuple[dict[str, Any] | None, list[Finding]]:
    """Verify recorded links between results and specification artifacts."""
    strict = policy is not None and policy.require_spec_traceability is True
    findings: list[Finding] = []
    claims = _collect_claims(payload, data, findings)
    checked: list[tuple[NormalizedBenchmark | None, ArtifactAuditEntry | None]] = []
    summaries: list[dict[str, Any]] = []
    for subject, trace, bench in claims:
        before = len(findings)
        entry = _check_link(
            subject, trace, bench, data, entries, artifacts_dir, strict, findings
        )
        checked.append((bench, entry))
        summary: dict[str, Any] = {
            "subject": subject,
            "spec_artifact": entry.path if entry is not None else None,
            "spec_sha256": entry.actual_sha256 if entry is not None else None,
        }
        for key in TRACE_IDS:
            if key in trace:
                summary[key] = _identifier(key, trace[key])
        summary["status"] = "verified" if len(findings) == before and entry is not None else "failed"
        summaries.append(summary)
    if strict:
        findings.extend(_coverage(data, checked))
    findings = dedupe(findings)
    if not claims and not findings:
        return None, []
    if claims and not findings:
        findings.append(
            _f(
                "SPEC_TRACEABILITY_VERIFIED",
                "passed",
                "traceability",
                "Recorded case, revision, load-case, and specification links match the verified specification.",
            )
        )
    return {"links": summaries}, findings
