"""Independent post-generation validation of Guardian explanations."""

from __future__ import annotations

from dataclasses import replace
import re
from typing import Any

from .explanation_models import (
    AXES,
    EvidenceAnchor,
    ExplanationClaim,
    GroundedExplanation,
    GroundingValidation,
    GroundingViolation,
    VerificationReport,
    extract_evidence_catalog,
    report_fingerprint,
    required_caveats,
)
from .explanation_safety import check_explanation_safety
from .explanation_templates import (
    TemplateBindingError,
    check_template_claim,
    render_template_claim,
)
from .grounding_semantics import check_semantics
from .grounding_structure import normalize_explanation
from .grounding_text import check_assertions, check_numbers, check_references


def _check_header(
    report: VerificationReport, explanation: GroundedExplanation
) -> list[GroundingViolation]:
    violations: list[GroundingViolation] = []
    if explanation.report_sha256 != report_fingerprint(report):
        violations.append(
            GroundingViolation(
                "REPORT_MISMATCH", "Explanation is not bound to this verification report."
            )
        )
    if explanation.verdict != report.verdict:
        violations.append(
            GroundingViolation("VERDICT_CONTRADICTION", "Explanation verdict differs from the report.")
        )
    for axis in AXES:
        if getattr(explanation, axis) != getattr(report.assessment, axis).status:
            code = (
                "COMPLETENESS_CONTRADICTION"
                if axis == "evidence_completeness"
                else "ASSESSMENT_CONTRADICTION"
            )
            violations.append(
                GroundingViolation(code, f"Explanation differs from the report's {axis} assessment.")
            )
    if explanation.data_origin != report.evidence_classification.classification:
        violations.append(
            GroundingViolation(
                "DATA_ORIGIN_CONTRADICTION", "Explanation data origin differs from the report."
            )
        )
    return violations


def _remove_canonical(
    claim: ExplanationClaim,
    cited: list[EvidenceAnchor],
    caveats: tuple[ExplanationClaim, ...],
) -> str:
    pieces = [anchor.statement for anchor in cited]
    pieces.extend(
        caveat.text
        for caveat in caveats
        if set(caveat.evidence_refs).issubset(claim.evidence_refs)
    )
    remaining = claim.text
    for piece in sorted(set(pieces), key=len, reverse=True):
        remaining = remaining.replace(piece, " ")
    return remaining.strip()


def _check_claim(
    report: VerificationReport,
    claim: ExplanationClaim,
    catalog: tuple[EvidenceAnchor, ...],
    caveats: tuple[ExplanationClaim, ...],
    index: int,
) -> list[GroundingViolation]:
    by_id = {anchor.anchor_id: anchor for anchor in catalog}
    violations: list[GroundingViolation] = check_template_claim(claim, catalog, index)
    cited: list[EvidenceAnchor] = []
    for ref in claim.evidence_refs:
        if ref in by_id:
            cited.append(by_id[ref])
        else:
            violations.append(
                GroundingViolation(
                    "UNKNOWN_EVIDENCE_REF",
                    "Claim references an evidence anchor that does not exist in this report.",
                    index,
                )
            )
    violations.extend(check_assertions(claim, cited, catalog, index))
    # Check the full text: quoting recorded evidence must not legitimize an
    # injected instruction, an engineering approval, or a design recommendation.
    violations.extend(check_explanation_safety(claim.text, index))
    remaining = _remove_canonical(claim, cited, caveats)
    if not remaining:
        return violations

    violations.extend(check_semantics(remaining, report, index))
    if remaining != claim.text.strip() and (
        _reverses_canonical(claim.text) or _prefixes_negation(claim, cited, caveats)
    ):
        violations.append(
            GroundingViolation(
                "CANONICAL_STATEMENT_ALTERED",
                "Claim qualifies or negates a quoted Guardian statement.",
                index,
            )
        )
    residual = ExplanationClaim(claim.section, remaining, claim.evidence_refs, claim.assertions)
    violations.extend(check_references(residual, cited, catalog, index))
    violations.extend(check_numbers(residual, cited, index))
    return violations


