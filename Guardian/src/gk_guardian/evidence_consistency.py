"""Per-benchmark evidence-origin consistency and physical provenance."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import date, datetime
from typing import Any

from .models import (
    EVIDENCE_HYBRID,
    EVIDENCE_PHYSICAL,
    EVIDENCE_SIMULATED,
    EVIDENCE_UNKNOWN,
    EvidenceClassification,
    Finding,
    NormalizedBenchmark,
    NormalizedEvidenceInput,
)

EVIDENCE_ALIASES = {
    "simulated": EVIDENCE_SIMULATED,
    "simulation": EVIDENCE_SIMULATED,
    "numerical": EVIDENCE_SIMULATED,
    "fea": EVIDENCE_SIMULATED,
    "cfd": EVIDENCE_SIMULATED,
    "physical": EVIDENCE_PHYSICAL,
    "physical_measurement": EVIDENCE_PHYSICAL,
    "experimental": EVIDENCE_PHYSICAL,
    "hardware": EVIDENCE_PHYSICAL,
    "test_stand": EVIDENCE_PHYSICAL,
    "hybrid": EVIDENCE_HYBRID,
}

PHYSICAL_KEYS = (
    "sensor",
    "sensor_id",
    "instrument",
    "instrument_id",
    "calibration_id",
    "calibration_date",
    "calibration",
    "test_stand",
    "hardware_serial",
    "specimen_id",
    "lab",
    "daq",
)
PHYSICAL_PROVENANCE_KEYS = ("instrument_id", "sensor_id", "calibration_id", "calibration_date")
MESH_KEYS = ("element_type", "node_count", "element_count", "cell_count", "mesh")


def canonical_evidence(value: Any) -> str:
    if isinstance(value, str):
        low = value.strip().lower()
        return EVIDENCE_ALIASES.get(low, low)
    return f"invalid:{type(value).__name__}"


def mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def declarations(records: list[Mapping[str, Any]]) -> list[str]:
    out: list[str] = []
    for record in records:
        for key in ("evidence_type", "source_type"):
            value = record.get(key)
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            out.append(canonical_evidence(value))
    return list(dict.fromkeys(out))


def physical_signal_keys(record: Mapping[str, Any]) -> list[str]:
    return [key for key in PHYSICAL_KEYS if key in record]


def simulation_signal_keys(record: Mapping[str, Any]) -> list[str]:
    out = [key for key in ("solver",) if nonempty(record.get(key))]
    out.extend(key for key in MESH_KEYS if key in record)
    return out


def benchmark_signals(bench: NormalizedBenchmark) -> tuple[bool, bool]:
    records = [bench.raw, bench.details]
    sim = bool(bench.solver) or any(simulation_signal_keys(r) for r in records)
    phys = any(physical_signal_keys(r) for r in records)
    return sim, phys


def _signal_type(sim: bool, phys: bool) -> str:
    if sim and phys:
        return EVIDENCE_HYBRID
    if sim:
        return EVIDENCE_SIMULATED
    if phys:
        return EVIDENCE_PHYSICAL
    return EVIDENCE_UNKNOWN


def benchmark_evidence_type(bench: NormalizedBenchmark, data: NormalizedEvidenceInput) -> str:
    """Return the effective origin of one benchmark; reference values do not imply simulation."""
    declared = declarations([bench.raw, bench.details])
    specific = [d for d in declared if d != EVIDENCE_HYBRID]
    if specific:
        return specific[0]
    top = canonical_evidence(data.evidence_type) if data.evidence_type is not None else None
    if top in (EVIDENCE_SIMULATED, EVIDENCE_PHYSICAL):
        return top
    inferred = _signal_type(*benchmark_signals(bench))
    if inferred == EVIDENCE_UNKNOWN and declared:
        return declared[0]
    return inferred


def _contradiction(subject: str, message: str) -> Finding:
    return Finding(
        code="CONTRADICTORY_EVIDENCE_TYPE",
        category="failed",
        subject=subject,
        message="CONTRADICTION: " + message,
    )


def _unknown_declarations(subject: str, values: list[str]) -> list[Finding]:
    known = (EVIDENCE_SIMULATED, EVIDENCE_PHYSICAL, EVIDENCE_HYBRID)
    return [
        Finding(
            code="UNKNOWN_EVIDENCE_TYPE",
            category="failed",
            subject=subject,
            message=f"Unrecognized declared evidence_type: {value!r}.",
        )
        for value in values
        if value not in known
    ]


def _origin_problem(origin: str, sim: bool, phys: bool) -> str | None:
    if origin == EVIDENCE_SIMULATED and phys:
        return "is declared 'simulated' but contains physical measurement signals."
    if origin == EVIDENCE_PHYSICAL and sim:
        return "is declared 'physical_measurement' but contains simulation signals."
    return None


def _benchmark_problems(bench: NormalizedBenchmark, top: str | None) -> list[Finding]:
    subject = f"{bench.name}.evidence_type"
    declared = declarations([bench.raw, bench.details])
    findings = _unknown_declarations(subject, declared)
    sim, phys = benchmark_signals(bench)
    problems: list[str] = []
    if len(declared) > 1:
        problems.append(f"declares conflicting evidence types ({', '.join(declared)}).")
    origins = list(declared)
    if top in (EVIDENCE_SIMULATED, EVIDENCE_PHYSICAL):
        origins.append(top)
        for value in declared:
            if value != top:
                problems.append(f"declares '{value}' but the report declares '{top}'.")
    for origin in dict.fromkeys(origins):
        problem = _origin_problem(origin, sim, phys)
        if problem:
            problems.append(problem)
    for problem in dict.fromkeys(problems):
        findings.append(_contradiction(subject, f"Benchmark '{bench.name}' {problem}"))
    return findings


def _benchmark_kinds(bench: NormalizedBenchmark) -> set[str]:
    kinds = {
        d for d in declarations([bench.raw, bench.details])
        if d in (EVIDENCE_SIMULATED, EVIDENCE_PHYSICAL)
    }
    sim, phys = benchmark_signals(bench)
    if sim:
        kinds.add(EVIDENCE_SIMULATED)
    if phys:
        kinds.add(EVIDENCE_PHYSICAL)
    return kinds


def _report_problems(payload: Mapping[str, Any], data: NormalizedEvidenceInput) -> list[Finding]:
    top_values = declarations([payload])
    findings = _unknown_declarations("evidence_classification", top_values)
    if len(top_values) > 1:
        findings.append(
            _contradiction(
                "evidence_classification",
                f"Report declares conflicting evidence types ({', '.join(top_values)}).",
            )
        )
    if data.input_format != "single_benchmark_report" and data.evidence_type is not None:
        top = canonical_evidence(data.evidence_type)
        records = [payload, data.environment]
        sim = any(simulation_signal_keys(r) for r in records)
        phys = any(physical_signal_keys(r) for r in records)
        problem = _origin_problem(top, sim, phys)
        if problem:
            findings.append(_contradiction("evidence_classification", f"Report {problem}"))
    return findings


def _hybrid_problem(data: NormalizedEvidenceInput) -> list[Finding]:
    hybrid = data.evidence_type is not None and canonical_evidence(data.evidence_type) == EVIDENCE_HYBRID
    hybrid = hybrid or any(
        EVIDENCE_HYBRID in declarations([b.raw, b.details]) for b in data.benchmarks
    )
    if not hybrid:
        return []
    kinds: set[str] = set()
    for bench in data.benchmarks:
        kinds.update(_benchmark_kinds(bench))
    if {EVIDENCE_SIMULATED, EVIDENCE_PHYSICAL} <= kinds:
        return []
    return [
        _contradiction(
            "evidence_classification",
            "Hybrid evidence must contain both simulated and physical measurement benchmarks.",
        )
    ]


def enforce_evidence_consistency(
    payload: Mapping[str, Any],
    data: NormalizedEvidenceInput,
    classification: EvidenceClassification,
    findings: list[Finding],
) -> tuple[EvidenceClassification, list[Finding]]:
    """Check every benchmark against the report declaration for JSON and CSV inputs."""
    top = canonical_evidence(data.evidence_type) if data.evidence_type is not None else None
    extra = _report_problems(payload, data)
    for bench in data.benchmarks:
        extra.extend(_benchmark_problems(bench, top))
    extra.extend(_hybrid_problem(data))
    if not extra:
        return classification, findings
    removed = {
        "EVIDENCE_TYPE_VERIFIED",
        "SIMULATION_NOT_PHYSICAL",
        "PHYSICAL_CALIBRATION_REVIEW",
        "HYBRID_EVIDENCE_REVIEW",
    }
    kept = [f for f in findings if f.code not in removed]
    summary = "Unable to reliably classify as simulated vs physical measurement."
    if not any(f.code == "UNCLASSIFIED_EVIDENCE_REVIEW" for f in kept):
        kept.append(
            Finding(
                code="UNCLASSIFIED_EVIDENCE_REVIEW",
                category="human_review",
                subject="evidence_classification",
                message=summary,
            )
        )
    existing = {(f.code, f.subject, f.message) for f in kept}
    for f in extra:
        if f.code == "UNKNOWN_EVIDENCE_TYPE" and any(
            k.code == f.code and k.subject == f.subject for k in kept
        ):
            continue
        key = (f.code, f.subject, f.message)
        if key not in existing:
            kept.append(f)
            existing.add(key)
    updated = replace(
        classification,
        classification=EVIDENCE_UNKNOWN,
        is_physical_measurement=False,
        contradiction=True,
        summary=summary,
    )
    return updated, kept


def physical_records(
    payload: Mapping[str, Any], bench: NormalizedBenchmark
) -> list[Mapping[str, Any]]:
    """Return physical provenance containers, most specific first."""
    roots = [bench.raw, bench.details, payload, mapping(payload.get("environment"))]
    out: list[Mapping[str, Any]] = []
    for root in roots:
        out.append(root)
        for key in ("instrument", "calibration"):
            nested = root.get(key)
            if isinstance(nested, Mapping):
                out.append(nested)
    return out


def collect_physical_provenance(
    payload: Mapping[str, Any], bench: NormalizedBenchmark
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for record in physical_records(payload, bench):
        for key in PHYSICAL_PROVENANCE_KEYS:
            if key in record and key not in out:
                out[key] = record[key]
    return out


def valid_calibration_date(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        if len(value) == 10:
            date.fromisoformat(value)
        else:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def dedupe(findings: list[Finding]) -> list[Finding]:
    out: list[Finding] = []
    seen: set[tuple[str, str, str, str]] = set()
    for f in findings:
        key = (f.code, f.category, f.subject, f.message)
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def physical_provenance_findings(
    payload: Mapping[str, Any], data: NormalizedEvidenceInput
) -> list[Finding]:
    findings: list[Finding] = []
    for bench in data.benchmarks:
        for record in physical_records(payload, bench):
            for key in PHYSICAL_PROVENANCE_KEYS:
                if key not in record:
                    continue
                value = record[key]
                valid = valid_calibration_date(value) if key == "calibration_date" else nonempty(value)
                if not valid:
                    findings.append(
                        Finding(
                            code="INVALID_PHYSICAL_PROVENANCE",
                            category="failed",
                            subject=f"{bench.name}.{key}",
                            message=(
                                f"Physical provenance field '{key}' must be a non-empty identifier "
                                "or, for calibration_date, an ISO-8601 date or timestamp."
                            ),
                        )
                    )
    return dedupe(findings)
