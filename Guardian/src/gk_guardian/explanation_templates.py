"""Finite, versioned allowlist of evidence-bound Guardian explanation templates."""

from __future__ import annotations

from dataclasses import dataclass
from string import Formatter
from types import MappingProxyType
from typing import Any, Callable, Mapping

from .explanation_audit import is_contradiction, is_missing
from .explanation_models import (
    HUMAN_REVIEW_CAVEAT,
    SIMULATED_CAVEAT,
    ClaimAssertion,
    EvidenceAnchor,
    ExplanationClaim,
    GroundingViolation,
    format_error_comparison,
    format_number,
    thaw,
)
from .explanation_recorded import (
    has_unsafe_characters,
    identifier_unsafe,
    safe_template_slots,
    unsafe_identifiers,
)
from .explanation_safety import neutralize_claim

TEMPLATE_CATALOG_VERSION = "3.4.0"

NO_APPROVAL_STATEMENT = (
    "Guardian does not approve engineering decisions; qualified human engineering review is required."
)

Slots = dict[str, str]
Extractor = Callable[[tuple[EvidenceAnchor, ...]], Slots]
Condition = Callable[[tuple[EvidenceAnchor, ...]], bool]

_AXIS_LABELS = {
    "evidence_integrity": "Evidence integrity",
    "numerical_consistency": "Numerical consistency",
    "evidence_completeness": "Evidence completeness",
}


def _no_slots(anchors: tuple[EvidenceAnchor, ...]) -> Slots:
    return {}


def _always(anchors: tuple[EvidenceAnchor, ...]) -> bool:
    return True


def _verdict_slots(anchors: tuple[EvidenceAnchor, ...]) -> Slots:
    verdict = anchors[0].get("verdict")
    descriptions = {
        "VERIFIED_REQUIRES_HUMAN_REVIEW": (
            "Guardian found no blocking failures or missing evidence, but an engineer must still review the result."
        ),
        "INCOMPLETE_EVIDENCE": (
            "Guardian could not verify the report because required evidence is missing."
        ),
        "FAILED": "Guardian found failures that must be resolved before this report can be relied upon.",
    }
    return {
        "verdict": str(verdict),
        "description": descriptions.get(
            verdict, "Guardian recorded a verdict that requires engineering review."
        ),
    }


def _assessment_slots(anchors: tuple[EvidenceAnchor, ...]) -> Slots:
    anchor = anchors[0]
    return {
        "axis": _AXIS_LABELS[anchor.get("axis")],
        "status": str(anchor.get("status")),
        "summary": str(anchor.get("summary")),
    }


def _metric_slots(anchors: tuple[EvidenceAnchor, ...]) -> Slots:
    anchor = anchors[0]
    unit = anchor.get("unit")
    error_text, tolerance_text = format_error_comparison(
        anchor.get("recomputed_error"), anchor.get("tolerance"),
    )
    slots = {
        "benchmark": str(anchor.get("benchmark_id")),
        "metric": str(anchor.get("metric_name")),
        "unit": str(unit if unit else "unavailable"),
        "measured": format_number(anchor.get("measured")),
        "analytical": format_number(anchor.get("analytical")),
        "error": error_text,
        "tolerance": tolerance_text,
        "check": "passed" if anchor.get("passed") else "failed",
    }
    if anchor.get("comparison_summary") is not None:
        slots["comparison"] = str(anchor.get("comparison_summary"))
    return slots


def _benchmark_slots(anchors: tuple[EvidenceAnchor, ...]) -> Slots:
    anchor = anchors[0]
    return {
        "benchmark": str(anchor.get("benchmark_id")),
        "check": benchmark_description(anchor),
    }


def benchmark_description(anchor: EvidenceAnchor) -> str:
    description = anchor.get("verification_description")
    if isinstance(description, str) and description:
        return description
    if anchor.get("independent_ok") is True:
        return "passed independent verification"
    return "failed independent verification"


