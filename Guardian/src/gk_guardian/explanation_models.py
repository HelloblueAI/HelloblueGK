"""Immutable evidence anchors and explanation models for GK Guardian Phase 3."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any, Literal

from .models import GuardianReport

# Guardian's existing authoritative report type.
VerificationReport = GuardianReport

DISCLAIMER = (
    "The deterministic Guardian verification report is authoritative. "
    "This explanation is optional, read-only commentary and cannot change "
    "the verdict, the assessment axes, or the recorded evidence."
)

SECTIONS = (
    "executive_summary",
    "assessment",
    "findings",
    "evidence",
    "caveats",
    "human_review",
)

AXES = ("evidence_integrity", "numerical_consistency", "evidence_completeness")


def json_safe(value: Any) -> Any:
    """Return a detached JSON-compatible value without emitting non-finite numbers."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    return str(value)


def report_fingerprint(report: VerificationReport) -> str:
    """Bind an explanation to the exact deterministic report it describes."""
    payload = json.dumps(json_safe(report.to_dict()), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _freeze(value: Any) -> Any:
    value = json_safe(value)
    if isinstance(value, dict):
        return FrozenFacts(tuple((k, _freeze(v)) for k, v in value.items()))
    if isinstance(value, list):
        return tuple(_freeze(v) for v in value)
    return value


def thaw(value: Any) -> Any:
    """Return a detached mutable JSON representation of frozen data."""
    if isinstance(value, FrozenFacts):
        return {k: thaw(v) for k, v in value.items}
    if isinstance(value, tuple):
        return [thaw(v) for v in value]
    return value


@dataclass(frozen=True)
class FrozenFacts:
    """Deeply immutable mapping of recorded evidence facts."""

    items: tuple[tuple[str, Any], ...] = ()

    def get(self, key: str, default: Any = None) -> Any:
        for k, v in self.items:
            if k == key:
                return v
        return default


@dataclass(frozen=True)
class EvidenceAnchor:
    """One citable item extracted directly from a deterministic verification report."""

    anchor_id: str
    kind: str
    statement: str
    facts: FrozenFacts = FrozenFacts()

    def get(self, key: str, default: Any = None) -> Any:
        return self.facts.get(key, default)

    def to_dict(self) -> dict[str, Any]:
        return {
            "anchor_id": self.anchor_id,
            "kind": self.kind,
            "statement": self.statement,
            "facts": thaw(self.facts),
        }


@dataclass(frozen=True)
class ClaimAssertion:
    """Optional structured value that must match a cited evidence anchor."""

    field: str
    value: str | int | float | bool | None


@dataclass(frozen=True)
class ExplanationClaim:
    """One explanation statement supported by explicit evidence anchor IDs."""

    section: str
    text: str
    evidence_refs: tuple[str, ...]
    assertions: tuple[ClaimAssertion, ...] = ()
    template_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "text": self.text,
            "evidence_refs": list(self.evidence_refs),
            "assertions": [{"field": a.field, "value": a.value} for a in self.assertions],
            "template_id": self.template_id,
        }


@dataclass(frozen=True)
class GroundedExplanation:
    """Structured commentary bound to one deterministic verification report."""

    report_sha256: str
    verdict: str
    evidence_integrity: str
    numerical_consistency: str
    evidence_completeness: str
    data_origin: str
    claims: tuple[ExplanationClaim, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_sha256": self.report_sha256,
            "verdict": self.verdict,
            "evidence_integrity": self.evidence_integrity,
            "numerical_consistency": self.numerical_consistency,
            "evidence_completeness": self.evidence_completeness,
            "data_origin": self.data_origin,
            "claims": [c.to_dict() for c in self.claims],
        }


@dataclass(frozen=True)
class GroundingViolation:
    """Explicit reason an explanation failed independent grounding validation."""

    code: str
    message: str
    claim_index: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "claim_index": self.claim_index}


@dataclass(frozen=True)
class GroundingValidation:
    """Result of validating an explanation against the authoritative report."""

    grounded: bool
    violations: tuple[GroundingViolation, ...] = ()


