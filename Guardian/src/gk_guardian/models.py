"""Data models for GK Guardian Phase 1 read-only verification reports."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

GUARDIAN_SCHEMA_VERSION = "1.0.0"

VERDICT_VERIFIED = "VERIFIED_REQUIRES_HUMAN_REVIEW"
VERDICT_INCOMPLETE = "INCOMPLETE_EVIDENCE"
VERDICT_FAILED = "FAILED"

EVIDENCE_SIMULATED = "simulated"
EVIDENCE_PHYSICAL = "physical_measurement"
EVIDENCE_HYBRID = "hybrid"
EVIDENCE_UNKNOWN = "unknown"

STATUS_PASS = "pass"
STATUS_FAIL = "fail"
STATUS_MISSING = "missing"
STATUS_UNVERIFIED = "unverified"


@dataclass(frozen=True)
class Finding:
    """Single structured audit finding categorized for engineering review."""

    code: str
    category: str  # "passed" | "failed" | "missing" | "human_review"
    subject: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MetricVerification:
    """Independent verification outcome for one measured-vs-analytical metric."""

    benchmark: str
    metric: str
    measured: float | None
    analytical: float | None
    reported_relative_error: float | None
    recomputed_relative_error: float | None
    tolerance: float | None
    unit: str | None
    unit_source: str  # "explicit" | "key_suffix" | "missing" | "conflict"
    passed: bool
    issues: list[str] = field(default_factory=list)
    acceptance_source: str = "exporter"  # "auditor" | "exporter" | "missing" | "invalid_policy"
    absolute_tolerance: float | None = None
    absolute_error: float | None = None
    comparison_mode: str = "equality"
    comparison: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BenchmarkVerification:
    """Independent verification outcome for a single benchmark entry."""

    name: str
    solver: str | None
    solver_version: str | None
    claimed_ok: bool | None
    independent_ok: bool
    contradicts_claimed_ok: bool
    violations_reported: list[str]
    metrics: list[MetricVerification]
    consistency_notes: list[str] = field(default_factory=list)
    evidence_type: str = "unknown"
    vv_activity: str | None = None
    physical_provenance: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProvenanceCheck:
    """Verification status of one provenance dimension."""

    field: str
    status: str  # "pass" | "fail" | "missing" | "unverified"
    value: Any
    message: str


@dataclass(frozen=True)
class ArtifactAuditEntry:
    """Verification status of one referenced or hashed source artifact."""

    benchmark: str
    role: str
    path: str
    status: str  # "pass" | "fail" | "missing" | "unverified"
    expected_sha256: str | None = None
    actual_sha256: str | None = None
    message: str = ""
    benchmarks: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class EvidenceClassification:
    """Distinction between simulated results and physical hardware measurements."""

    classification: str  # simulated | physical_measurement | hybrid | unknown
    declared_type: str | None
    inferred_type: str
    is_physical_measurement: bool
    contradiction: bool
    signals: list[str] = field(default_factory=list)
    summary: str = ""


@dataclass(frozen=True)
class NormalizedBenchmark:
    """Provider-neutral representation of one benchmark or test record."""

    name: str
    solver: str | None
    solver_version: str | None
    claimed_ok: Any
    measured: dict[str, Any]
    analytical: dict[str, Any]
    relative_error: dict[str, Any]
    tolerance: dict[str, Any]
    units: dict[str, Any]
    details: dict[str, Any]
    evidence_type: str | None
    raw: dict[str, Any]


@dataclass(frozen=True)
class NormalizedEvidenceInput:
    """Provider-neutral normalized input bundle for Guardian checks."""

    input_format: str
    source_path: str | None
    claimed_overall_ok: Any
    generated_at_utc: Any
    evidence_type: str | None
    git: dict[str, Any]
    ci: dict[str, Any]
    environment: dict[str, Any]
    benchmarks: list[NormalizedBenchmark]
    artifacts: list[dict[str, Any]]
    raw_metadata: dict[str, Any] = field(default_factory=dict)
    structural_issues: list[dict[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class AxisAssessment:
    """Independent assessment of one verification dimension."""

    status: str = "UNVERIFIED"
    summary: str = "This dimension was not assessed."
    codes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class AssessmentSummary:
    """Separate integrity, numerical consistency, and completeness assessments."""

    evidence_integrity: AxisAssessment = field(default_factory=AxisAssessment)
    numerical_consistency: AxisAssessment = field(default_factory=AxisAssessment)
    evidence_completeness: AxisAssessment = field(default_factory=AxisAssessment)


@dataclass(frozen=True)
class GuardianReport:
    """Complete read-only verification report produced by GK Guardian."""

    guardian_schema_version: str
    input_format: str
    source_path: str | None
    verdict: str
    claimed_overall_ok: bool | None
    independent_math_ok: bool
    evidence_classification: EvidenceClassification
    benchmarks: list[BenchmarkVerification]
    provenance: list[ProvenanceCheck]
    artifacts: list[ArtifactAuditEntry]
    passed: list[Finding]
    failed: list[Finding]
    missing: list[Finding]
    human_review: list[Finding]
    limitations: list[str]
    assessment: AssessmentSummary = field(default_factory=AssessmentSummary)
    policy_version: str | None = None
    policy_sha256: str | None = None
    acceptance_criteria_source: str = "exporter"
    vv_activity: str | None = None
    traceability: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize the report to a plain JSON-compatible dictionary."""
        data = asdict(self)
        # Preserve the serialized shape of existing equality comparisons.
        for benchmark in data.get("benchmarks", []):
            for metric in benchmark.get("metrics", []):
                if metric.get("comparison_mode") == "equality" and not metric.get("comparison"):
                    metric.pop("comparison_mode", None)
                    metric.pop("comparison", None)
        return data
