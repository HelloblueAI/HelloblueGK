"""Auditor-controlled expected hashes for specification artifacts."""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
from pathlib import Path
import re
from typing import Any

from .io_safety import InputSafetyError
from .models import STATUS_PASS, ArtifactAuditEntry, Finding, NormalizedBenchmark, NormalizedEvidenceInput
from .spec_declarations import Declaration, local_declarations, report_declarations
from .spec_traceability import (
    _bound_paths,
    _read_spec,
    benchmark_names,
    entry_applies,
    is_specification_role,
)

_SHA256 = re.compile(r"[0-9a-fA-F]{64}")
_POLICY_ERROR = (
    "Policy field 'expected_spec_sha256' must be a 64-character hexadecimal SHA-256 "
    "string or a non-empty mapping of benchmark names to such strings."
)


def valid_digest(value: Any) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def expected_policy_error(value: Any) -> str | None:
    if valid_digest(value):
        return None
    if isinstance(value, Mapping) and value:
        if all(
            isinstance(name, str) and name.strip() and name == name.strip() and valid_digest(digest)
            for name, digest in value.items()
        ):
            return None
    return _POLICY_ERROR


def parse_expected_policy(data: Mapping[str, Any], errors: list[str]) -> dict[str, Any]:
    if "expected_spec_sha256" not in data:
        return {}
    value = data["expected_spec_sha256"]
    error = expected_policy_error(value)
    if error:
        errors.append(error)
        return {}
    return {"expected_spec_sha256": dict(value) if isinstance(value, Mapping) else value}


def _f(code: str, category: str, subject: str, message: str) -> Finding:
    return Finding(code=code, category=category, subject=subject, message=message)


def _candidates(
    bench: NormalizedBenchmark,
    data: NormalizedEvidenceInput,
    entries: list[ArtifactAuditEntry],
    declarations: list[Declaration],
) -> list[ArtifactAuditEntry]:
    bound = _bound_paths(data)
    linked = {
        d.value for d in declarations
        if d.key == "spec_artifact" and isinstance(d.value, str)
    }
    return [
        e for e in entries
        if (is_specification_role(e.role) and entry_applies(e, bench, e.path in bound))
        or e.path in linked
    ]


def _actual(
    entry: ArtifactAuditEntry,
    artifacts_dir: str | Path | None,
    subject: str,
    findings: list[Finding],
) -> str | None:
    if artifacts_dir is None or entry.status != STATUS_PASS or not entry.actual_sha256:
        return None
    if not is_specification_role(entry.role):
        findings.append(
            _f(
                "SPEC_TRACEABILITY_MISMATCH",
                "failed",
                subject,
                f"Linked artifact '{entry.path}' is not a specification artifact.",
            )
        )
        return None
    try:
        content = _read_spec(entry, artifacts_dir)
    except (InputSafetyError, OSError, ValueError) as exc:
        findings.append(
            _f(
                "MISSING_EXPECTED_SPECIFICATION",
                "missing",
                subject,
                f"Specification '{entry.path}' could not be read for the auditor hash check: {exc}",
            )
        )
        return None
    if not content:
        return None
    return hashlib.sha256(content).hexdigest()


def _compare_results(
    subject: str, expected: str, declarations: list[Declaration]
) -> list[Finding]:
    out: list[Finding] = []
    for d in declarations:
        if d.key == "spec_sha256":
            recorded = d.value.strip().lower() if isinstance(d.value, str) else None
            if recorded != expected:
                out.append(
                    _f(
                        "EXPECTED_SPEC_SHA256_MISMATCH",
                        "failed",
                        subject,
                        f"Result-side {d.location} does not match the auditor policy "
                        "expected_spec_sha256.",
                    )
                )
    return out


def _check_benchmark(
    bench: NormalizedBenchmark,
    expected: str,
    payload: Mapping[str, Any],
    data: NormalizedEvidenceInput,
    entries: list[ArtifactAuditEntry],
    artifacts_dir: str | Path | None,
) -> list[Finding]:
    subject = f"{bench.name}.expected_spec_sha256"
    expected = expected.lower()
    declarations = report_declarations(payload) + local_declarations(data, bench)
    out = _compare_results(subject, expected, declarations)
    verified = 0
    for entry in _candidates(bench, data, entries, declarations):
        actual = _actual(entry, artifacts_dir, subject, out)
        if actual is None:
            continue
        verified += 1
        if actual.lower() != expected:
            out.append(
                _f(
                    "EXPECTED_SPEC_SHA256_MISMATCH",
                    "failed",
                    subject,
                    f"Specification artifact '{entry.path}' does not match the auditor policy "
                    "expected_spec_sha256.",
                )
            )
    if not verified:
        out.append(
            _f(
                "MISSING_EXPECTED_SPECIFICATION",
                "missing",
                subject,
                f"No verified specification artifact is available for benchmark '{bench.name}' "
                "to compare with the auditor policy expected_spec_sha256.",
            )
        )
    elif not any(f.category in ("failed", "missing") for f in out):
        out.append(
            _f(
                "EXPECTED_SPEC_SHA256_VERIFIED",
                "passed",
                subject,
                f"Specification for benchmark '{bench.name}' matches the auditor policy "
                "expected_spec_sha256.",
            )
        )
    return out


def verify_expected_specs(
    payload: Mapping[str, Any],
    data: NormalizedEvidenceInput,
    policy: Any,
    entries: list[ArtifactAuditEntry],
    artifacts_dir: str | Path | None,
) -> list[Finding]:
    expected = getattr(policy, "expected_spec_sha256", None) if policy is not None else None
    if expected is None or expected_policy_error(expected):
        return []
    out: list[Finding] = []
    matched: set[str] = set()
    for bench in data.benchmarks:
        if isinstance(expected, str):
            digest = expected
        else:
            names = [name for name in expected if name in benchmark_names(bench)]
            if not names:
                continue
            matched.update(names)
            for name in names:
                out.extend(
                    _check_benchmark(bench, expected[name], payload, data, entries, artifacts_dir)
                )
            continue
        out.extend(_check_benchmark(bench, digest, payload, data, entries, artifacts_dir))
    missing = list(expected) if isinstance(expected, Mapping) else []
    for name in missing:
        if name not in matched:
            out.append(
                _f(
                    "MISSING_EXPECTED_SPECIFICATION",
                    "missing",
                    f"{name}.expected_spec_sha256",
                    f"Auditor policy expected_spec_sha256 names benchmark '{name}', "
                    "which is not present in the report.",
                )
            )
    if isinstance(expected, str) and not data.benchmarks:
        out.append(
            _f(
                "MISSING_EXPECTED_SPECIFICATION",
                "missing",
                "expected_spec_sha256",
                "No benchmark is available to compare with the auditor policy expected_spec_sha256.",
            )
        )
    return out