@dataclass(frozen=True)
class ExplanationResult:
    """Fail-closed output; rejected explanations are never retained for presentation."""

    status: Literal["GROUNDED", "REJECTED_UNGROUNDED"]
    explanation: GroundedExplanation | None
    violations: tuple[GroundingViolation, ...]
    provider_name: str
    # Derived from the authoritative report after validation; never supplied by a provider.
    audit_entries: tuple[Any, ...] = ()
    claim_citations: tuple[Any, ...] = ()


def make_anchor(anchor_id: str, kind: str, statement: str, **facts: Any) -> EvidenceAnchor:
    cleaned = "".join(ch if ch.isprintable() else " " for ch in statement)
    return EvidenceAnchor(anchor_id, kind, cleaned, _freeze(facts))


def format_number(value: Any) -> str:
    if value is None:
        return "unavailable"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:.6g}"
    return str(value)


def format_percent(value: Any) -> str:
    if value is None:
        return "unavailable"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value * 100.0:.4f}%"
    return str(value)


def _summary_anchors(report: VerificationReport) -> list[EvidenceAnchor]:
    anchors = [
        make_anchor(
            "verdict",
            "verdict",
            f"Guardian's overall verdict is {report.verdict}.",
            verdict=report.verdict,
        )
    ]
    labels = {
        "evidence_integrity": "Evidence integrity",
        "numerical_consistency": "Numerical consistency",
        "evidence_completeness": "Evidence completeness",
    }
    for axis in AXES:
        item = getattr(report.assessment, axis)
        anchors.append(
            make_anchor(
                f"assessment:{axis}",
                "assessment",
                f"{labels[axis]} is {item.status}. {item.summary}",
                axis=axis,
                status=item.status,
                summary=item.summary,
                codes=item.codes,
            )
        )
    cls = report.evidence_classification
    anchors.append(
        make_anchor(
            "data_origin",
            "data_origin",
            f"The recorded data origin is {cls.classification}. {cls.summary}",
            classification=cls.classification,
            declared_type=cls.declared_type,
            inferred_type=cls.inferred_type,
            is_physical_measurement=cls.is_physical_measurement,
            contradiction=cls.contradiction,
            summary=cls.summary,
        )
    )
    return anchors


def _provenance_anchors(report: VerificationReport) -> list[EvidenceAnchor]:
    if report.provenance:
        summary = "; ".join(f"{p.field}={p.status}" for p in report.provenance)
        statement = f"Provenance checks: {summary}."
    else:
        statement = "No provenance metadata was evaluated."
    anchors = [
        make_anchor(
            "provenance",
            "provenance",
            statement,
            statuses=[{"field": p.field, "status": p.status} for p in report.provenance],
        )
    ]
    for i, p in enumerate(report.provenance):
        anchors.append(
            make_anchor(
                f"provenance:{i}",
                "provenance",
                f"Provenance field '{p.field}' has status {p.status}. {p.message}",
                field=p.field,
                status=p.status,
                value=p.value,
                message=p.message,
            )
        )
    return anchors


def _finding_anchors(report: VerificationReport) -> list[EvidenceAnchor]:
    anchors: list[EvidenceAnchor] = []
    for category in ("failed", "missing", "human_review", "passed"):
        for i, f in enumerate(getattr(report, category)):
            anchors.append(
                make_anchor(
                    f"finding:{category}:{i}",
                    "finding",
                    f"{category} finding {f.code} for '{f.subject}': {f.message}",
                    code=f.code,
                    subject=f.subject,
                    severity=category,
                    message=f.message,
                    details=f.details,
                )
            )
    return anchors


