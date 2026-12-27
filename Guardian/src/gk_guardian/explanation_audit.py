"""Deterministic, cited audit groupings for Guardian explanations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .explanation_models import (
    EvidenceAnchor,
    ExplanationClaim,
    VerificationReport,
    extract_evidence_catalog,
)
from .explanation_recorded import (
    RECORDED_WITHHELD,
    anchor_recorded_unsafe,
    identifier_unsafe,
    safe_anchor_statement,
)
from .explanation_safety import scan_report

AUDIT_GROUPS = (
    ("missing_evidence", "Missing Documentation and Evidence"),
    ("contradictions", "Contradictions"),
    ("human_review", "Items Requiring Human Engineering Review"),
)

_CONTRADICTION_CODES = frozenset(
    {
        "CONFLICTING_CSV_METADATA",
        "REPORTED_ERROR_MISMATCH",
        "DECOMPOSITION_MISMATCH",
        "UNIT_CONFLICT",
        "POLICY_EVIDENCE_TYPE_MISMATCH",
        "ARTIFACT_SHA256_MISMATCH",
        "ARTIFACT_SIZE_MISMATCH",
        "CSV_INPUT_SHA256_MISMATCH",
        "SOURCE_ARTIFACT_INTEGRITY_FAILED",
    }
)
_POLICY_GAPS = frozenset(
    {
        "NO_REQUIRED_EVIDENCE_POLICY",
        "EMPTY_REQUIRED_EVIDENCE_POLICY",
        "INVALID_POLICY",
        "UNVERIFIED_POLICY_REQUIREMENT",
        "HUMAN_REVIEW_UNVERIFIED_POLICY_REQUIREMENT",
    }
)

_SUPPLY = "Supply the missing documentation, provenance, or evidence and run verification again."
_RECONCILE = (
    "Reconcile the reported values with the independently checked evidence, "
    "correct the evidence record, and run verification again."
)
_REVIEW = "Route this item to a qualified human engineer for review."


@dataclass(frozen=True)
class AuditEntry:
    group: str
    description: str
    evidence_refs: tuple[str, ...]
    findings: tuple[tuple[str, str], ...]
    next_step: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "description": self.description,
            "evidence_refs": list(self.evidence_refs),
            "findings": [{"id": ref, "code": code} for ref, code in self.findings],
            "next_step": self.next_step,
        }


@dataclass(frozen=True)
class ClaimCitation:
    claim_index: int
    evidence_refs: tuple[str, ...]
    findings: tuple[tuple[str, str], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_index": self.claim_index,
            "evidence_refs": list(self.evidence_refs),
            "findings": [{"id": ref, "code": code} for ref, code in self.findings],
        }


def findings_for(
    refs: tuple[str, ...], by_id: dict[str, EvidenceAnchor]
) -> tuple[tuple[str, str], ...]:
    result = []
    for ref in refs:
        if ref in by_id and by_id[ref].kind == "finding":
            code = str(by_id[ref].get("code"))
            result.append((ref, RECORDED_WITHHELD if identifier_unsafe(code) else code))
    return tuple(result)


def build_claim_citations(
    claims: tuple[ExplanationClaim, ...], catalog: tuple[EvidenceAnchor, ...]
) -> tuple[ClaimCitation, ...]:
    by_id = {anchor.anchor_id: anchor for anchor in catalog}
    return tuple(
        ClaimCitation(i, claim.evidence_refs, findings_for(claim.evidence_refs, by_id))
        for i, claim in enumerate(claims)
    )


def _entry(
    group: str,
    anchor: EvidenceAnchor,
    catalog: tuple[EvidenceAnchor, ...],
    next_step: str,
    prefix: str = "",
) -> AuditEntry:
    by_id = {anchor.anchor_id: anchor}
    return AuditEntry(
        group,
        prefix + safe_anchor_statement(anchor, catalog),
        (anchor.anchor_id,),
        findings_for((anchor.anchor_id,), by_id),
        next_step,
    )


def _is_contradiction(anchor: EvidenceAnchor) -> bool:
    if anchor.kind == "finding":
        code = str(anchor.get("code"))
        return anchor.get("severity") != "passed" and (
            code.startswith("CONTRADICTORY_") or code in _CONTRADICTION_CODES
        )
    if anchor.kind == "data_origin":
        return bool(anchor.get("contradiction"))
    if anchor.kind == "benchmark":
        return bool(anchor.get("contradicts_claimed_ok"))
    return False


def _missing_step(anchor: EvidenceAnchor) -> str:
    code = str(anchor.get("code"))
    if code in _POLICY_GAPS:
        return "Supply an explicit, valid required-evidence policy and run verification again."
    if code == "OPTIONAL_PROVENANCE_NOT_SUPPLIED":
        return "Optionally supply this provenance field to improve traceability; the policy declares it optional."
    return _SUPPLY


def _is_missing(anchor: EvidenceAnchor) -> bool:
    if anchor.kind != "finding":
        return False
    code = str(anchor.get("code"))
    return (
        anchor.get("severity") == "missing"
        or code in _POLICY_GAPS
        or code == "OPTIONAL_PROVENANCE_NOT_SUPPLIED"
    )


def _unlinked_gaps(
    report: VerificationReport, catalog: tuple[EvidenceAnchor, ...]
) -> list[AuditEntry]:
    """Surface recorded provenance or artifact gaps that have no missing-finding entry."""
    entries: list[AuditEntry] = []
    missing_text = " ".join(
        f"{f.subject} {f.message}" for f in report.missing
    )
    for anchor in catalog:
        if anchor.kind == "provenance" and anchor.anchor_id != "provenance":
            field = str(anchor.get("field"))
            if anchor.get("status") in ("missing", "unverified") and field not in missing_text:
                optional = "Declared optional by the supplied policy." in str(anchor.get("message"))
                if not optional:
                    entries.append(_entry("missing_evidence", anchor, catalog, _SUPPLY))
        elif anchor.kind == "artifact" and anchor.get("status") in ("missing", "unverified"):
            path = str(anchor.get("path"))
            if path not in missing_text:
                entries.append(_entry("missing_evidence", anchor, catalog, _SUPPLY))
    return entries


def build_audit_entries(report: VerificationReport) -> tuple[AuditEntry, ...]:
    """Group recorded audit items; every action is limited to verification and evidence review."""
    catalog = extract_evidence_catalog(report)
    by_id = {anchor.anchor_id: anchor for anchor in catalog}
    entries: list[AuditEntry] = []
    for anchor in catalog:
        if _is_missing(anchor):
            prefix = (
                "Optional documentation gap: "
                if anchor.get("code") == "OPTIONAL_PROVENANCE_NOT_SUPPLIED"
                else "Missing or unverified evidence: "
            )
            entries.append(_entry("missing_evidence", anchor, catalog, _missing_step(anchor), prefix))
        if _is_contradiction(anchor):
            entries.append(
                _entry("contradictions", anchor, catalog, _RECONCILE, "Contradiction: ")
            )
    entries.extend(_unlinked_gaps(report, catalog))

    completeness = by_id["assessment:evidence_completeness"]
    if completeness.get("status") != "COMPLETE":
        entries.append(
            _entry(
                "missing_evidence",
                completeness,
                catalog,
                "Review the evidence against an explicit required-evidence policy and resolve any recorded gaps.",
            )
        )

    for anchor in catalog:
        if anchor.kind == "finding" and anchor.get("severity") != "passed":
            entries.append(_entry("human_review", anchor, catalog, _REVIEW))
        if anchor_recorded_unsafe(anchor):
            entries.append(
                AuditEntry(
                    "human_review",
                    "The cited evidence contains text resembling an instruction or an engineering decision; "
                    "Guardian treated it only as untrusted data.",
                    (anchor.anchor_id,),
                    findings_for((anchor.anchor_id,), by_id),
                    "Inspect the original evidence and route it to a qualified human engineer for review.",
                )
            )
    if scan_report(report) and not any(anchor_recorded_unsafe(anchor) for anchor in catalog):
        entries.append(
            AuditEntry(
                "human_review",
                "The verification report contains text resembling a prompt-injection attempt; "
                "Guardian treated it only as untrusted data.",
                ("verdict",),
                (),
                "Inspect the original evidence and route it to a qualified human engineer for review.",
            )
        )
    entries.append(
        AuditEntry(
            "human_review",
            "Guardian does not approve engineering decisions; qualified human engineering review is required.",
            ("verdict",),
            (),
            _REVIEW,
        )
    )
    return tuple(entries)


# Shared predicates used by approved explanation templates.
is_contradiction = _is_contradiction
is_missing = _is_missing