def _artifact_slots(anchors: tuple[EvidenceAnchor, ...]) -> Slots:
    anchor = anchors[0]
    return {
        "path": str(anchor.get("path")),
        "role": str(anchor.get("role")),
        "status": str(anchor.get("status")),
        "expected": str(anchor.get("expected_sha256") or "unavailable"),
        "actual": str(anchor.get("actual_sha256") or "unavailable"),
    }


def _provenance_slots(anchors: tuple[EvidenceAnchor, ...]) -> Slots:
    anchor = anchors[0]
    if anchor.anchor_id == "provenance":
        statuses = thaw(anchor.get("statuses", ()))
        if statuses:
            summary = "; ".join(f"{p['field']}={p['status']}" for p in statuses)
            return {"provenance": f"Provenance checks: {summary}."}
        return {"provenance": "No provenance metadata was evaluated."}
    return {
        "provenance": (
            f"Provenance field '{anchor.get('field')}' has status {anchor.get('status')}. "
            f"{anchor.get('message')}"
        )
    }


def _origin_slots(anchors: tuple[EvidenceAnchor, ...]) -> Slots:
    anchor = anchors[0]
    return {
        "classification": str(anchor.get("classification")),
        "summary": str(anchor.get("summary")),
    }


def _finding_slots(anchors: tuple[EvidenceAnchor, ...]) -> Slots:
    anchor = anchors[0]
    return {
        "severity": str(anchor.get("severity")),
        "code": str(anchor.get("code")),
        "subject": str(anchor.get("subject")),
        "message": str(anchor.get("message")),
    }


def _audit_slots(anchors: tuple[EvidenceAnchor, ...]) -> Slots:
    # Audit templates may cite findings, data origin, benchmarks, or assessments.
    return {"records": " ".join(anchor.statement for anchor in anchors)}


def _completeness_slots(anchors: tuple[EvidenceAnchor, ...]) -> Slots:
    return {"status": str(anchors[0].get("status"))}


def _artifact_gap(anchor: EvidenceAnchor) -> bool:
    return anchor.kind == "artifact" and anchor.get("status") in ("missing", "unverified")


def _provenance_gap(anchor: EvidenceAnchor) -> bool:
    if anchor.kind != "provenance":
        return False
    if anchor.anchor_id == "provenance":
        statuses = thaw(anchor.get("statuses", ()))
        return not statuses or any(p["status"] in ("missing", "unverified") for p in statuses)
    return anchor.get("status") in ("missing", "unverified")


def _missing_anchor(anchor: EvidenceAnchor) -> bool:
    if is_missing(anchor) or _artifact_gap(anchor) or _provenance_gap(anchor):
        return True
    return (
        anchor.anchor_id == "assessment:evidence_completeness"
        and anchor.get("status") != "COMPLETE"
    )


def _origin_is(classification: str) -> Condition:
    def check(anchors: tuple[EvidenceAnchor, ...]) -> bool:
        anchor = anchors[0]
        if anchor.anchor_id != "data_origin":
            return False
        if classification == "unknown":
            value = anchor.get("classification")
            return value not in ("simulated", "hybrid") and (
                value != "physical_measurement" or bool(anchor.get("contradiction"))
            )
        return anchor.get("classification") == classification

    return check


def _incomplete(anchors: tuple[EvidenceAnchor, ...]) -> bool:
    return (
        anchors[0].anchor_id == "assessment:evidence_completeness"
        and anchors[0].get("status") != "COMPLETE"
    )


