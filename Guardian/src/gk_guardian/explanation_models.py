"""Immutable evidence anchors and explanation models for GK Guardian Phase 3."""

from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
import math
import re
from typing import Any, Literal

from .models import GuardianReport
from .numeric_precision import errors_disagree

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
    # Recorded identifiers that contradict this report; not exported as separate data.
    contextual_unsafe: tuple[str, ...] = ()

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


def format_error_comparison(error: Any, tolerance: Any) -> tuple[str, str]:
    """Increase precision when default percentage rounding hides a comparison difference."""
    default = (format_percent(error), format_percent(tolerance))
    numeric = all(
        isinstance(v, (int, float)) and not isinstance(v, bool)
        for v in (error, tolerance)
    )
    if not numeric or error == tolerance:
        return default
    try:
        left, right = float(error) * 100.0, float(tolerance) * 100.0
    except OverflowError:
        return default
    if not (math.isfinite(left) and math.isfinite(right)):
        return default
    if _same_order(left, right, default):
        return default
    for digits in range(5, 13):
        pair = (f"{left:.{digits}f}%", f"{right:.{digits}f}%")
        if _same_order(left, right, pair):
            return pair
    return _scientific_percentages(left, right)


def _same_order(left: float, right: float, pair: tuple[str, str]) -> bool:
    a, b = float(pair[0][:-1]), float(pair[1][:-1])
    return (a > b) == (left > right) and (a < b) == (left < right)


def _scientific_percentages(left: float, right: float) -> tuple[str, str]:
    for digits in range(6, 18):
        pair = (f"{left:.{digits}e}%", f"{right:.{digits}e}%")
        if _same_order(left, right, pair):
            return pair
    return repr(left) + "%", repr(right) + "%"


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
    if report.vv_activity is not None:
        activities = [
            {"benchmark_index": i, "vv_activity": b.vv_activity}
            for i, b in enumerate(report.benchmarks)
        ]
        recorded = ", ".join(
            dict.fromkeys(b.vv_activity or "not declared" for b in report.benchmarks)
        ) or report.vv_activity
        anchors.append(
            make_anchor(
                "vv_activity",
                "data_origin",
                f"The recorded V&V activity is {recorded}.",
                vv_activity=report.vv_activity,
                recorded_vv_activities=recorded,
                benchmark_vv_activities=activities,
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


def _error_mismatch(metric: Any) -> bool:
    reported, recomputed = metric.reported_relative_error, metric.recomputed_relative_error
    numeric = all(
        isinstance(v, (int, float)) and not isinstance(v, bool)
        for v in (reported, recomputed)
    )
    if numeric:
        try:
            if math.isfinite(reported) and math.isfinite(recomputed):
                if errors_disagree(
                    float(reported), float(recomputed),
                    measured=metric.measured, analytical=metric.analytical,
                ):
                    return True
        except OverflowError:
            return True
    return any("relative_error" in str(issue) for issue in metric.issues)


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
            error_text, tolerance_text = format_error_comparison(
                m.recomputed_relative_error, m.tolerance
            )
            statement = (
                f"For benchmark '{b.name}', metric '{m.metric}' (unit: '{unit}'), "
                f"measured={format_number(m.measured)}, "
                f"analytical={format_number(m.analytical)}, "
                f"recomputed_error={error_text}, "
                f"tolerance={tolerance_text}; the independent check {check}."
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
                    error_mismatch=_error_mismatch(m),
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


def _recorded_identifier_values(report: VerificationReport) -> set[str]:
    values: set[Any] = set()
    for benchmark in report.benchmarks:
        values.update((benchmark.name, benchmark.solver, benchmark.solver_version))
        for metric in benchmark.metrics:
            values.update((metric.metric, metric.unit))
    for artifact in report.artifacts:
        values.update((artifact.benchmark, artifact.path, artifact.role))
    for provenance in report.provenance:
        values.update((provenance.field,))
        if isinstance(provenance.value, str):
            values.add(provenance.value)
    return {value for value in values if isinstance(value, str) and value}


def extract_evidence_catalog(report: VerificationReport) -> tuple[EvidenceAnchor, ...]:
    """Extract a deterministic catalog, including failed and missing evidence, from a report."""
    from .grounding_semantics import check_semantics

    anchors = (
        _summary_anchors(report)
        + _provenance_anchors(report)
        + _finding_anchors(report)
        + _benchmark_anchors(report)
        + _artifact_anchors(report)
    )
    contradictory: set[str] = set()
    for value in _recorded_identifier_values(report):
        if len(value) > 2048:
            continue
        cleaned = "".join(ch if ch.isprintable() else " " for ch in value)
        separated = re.sub(r"[_-]+", " ", cleaned)
        if any(check_semantics(text, report, 0) for text in dict.fromkeys((value, cleaned, separated))):
            contradictory.update((value, cleaned))
    if contradictory:
        anchors[0] = replace(anchors[0], contextual_unsafe=tuple(sorted(contradictory)))
    return tuple(anchors)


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
