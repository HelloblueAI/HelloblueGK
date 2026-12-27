"""Integration helpers for V&V, evidence consistency, and traceability checks."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from .evidence_consistency import (
    benchmark_evidence_type,
    canonical_evidence,
    collect_physical_provenance,
    nonempty,
    valid_calibration_date,
    physical_provenance_findings,
)
from .models import (
    EVIDENCE_PHYSICAL,
    STATUS_FAIL,
    STATUS_PASS,
    ArtifactAuditEntry,
    BenchmarkVerification,
    Finding,
    NormalizedEvidenceInput,
    ProvenanceCheck,
)
from .auditor_specs import verify_expected_specs
from .evidence_consistency import dedupe
from .spec_traceability import enforce_artifact_requirements, verify_traceability
from .uncertainty import check_uncertainty_details
from .vv_traceability import effective_activity, verify_vv


def physical_only(data: NormalizedEvidenceInput) -> bool:
    if data.evidence_type is None or canonical_evidence(data.evidence_type) != EVIDENCE_PHYSICAL:
        declared = {canonical_evidence(b.evidence_type) for b in data.benchmarks if b.evidence_type}
        if data.evidence_type is not None or declared != {EVIDENCE_PHYSICAL}:
            return False
    return bool(data.benchmarks) and all(
        benchmark_evidence_type(b, data) == EVIDENCE_PHYSICAL for b in data.benchmarks
    )


def adapt_physical_provenance(
    payload: Mapping[str, Any],
    data: NormalizedEvidenceInput,
    checks: list[ProvenanceCheck],
    findings: list[Finding],
) -> tuple[list[ProvenanceCheck], list[Finding]]:
    """Record physical provenance and waive only the default solver requirement for physical data."""
    checks = list(checks)
    findings = list(findings)
    if physical_only(data):
        waived = any(f.code == "MISSING_SOLVER_VERSION" for f in findings)
        findings = [f for f in findings if f.code != "MISSING_SOLVER_VERSION"]
        if waived:
            checks = [
                replace(
                    c,
                    message=(
                        "Solver version is not required by default for physical measurements; "
                        "an explicit policy may still require it."
                    ),
                )
                if c.field == "environment.solver"
                else c
                for c in checks
            ]
    recorded: dict[str, Any] = {}
    for bench in data.benchmarks:
        if benchmark_evidence_type(bench, data) == EVIDENCE_PHYSICAL:
            values = collect_physical_provenance(payload, bench)
            if values:
                recorded[bench.name] = values
    for key in ("instrument_id", "sensor_id", "calibration_id", "calibration_date"):
        values = {
            name: fields[key]
            for name, fields in recorded.items()
            if key in fields
        }
        if values:
            valid = all(
                valid_calibration_date(value) if key == "calibration_date" else nonempty(value)
                for value in values.values()
            )
            display = ", ".join(f"{name}: {value}" for name, value in values.items())
            checks.append(
                ProvenanceCheck(
                    field=f"physical.{key}",
                    status=STATUS_PASS if valid else STATUS_FAIL,
                    value=display,
                    message=(
                        f"Physical provenance '{key}' recorded."
                        if valid
                        else f"Physical provenance '{key}' is invalid."
                    ),
                )
            )
    return checks, findings


def check_engineering_metadata(
    payload: Mapping[str, Any],
    data: NormalizedEvidenceInput,
    policy: Any,
) -> list[Finding]:
    findings = verify_vv(payload, data, policy)
    findings.extend(physical_provenance_findings(payload, data))
    findings.extend(check_uncertainty_details(payload, data, policy))
    return dedupe(findings)


def check_artifact_traceability(
    payload: Mapping[str, Any],
    data: NormalizedEvidenceInput,
    policy: Any,
    entries: list[ArtifactAuditEntry],
    findings: list[Finding],
    artifacts_dir: str | Path | None,
) -> tuple[list[ArtifactAuditEntry], list[Finding], dict[str, Any] | None]:
    entries, findings = enforce_artifact_requirements(payload, data, policy, entries, findings)
    traceability, trace_findings = verify_traceability(
        payload, data, policy, entries, artifacts_dir
    )
    expected = verify_expected_specs(payload, data, policy, entries, artifacts_dir)
    if expected:
        trace_findings = list(trace_findings) + expected
        if any(f.category in ("failed", "missing") for f in expected):
            trace_findings = [f for f in trace_findings if f.code != "SPEC_TRACEABILITY_VERIFIED"]
            if traceability is not None:
                traceability = _mark_links(traceability)
    return entries, dedupe(findings + trace_findings), traceability


def _mark_links(traceability: dict[str, Any]) -> dict[str, Any]:
    links = [dict(link, status="failed") for link in traceability.get("links", [])]
    return dict(traceability, status="failed", links=links)


def annotate_benchmarks(
    payload: Mapping[str, Any],
    data: NormalizedEvidenceInput,
    benchmarks: list[BenchmarkVerification],
) -> list[BenchmarkVerification]:
    out: list[BenchmarkVerification] = []
    for verification, bench in zip(benchmarks, data.benchmarks):
        origin = benchmark_evidence_type(bench, data)
        physical = (
            collect_physical_provenance(payload, bench)
            if origin == EVIDENCE_PHYSICAL
            else {}
        )
        out.append(
            replace(
                verification,
                evidence_type=origin,
                vv_activity=effective_activity(payload, bench),
                physical_provenance=physical,
            )
        )
    return out


def report_activity(payload: Mapping[str, Any], benchmarks: list[BenchmarkVerification]) -> str | None:
    if "vv_activity" in payload:
        value = payload["vv_activity"]
        if isinstance(value, str) and value in (
            "code_verification", "solution_verification", "physical_validation"
        ):
            return value
        return "invalid"
    activities = {b.vv_activity for b in benchmarks}
    if len(activities) == 1:
        return next(iter(activities))
    if any(a is not None for a in activities):
        return "mixed"
    return None