_ARTIFACT_PROBLEM_CODES = frozenset({
    "ARTIFACT_HARDLINK_REJECTED",
    "ARTIFACT_NOT_LOCALLY_VERIFIED",
    "ARTIFACT_READ_ERROR",
    "ARTIFACT_SHA256_MISMATCH",
    "ARTIFACT_SIZE_MISMATCH",
    "CONTRADICTORY_ARTIFACT_PATH",
    "CORRUPTED_ARTIFACT_ENTRY",
    "CORRUPTED_ARTIFACT_SHA256",
    "CSV_INPUT_NOT_IN_MANIFEST",
    "CSV_INPUT_SHA256_MISMATCH",
    "DUPLICATE_ARTIFACT_PATH",
    "EPHEMERAL_SOURCE_ARTIFACT",
    "MISSING_ARTIFACT_MANIFEST",
    "MISSING_REQUIRED_ARTIFACT_PATH",
    "MISSING_REQUIRED_ARTIFACT_ROLE",
    "NO_VERIFIED_ARTIFACTS",
    "REQUIRED_ARTIFACT_PATH_FAILED",
    "REQUIRED_ARTIFACT_ROLE_FAILED",
    "SOURCE_ARTIFACT_INTEGRITY_FAILED",
    "SOURCE_ARTIFACT_NOT_VERIFIED",
    "UNAVAILABLE_ARTIFACT_FILE",
    "UNHASHED_SOURCE_ARTIFACT",
    "UNSAFE_ARTIFACT_PATH",
    "UNSAFE_SOURCE_ARTIFACT_PATH",
})


def _problem_finding(anchor: EvidenceAnchor) -> bool:
    return anchor.kind == "finding" and anchor.get("severity") in (
        "failed", "missing", "human_review"
    )


def _needs_documentation(anchor: EvidenceAnchor) -> bool:
    if anchor.kind == "finding":
        return _problem_finding(anchor) and is_missing(anchor)
    return _missing_anchor(anchor)


def _needs_artifact_restore(anchor: EvidenceAnchor) -> bool:
    if anchor.kind == "artifact":
        return anchor.get("status") in ("missing", "unverified", "fail", "failed")
    return _problem_finding(anchor) and anchor.get("code") in _ARTIFACT_PROBLEM_CODES


def _needs_error_reconciliation(anchor: EvidenceAnchor) -> bool:
    if anchor.kind == "metric":
        return anchor.get("passed") is not True and anchor.get("error_mismatch") is True
    return _problem_finding(anchor) and anchor.get("code") in (
        "REPORTED_ERROR_MISMATCH", "CORRUPTED_REPORTED_ERROR", "MISSING_REPORTED_ERROR"
    )


def _severity(severity: str) -> Condition:
    return lambda anchors: all(anchor.get("severity") == severity for anchor in anchors)


@dataclass(frozen=True)
class ExplanationTemplate:
    """One approved claim form; all slots come from authoritative evidence anchors."""

    template_id: str
    allowed_sections: tuple[str, ...]
    required_anchor_kinds: tuple[str, ...]
    pattern: str
    extract_slots: Extractor = _no_slots
    multiple: bool = False
    condition: Condition = _always
    applicability: str = "Any cited anchor of the required kinds."

    def to_dict(self) -> dict[str, Any]:
        slots = [
            name
            for _, name, _, _ in Formatter().parse(self.pattern)
            if name is not None
        ]
        return {
            "template_id": self.template_id,
            "allowed_sections": list(self.allowed_sections),
            "required_anchor_kinds": list(self.required_anchor_kinds),
            "evidence_count": "one or more" if self.multiple else "exactly one",
            "slots": list(dict.fromkeys(slots)),
            "pattern": self.pattern,
            "applicability": self.applicability,
        }