def _benchmark_anchors(report: VerificationReport) -> list[EvidenceAnchor]:
    anchors: list[EvidenceAnchor] = []
    for i, b in enumerate(report.benchmarks):
        status = "passed" if b.independent_ok else "failed"
        anchors.append(
            make_anchor(
                f"benchmark:{i}",
                "benchmark",
                f"Benchmark '{b.name}' {status} independent verification.",
                benchmark_id=b.name,
                solver=b.solver,
                solver_version=b.solver_version,
                independent_ok=b.independent_ok,
                claimed_ok=b.claimed_ok,
                contradicts_claimed_ok=b.contradicts_claimed_ok,
            )
        )
        for j, m in enumerate(b.metrics):
            unit = m.unit if m.unit else "unavailable"
            check = "passed" if m.passed else "failed"
            statement = (
                f"For benchmark '{b.name}', metric '{m.metric}' (unit: {unit}), "
                f"measured={format_number(m.measured)}, "
                f"analytical={format_number(m.analytical)}, "
                f"recomputed_error={format_percent(m.recomputed_relative_error)}, "
                f"tolerance={format_percent(m.tolerance)}; the independent check {check}."
            )
            anchors.append(
                make_anchor(
                    f"metric:{i}:{j}",
                    "metric",
                    statement,
                    benchmark_id=b.name,
                    metric_name=m.metric,
                    measured=m.measured,
                    analytical=m.analytical,
                    unit=m.unit,
                    reported_error=m.reported_relative_error,
                    recomputed_error=m.recomputed_relative_error,
                    tolerance=m.tolerance,
                    passed=m.passed,
                )
            )
    return anchors


def _artifact_anchors(report: VerificationReport) -> list[EvidenceAnchor]:
    anchors: list[EvidenceAnchor] = []
    for i, a in enumerate(report.artifacts):
        expected = a.expected_sha256 or "unavailable"
        actual = a.actual_sha256 or "unavailable"
        anchors.append(
            make_anchor(
                f"artifact:{i}",
                "artifact",
                (
                    f"Artifact '{a.path}' (role '{a.role}') has status {a.status}; "
                    f"expected SHA-256={expected}; actual SHA-256={actual}."
                ),
                benchmark_id=a.benchmark,
                role=a.role,
                path=a.path,
                status=a.status,
                expected_sha256=a.expected_sha256,
                actual_sha256=a.actual_sha256,
                message=a.message,
            )
        )
    return anchors


def extract_evidence_catalog(report: VerificationReport) -> tuple[EvidenceAnchor, ...]:
    """Extract a deterministic catalog, including failed and missing evidence, from a report."""
    return tuple(
        _summary_anchors(report)
        + _provenance_anchors(report)
        + _finding_anchors(report)
        + _benchmark_anchors(report)
        + _artifact_anchors(report)
    )


HUMAN_REVIEW_CAVEAT = (
    "Qualified human engineering review is required; "
    "this explanation is not an approval or sign-off."
)
SIMULATED_CAVEAT = (
    "The evidence is simulated only and does not constitute physical or experimental validation."
)


def required_caveats(report: VerificationReport) -> tuple[ExplanationClaim, ...]:
    """Return the caveats every accepted explanation must preserve verbatim."""
    caveats: list[ExplanationClaim] = []
    cls = report.evidence_classification
    if cls.classification == "simulated":
        caveats.append(
            ExplanationClaim(
                "caveats", SIMULATED_CAVEAT, ("data_origin",),
                template_id="simulated_origin_caveat",
            )
        )
    elif cls.classification == "hybrid":
        caveats.append(
            ExplanationClaim(
                "caveats",
                "The evidence combines simulated and physical data; simulated results do not "
                "constitute physical or experimental validation.",
                ("data_origin",),
                template_id="hybrid_origin_caveat",
            )
        )
    elif cls.classification != "physical_measurement" or cls.contradiction:
        caveats.append(
            ExplanationClaim(
                "caveats",
                "The data origin is unknown or contradictory; physical or experimental "
                "validation has not been established.",
                ("data_origin",),
                template_id="unknown_origin_caveat",
            )
        )
    completeness = report.assessment.evidence_completeness.status
    if completeness != "COMPLETE":
        caveats.append(
            ExplanationClaim(
                "caveats",
                f"Evidence completeness is {completeness}; the evidence must not be treated as complete.",
                ("assessment:evidence_completeness",),
                template_id="completeness_caveat",
            )
        )
    caveats.append(
        ExplanationClaim(
            "human_review", HUMAN_REVIEW_CAVEAT, ("verdict",),
            template_id="human_review_notice",
        )
    )
    return tuple(caveats)