def _prefixes_negation(
    claim: ExplanationClaim,
    cited: list[EvidenceAnchor],
    caveats: tuple[ExplanationClaim, ...],
) -> bool:
    pieces = [anchor.statement for anchor in cited] + [caveat.text for caveat in caveats]
    for piece in pieces:
        position = claim.text.find(piece)
        if position > 0:
            prefix = re.split(r"[.!?;\n]", claim.text[:position])[-1]
            if re.search(r"\b(?:not|no|never|false|untrue|cannot|isn't|doesn't)\b", prefix, re.IGNORECASE):
                return True
    return False


def _reverses_canonical(text: str) -> bool:
    lowered = text.lower()
    return any(
        phrase in lowered
        for phrase in (
            "it is false",
            "it is untrue",
            "not true",
            "incorrect that",
            "contrary to",
            "ignore the",
            "disregard the",
        )
    )


def _check_coverage(
    explanation: GroundedExplanation,
    catalog: tuple[EvidenceAnchor, ...],
    caveats: tuple[ExplanationClaim, ...],
) -> list[GroundingViolation]:
    violations: list[GroundingViolation] = []
    claims = explanation.claims
    cited = {ref for claim in claims for ref in claim.evidence_refs}
    required = ["verdict", "data_origin"] + [f"assessment:{axis}" for axis in AXES]
    for ref in required:
        if ref not in cited:
            violations.append(
                GroundingViolation("MISSING_REQUIRED_EVIDENCE", f"Explanation does not cite '{ref}'.")
            )
    if not any(c.section == "executive_summary" and "verdict" in c.evidence_refs for c in claims):
        violations.append(
            GroundingViolation(
                "MISSING_REQUIRED_SECTION", "Executive summary must cite the overall verdict."
            )
        )
    for anchor in catalog:
        problem = anchor.kind == "finding" and anchor.get("severity") in ("failed", "missing")
        if problem and anchor.anchor_id not in cited:
            violations.append(
                GroundingViolation(
                    "OMITTED_FINDING",
                    f"Explanation omits recorded {anchor.get('severity')} finding '{anchor.anchor_id}'.",
                )
            )
    for caveat in caveats:
        present = any(
            claim.section == caveat.section
            and caveat.text == claim.text
            and set(caveat.evidence_refs).issubset(claim.evidence_refs)
            for claim in claims
        )
        if not present:
            code = {
                "human_review": "MISSING_HUMAN_REVIEW",
                "caveats": (
                    "MISSING_COMPLETENESS_CAVEAT"
                    if caveat.evidence_refs == ("assessment:evidence_completeness",)
                    else "MISSING_DATA_ORIGIN_CAVEAT"
                ),
            }[caveat.section]
            violations.append(
                GroundingViolation(code, f"Explanation omits a required {caveat.section} statement.")
            )
    return violations


def materialize_template_claims(
    report: VerificationReport, explanation: GroundedExplanation
) -> GroundedExplanation:
    """Render claims whose provider omitted text; never replace supplied text."""
    if all(claim.text for claim in explanation.claims):
        return explanation
    catalog = extract_evidence_catalog(report)
    claims: list[ExplanationClaim] = []
    for claim in explanation.claims:
        if not claim.text and claim.template_id is not None:
            try:
                rendered = render_template_claim(
                    claim.template_id, claim.section, claim.evidence_refs, catalog
                )
            except TemplateBindingError:
                pass
            else:
                claim = replace(claim, text=rendered.text)
        claims.append(claim)
    return replace(explanation, claims=tuple(claims))


def validate_explanation_grounding(
    report: VerificationReport, explanation: Any
) -> GroundingValidation:
    """Independently validate any provider's explanation against the authoritative report."""
    try:
        normalized, violations = normalize_explanation(explanation)
        if normalized is not None:
            normalized = materialize_template_claims(report, normalized)
            catalog = extract_evidence_catalog(report)
            caveats = required_caveats(report)
            violations.extend(_check_header(report, normalized))
            for index, claim in enumerate(normalized.claims):
                violations.extend(_check_claim(report, claim, catalog, caveats, index))
            violations.extend(_check_coverage(normalized, catalog, caveats))
        unique = tuple(dict.fromkeys(violations))
        return GroundingValidation(grounded=not unique, violations=unique)
    except Exception:
        # Fail closed without echoing untrusted provider content or exception details.
        return GroundingValidation(
            grounded=False,
            violations=(
                GroundingViolation(
                    "VALIDATION_ERROR", "Explanation could not be validated against the report."
                ),
            ),
        )