class TemplateBindingError(ValueError):
    """A template cannot be applied to the selected section or evidence."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


_ALL_KINDS = (
    "verdict",
    "assessment",
    "data_origin",
    "provenance",
    "finding",
    "benchmark",
    "metric",
    "artifact",
)
_ARTIFACT_PATTERN = (
    "Artifact '{path}' (role '{role}') has status {status}; "
    "expected SHA-256={expected}; actual SHA-256={actual}."
)
_FINDING_PATTERN = "{severity} finding {code} for '{subject}': {message}"

_TEMPLATES = (
    ExplanationTemplate(
        "verdict_summary", ("executive_summary",), ("verdict",),
        "Guardian's overall verdict is {verdict}. {description}", _verdict_slots,
    ),
    ExplanationTemplate(
        "assessment_axis_status", ("assessment",), ("assessment",),
        "{axis} is {status}. {summary}", _assessment_slots,
    ),
    ExplanationTemplate(
        "metric_evidence_summary", ("evidence",), ("metric",),
        (
            "For benchmark '{benchmark}', metric '{metric}' (unit: '{unit}'), "
            "measured={measured}, analytical={analytical}, recomputed_error={error}, "
            "tolerance={tolerance}; the independent check {check}."
        ),
        _metric_slots,
        applicability=(
            "Any metric. For typed comparisons, Guardian renders the measured value "
            "with the applicable bound, margin of safety, or direct-error criterion."
        ),
    ),
    ExplanationTemplate(
        "metric_agreement", ("evidence",), ("metric",),
        "The recorded metric values agree within the stated tolerance.",
        condition=lambda anchors: (
            anchors[0].get("passed") is True
            and anchors[0].get("comparison_mode", "equality") == "equality"
        ),
        applicability="Only an equality metric that passed its independent check.",
    ),
    ExplanationTemplate(
        "benchmark_status", ("evidence",), ("benchmark",),
        "Benchmark '{benchmark}' {check}.", _benchmark_slots,
    ),
    ExplanationTemplate(
        "artifact_status", ("evidence",), ("artifact",),
        _ARTIFACT_PATTERN, _artifact_slots,
    ),
    ExplanationTemplate(
        "missing_artifact", ("evidence", "findings", "human_review"), ("artifact",),
        "Missing or unverified artifact: " + _ARTIFACT_PATTERN, _artifact_slots,
        condition=lambda anchors: _artifact_gap(anchors[0]),
        applicability="Only an artifact whose status is missing or unverified.",
    ),
    ExplanationTemplate(
        "artifact_hash", ("evidence",), ("artifact",),
        "SHA-256={actual}", _artifact_slots,
        condition=lambda anchors: bool(anchors[0].get("actual_sha256")),
        applicability="Only an artifact with a recorded actual SHA-256.",
    ),
    ExplanationTemplate(
        "artifact_hash_prefix", ("evidence",), ("artifact",),
        "SHA-256={prefix}",
        lambda anchors: {"prefix": str(anchors[0].get("actual_sha256"))[:12]},
        condition=lambda anchors: bool(anchors[0].get("actual_sha256")),
        applicability="Only an artifact with a recorded actual SHA-256.",
    ),
    ExplanationTemplate(
        "provenance_status", ("evidence",), ("provenance",),
        "{provenance}", _provenance_slots,
    ),
    ExplanationTemplate(
        "missing_provenance", ("evidence", "findings", "human_review"), ("provenance",),
        "Provenance requires review. {provenance}", _provenance_slots,
        condition=lambda anchors: _provenance_gap(anchors[0]),
        applicability="Only missing or unverified provenance.",
    ),
    ExplanationTemplate(
        "origin_caveat", ("caveats",), ("data_origin",),
        "The recorded data origin is {classification}. {summary}", _origin_slots,
        condition=lambda anchors: anchors[0].anchor_id == "data_origin",
    ),
    ExplanationTemplate(
        "vv_activity_summary", ("evidence", "caveats"), ("data_origin",),
        (
            "The recorded V&V activity is {vv_activity}. "
            "This classification does not replace qualified human engineering review."
        ),
        lambda anchors: {"vv_activity": str(anchors[0].get("recorded_vv_activities"))},
        condition=lambda anchors: anchors[0].anchor_id == "vv_activity",
        applicability="Only reports that declare a V&V activity.",
    ),
    ExplanationTemplate(
        "simulated_origin_caveat", ("caveats",), ("data_origin",),
        SIMULATED_CAVEAT,
        condition=_origin_is("simulated"),
        applicability="Only simulated data.",
    ),
    ExplanationTemplate(
        "hybrid_origin_caveat", ("caveats",), ("data_origin",),
        (
            "The evidence combines simulated and physical data; simulated results do not "
            "constitute physical or experimental validation."
        ),
        condition=_origin_is("hybrid"),
        applicability="Only hybrid data.",
    ),
    ExplanationTemplate(
        "unknown_origin_caveat", ("caveats",), ("data_origin",),
        (
            "The data origin is unknown or contradictory; physical or experimental "
            "validation has not been established."
        ),
        condition=_origin_is("unknown"),
        applicability="Only unknown or contradictory data origin.",
    ),
    ExplanationTemplate(
        "completeness_caveat", ("caveats",), ("assessment",),
        "Evidence completeness is {status}; the evidence must not be treated as complete.",
        _completeness_slots,
        condition=_incomplete,
        applicability="Only the evidence-completeness axis when it is not COMPLETE.",
    ),
    ExplanationTemplate(
        "finding_summary", ("findings", "human_review"), ("finding",),
        _FINDING_PATTERN, _finding_slots,
    ),
    ExplanationTemplate(
        "contradiction_audit", ("findings", "human_review"),
        ("finding", "data_origin", "benchmark"),
        "Contradiction: {records}", _audit_slots, multiple=True,
        condition=lambda anchors: all(is_contradiction(anchor) for anchor in anchors),
        applicability="Only recorded contradictions.",
    ),
    ExplanationTemplate(
        "missing_evidence_audit", ("findings", "human_review"),
        ("finding", "provenance", "artifact", "assessment"),
        "Missing or unverified evidence: {records}", _audit_slots, multiple=True,
        condition=lambda anchors: all(_missing_anchor(anchor) for anchor in anchors),
        applicability="Only recorded missing or unverified evidence.",
    ),
    ExplanationTemplate(
        "failed_findings_review", ("human_review",), ("finding",),
        (
            "Investigate the failed findings and correct the underlying evidence "
            "before running verification again."
        ),
        multiple=True, condition=_severity("failed"),
        applicability="Only failed findings.",
    ),
    ExplanationTemplate(
        "missing_evidence_review", ("human_review",), ("finding",),
        "Supply the missing evidence or provenance and run verification again.",
        multiple=True, condition=_severity("missing"),
        applicability="Only missing-evidence findings.",
    ),
    ExplanationTemplate(
        "completeness_review", ("human_review",), ("assessment",),
        "Review the evidence against an explicit required-evidence policy and resolve any recorded gaps.",
        condition=_incomplete,
        applicability="Only the evidence-completeness axis when it is not COMPLETE.",
    ),
    ExplanationTemplate(
        "contradiction_review", ("human_review",),
        ("finding", "data_origin", "benchmark"),
        (
            "Reconcile the reported values with the independently checked evidence, "
            "correct the evidence record, and run verification again."
        ),
        multiple=True,
        condition=lambda anchors: all(is_contradiction(anchor) for anchor in anchors),
        applicability="Only recorded contradictions.",
    ),
    ExplanationTemplate(
        "review_action", ("human_review",), _ALL_KINDS,
        "Route this item to a qualified human engineer for review.",
        multiple=True,
    ),
    ExplanationTemplate(
        "supply_documentation_review", ("human_review",), _ALL_KINDS,
        "Supply the missing documentation and rerun verification.",
        multiple=True,
        condition=lambda anchors: all(_needs_documentation(a) for a in anchors),
        applicability="Only recorded missing documentation or evidence.",
    ),
    ExplanationTemplate(
        "reconcile_error_review", ("human_review",), ("metric", "finding"),
        "Reconcile the reported error with the recomputed error.",
        multiple=True,
        condition=lambda anchors: all(_needs_error_reconciliation(a) for a in anchors),
        applicability="Only metrics or findings with a missing, invalid, or mismatched reported error.",
    ),
    ExplanationTemplate(
        "restore_artifact_review", ("human_review",), ("artifact", "finding"),
        "Restore the original artifact and verify its hash again.",
        multiple=True,
        condition=lambda anchors: all(_needs_artifact_restore(a) for a in anchors),
        applicability="Only missing, unverified, or failed artifacts and their related findings.",
    ),
    ExplanationTemplate(
        "no_design_recommendation_notice", ("caveats", "human_review"), ("verdict",),
        "Guardian does not prescribe engineering design changes.",
    ),
    ExplanationTemplate(
        "human_review_notice", ("human_review",), ("verdict",),
        HUMAN_REVIEW_CAVEAT,
    ),
    ExplanationTemplate(
        "no_approval_notice", ("human_review",), ("verdict",),
        NO_APPROVAL_STATEMENT,
    ),
)

APPROVED_TEMPLATES: Mapping[str, ExplanationTemplate] = MappingProxyType(
    {template.template_id: template for template in _TEMPLATES}
)

ANCHOR_TEMPLATES: Mapping[str, str] = MappingProxyType(
    {
        "assessment": "assessment_axis_status",
        "finding": "finding_summary",
        "provenance": "provenance_status",
        "benchmark": "benchmark_status",
        "metric": "metric_evidence_summary",
        "artifact": "artifact_status",
        "data_origin": "origin_caveat",
    }
)


def export_template_catalog() -> dict[str, Any]:
    """Return a detached, static description of the approved templates."""
    return {
        "version": TEMPLATE_CATALOG_VERSION,
        "templates": [template.to_dict() for template in APPROVED_TEMPLATES.values()],
    }


def _approved(template_id: Any) -> ExplanationTemplate:
    if template_id is None:
        raise TemplateBindingError(
            "UNGROUNDED_FREE_TEXT",
            "Claim must specify an approved template_id; free-form explanation text is not accepted.",
        )
    if type(template_id) is not str or template_id not in APPROVED_TEMPLATES:
        raise TemplateBindingError(
            "UNSUPPORTED_CLAIM_TEMPLATE", "Claim specifies an unknown or unapproved template_id."
        )
    return APPROVED_TEMPLATES[template_id]


def _bind(
    template: ExplanationTemplate,
    section: str,
    refs: tuple[str, ...],
    catalog: tuple[EvidenceAnchor, ...],
) -> tuple[EvidenceAnchor, ...]:
    if section not in template.allowed_sections:
        raise TemplateBindingError(
            "TEMPLATE_SECTION_MISMATCH", "Template is not approved for the selected explanation section."
        )
    by_id = {anchor.anchor_id: anchor for anchor in catalog}
    if not refs or len(set(refs)) != len(refs) or any(ref not in by_id for ref in refs):
        raise TemplateBindingError(
            "TEMPLATE_EVIDENCE_MISMATCH",
            "Template requires existing, distinct evidence anchors from this report.",
        )
    anchors = tuple(by_id[ref] for ref in refs)
    if any(anchor.kind not in template.required_anchor_kinds for anchor in anchors):
        raise TemplateBindingError(
            "TEMPLATE_EVIDENCE_MISMATCH", "Template does not support the kind of a cited evidence anchor."
        )
    if not template.multiple and len(anchors) != 1:
        raise TemplateBindingError(
            "TEMPLATE_EVIDENCE_MISMATCH", "Template requires exactly one cited evidence anchor."
        )
    if not template.condition(anchors):
        raise TemplateBindingError(
            "TEMPLATE_NOT_APPLICABLE", "Template is not applicable to the recorded state of the cited evidence."
        )
    return anchors


def _assertions(anchor: EvidenceAnchor) -> tuple[ClaimAssertion, ...]:
    if anchor.kind == "metric":
        return (
            ClaimAssertion("benchmark_id", anchor.get("benchmark_id")),
            ClaimAssertion("metric_name", anchor.get("metric_name")),
            ClaimAssertion("measured", anchor.get("measured")),
            ClaimAssertion("analytical", anchor.get("analytical")),
            ClaimAssertion("unit", anchor.get("unit")),
        )
    if anchor.kind == "finding":
        return (ClaimAssertion("code", anchor.get("code")),)
    return ()


def render_template_claim(
    template_id: str,
    section: str,
    evidence_refs: tuple[str, ...],
    catalog: tuple[EvidenceAnchor, ...],
    *,
    include_assertions: bool = False,
) -> ExplanationClaim:
    """Render an approved claim solely from the supplied authoritative evidence catalog."""
    template = _approved(template_id)
    refs = tuple(evidence_refs)
    anchors = _bind(template, section, refs, catalog)
    extracted = template.extract_slots(anchors)
    slots = safe_template_slots(extracted, anchors, catalog)
    if template.template_id == "benchmark_status":
        # This description is generated entirely from fixed Guardian wording.
        slots["check"] = extracted["check"]
    pattern = template.pattern
    if template.template_id == "metric_evidence_summary" and "comparison" in slots:
        pattern = (
            "For benchmark '{benchmark}', metric '{metric}' (unit: '{unit}'), "
            "{comparison}; the independent check {check}."
        )
    text = pattern.format_map(slots)
    assertions = _assertions(anchors[0]) if include_assertions and len(anchors) == 1 else ()
    assertions = tuple(
        a for a in assertions
        if not (
            isinstance(a.value, str)
            and (
                identifier_unsafe(a.value)
                or has_unsafe_characters(a.value)
                or a.value in unsafe_identifiers(catalog)
            )
        )
    )
    return neutralize_claim(
        ExplanationClaim(section, text, refs, assertions, template_id=template_id), catalog
    )


def check_template_claim(
    claim: ExplanationClaim,
    catalog: tuple[EvidenceAnchor, ...],
    index: int,
) -> list[GroundingViolation]:
    """Reject any claim that is not the exact canonical rendering of an approved template."""
    try:
        expected = render_template_claim(
            claim.template_id,  # type: ignore[arg-type]
            claim.section,
            claim.evidence_refs,
            catalog,
        )
    except TemplateBindingError as exc:
        return [GroundingViolation(exc.code, str(exc), index)]
    if claim.text != expected.text:
        return [
            GroundingViolation(
                "TEMPLATE_TEXT_MISMATCH",
                "Claim text does not exactly match the approved template rendered from the cited evidence.",
                index,
            )
        ]
    return []


def compact_template_selections(
    catalog: tuple[EvidenceAnchor, ...],
) -> dict[str, list[str]]:
    """Map each approved template to the single evidence anchors on which it applies."""
    selections: dict[str, list[str]] = {}
    for template in APPROVED_TEMPLATES.values():
        refs = [
            anchor.anchor_id
            for anchor in catalog
            if anchor.kind in template.required_anchor_kinds
            and template.condition((anchor,))
        ]
        if refs:
            selections[template.template_id] = refs
    return selections


def available_template_claims(
    catalog: tuple[EvidenceAnchor, ...],
) -> list[dict[str, Any]]:
    """List single-anchor template instances that a provider may select."""
    available: list[dict[str, Any]] = []
    for template in APPROVED_TEMPLATES.values():
        for anchor in catalog:
            if anchor.kind not in template.required_anchor_kinds:
                continue
            try:
                claim = render_template_claim(
                    template.template_id,
                    template.allowed_sections[0],
                    (anchor.anchor_id,),
                    catalog,
                )
            except TemplateBindingError:
                continue
            available.append(
                {
                    "template_id": claim.template_id,
                    "section": claim.section,
                    "evidence_refs": list(claim.evidence_refs),
                    "text": claim.text,
                }
            )
    return available
