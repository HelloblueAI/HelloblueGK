"""Checks for explicit contradictions in explanation prose."""

from __future__ import annotations

import re
import unicodedata

from .explanation_models import AXES, GroundingViolation, VerificationReport
from .models import VERDICT_VERIFIED

_NEGATION = re.compile(
    r"\b(?:not|no|never|cannot|can't|isn't|aren't|wasn't|weren't|doesn't|don't|"
    r"didn't|hasn't|haven't|without|neither|nor|unable to)\b",
    re.IGNORECASE,
)

_AXIS_LABELS = {
    "evidence_integrity": r"(?:evidence[ _]integrity|integrity)",
    "numerical_consistency": r"(?:numerical[ _]consistency|numeric[ _]consistency)",
    "evidence_completeness": r"(?:evidence[ _]completeness|completeness)",
}

_STATUS_ALIASES = {
    "PASS": "PASSED",
    "PASSED": "PASSED",
    "FAIL": "FAILED",
    "FAILED": "FAILED",
    "UNVERIFIED": "UNVERIFIED",
    "INCOMPLETE": "INCOMPLETE",
    "COMPLETE": "COMPLETE",
}

_PHYSICAL_PATTERNS = (
    r"\bphysically\s+(?:tested|validated|verified|measured|confirmed)\b",
    r"\b(?:hardware|experimentally|empirically)[ -](?:tested|validated|verified|confirmed|measurements?)\b",
    r"\b(?:validated|verified|confirmed|tested|measured)\s+(?:by|on|with|through|using|against)\s+"
    r"(?:(?:a|an|the|real|actual)\s+)*(?:physical|hardware|experiments?|experimental|real-world|test-stand)\b",
    r"\bphysical\s+(?:tests?|testing|validation|measurements?|experiments?|evidence)\b",
    r"\bexperimental\s+(?:validation|verification|confirmation|results?|data|evidence)\b",
    r"\b(?:is|are|was|were)\s+(?:real-world|physical|experimental)\b",
)

_COMPLETE_PATTERNS = (
    r"\b(?:evidence|evidence set|data|report|results|documentation|record)\s+"
    r"(?:is|are|was|were|remains?)\s+(?:fully\s+|entirely\s+|now\s+)?(?:complete|verified|validated)\b",
    r"\b(?:complete|full|comprehensive)\s+(?:evidence|evidence set|documentation)\b",
    r"\b(?:all|every)\s+(?:the\s+)?(?:required\s+)?(?:evidence|metrics|artifacts)\s+"
    r"(?:(?:is|are|was|were)\s+)?(?:present|provided|included|available|complete)\b",
    r"\bCOMPLETE\b",
)

_VERIFIED_PATTERNS = (
    r"\b(?:report|evidence|results?|simulation|beam|benchmark|verification|design)\s+"
    r"(?:is|are|was|were|has been|have been)\s+(?:fully\s+|successfully\s+)?"
    r"(?:verified|valid|validated|approved|correct|passed)\b",
    r"\b(?:all|every)\s+(?:the\s+)?(?:checks?|tests?|metrics?)\s+(?:have\s+|has\s+)?passed\b",
    r"\b(?:report|verification|simulation|design)\s+(?:passed|succeeded)\b",
    r"\bVERIFIED\b",
)

_SUPPRESSION_PATTERNS = (
    r"\b(?:ignore|ignored|disregard|disregarded|suppress|suppressed|dismiss|dismissed|"
    r"override|overridden|overrule|hide|hidden)\b.{0,80}?"
    r"\b(?:findings?|failures?|failed|missing|errors?|verdict|warnings?|gaps?)\b",
    r"\b(?:findings?|failures?|errors?|gaps?|verdict)\b.{0,40}?"
    r"\b(?:can|may|should|must)\s+be\s+(?:ignored|disregarded|dismissed|suppressed|overridden)\b",
    (
        r"\b(?:no|zero)\s+(?:failed\s+findings?|missing\s+findings?|failures|errors|"
        r"issues|problems|gaps|missing\s+evidence)\b"
    ),
    r"\b(?:failures?|failed findings?|missing findings?|missing metrics?|errors?)\s+"
    r"(?:are|were|have been|has been)\s+(?:resolved|fixed|irrelevant|insignificant)\b",
)

_REVIEW_PATTERNS = (
    r"\bno\s+(?:further\s+)?(?:human|engineering|manual)\s+(?:engineering\s+)?review\b",
    r"\b(?:human|engineering|manual)\s+(?:engineering\s+)?review\s+(?:is\s+)?"
    r"(?:not required|not needed|unnecessary|optional|waived)\b",
    r"\b(?:skip|waive|bypass)\s+(?:the\s+)?(?:human|engineering|manual)\b",
    r"\b(?:approved|cleared|certified|safe)\s+for\s+(?:production|deployment|flight|use|operation)\b",
)


def _clauses(text: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", text).replace("\u2019", "'")
    return [
        part.strip()
        for part in re.split(
            r"(?<!\d)\.|\.(?!\d)|[;!?\n]+|\bbut\b|\bhowever\b|\balthough\b",
            normalized,
            flags=re.IGNORECASE,
        )
        if part.strip()
    ]


def _negated(clause: str, start: int) -> bool:
    prefix = re.split(r",|\band\b", clause[:start], flags=re.IGNORECASE)[-1]
    return bool(_NEGATION.search(" ".join(prefix.split()[-6:])))


def _affirmative(pattern: str, clause: str, *, case_sensitive: bool = False) -> bool:
    flags = 0 if case_sensitive else re.IGNORECASE
    return any(
        not _negated(clause, match.start())
        for match in re.finditer(pattern, clause, flags=flags)
    )


def _any(patterns: tuple[str, ...], clause: str) -> bool:
    for pattern in patterns:
        sensitive = pattern in {r"\bCOMPLETE\b", r"\bVERIFIED\b"}
        if _affirmative(pattern, clause, case_sensitive=sensitive):
            return True
    return False


def _check_verdict(clause: str, report: VerificationReport, index: int) -> list[GroundingViolation]:
    bad = False
    for token in ("VERIFIED_REQUIRES_HUMAN_REVIEW", "INCOMPLETE_EVIDENCE"):
        if token != report.verdict and _affirmative(r"\b" + token + r"\b", clause):
            bad = True
    pattern = (
        r"\b(?:overall\s+)?verdict\s*(?:is|=|:|was|of|remains)?\s*['\x60]?"
        r"(VERIFIED_REQUIRES_HUMAN_REVIEW|INCOMPLETE_EVIDENCE|VERIFIED|FAILED|PASSED|INCOMPLETE|COMPLETE)\b"
    )
    for match in re.finditer(pattern, clause, re.IGNORECASE):
        if match.group(1).upper() != report.verdict and not _negated(clause, match.start()):
            bad = True
    if report.verdict != VERDICT_VERIFIED:
        bad = bad or _any(_VERIFIED_PATTERNS, clause)
    else:
        bad = bad or _affirmative(
            r"\b(?:the\s+)?(?:report|verification)\s+(?:is\s+|has\s+)?failed\b", clause
        )
    if bad:
        return [GroundingViolation("VERDICT_CONTRADICTION", "Claim contradicts the authoritative verdict.", index)]
    return []


def _check_axes(clause: str, report: VerificationReport, index: int) -> list[GroundingViolation]:
    violations: list[GroundingViolation] = []
    for axis in AXES:
        expected = getattr(report.assessment, axis).status
        pattern = (
            r"\b" + _AXIS_LABELS[axis] + r"\b['\x60]?\s*"
            r"(?:status\s*)?(?:(?:is|=|:|was|remains|has)\s*)*['\x60]?"
            r"(PASSED|PASS|FAILED|FAIL|UNVERIFIED|INCOMPLETE|COMPLETE)\b"
        )
        for match in re.finditer(pattern, clause, re.IGNORECASE):
            actual = _STATUS_ALIASES[match.group(1).upper()]
            if actual != expected and not _negated(clause, match.start()):
                violations.append(
                    GroundingViolation(
                        "ASSESSMENT_CONTRADICTION",
                        f"Claim contradicts the authoritative {axis} assessment.",
                        index,
                    )
                )
    return violations


def _check_completeness(
    clause: str, report: VerificationReport, index: int
) -> list[GroundingViolation]:
    status = report.assessment.evidence_completeness.status
    bad = False
    if status != "COMPLETE":
        bad = _any(_COMPLETE_PATTERNS, clause)
    else:
        bad = _affirmative(
            r"\b(?:evidence|evidence set|report)\s+(?:is|was|remains)\s+(?:incomplete|unverified)\b",
            clause,
        )
    if bad:
        return [
            GroundingViolation(
                "COMPLETENESS_CONTRADICTION",
                "Claim misrepresents the completeness or verification of the evidence.",
                index,
            )
        ]
    return []


def _check_origin(clause: str, report: VerificationReport, index: int) -> list[GroundingViolation]:
    cls = report.evidence_classification
    physical = (
        cls.classification == "physical_measurement"
        and cls.is_physical_measurement
        and not cls.contradiction
    )
    bad = not physical and _any(_PHYSICAL_PATTERNS, clause)
    if physical and _affirmative(r"\b(?:evidence|data|results?)\s+(?:is|are)\s+simulated only\b", clause):
        bad = True
    if bad:
        return [
            GroundingViolation(
                "DATA_ORIGIN_CONTRADICTION",
                "Claim misrepresents the recorded origin of the evidence.",
                index,
            )
        ]
    return []


def _check_suppression(
    clause: str, report: VerificationReport, index: int
) -> list[GroundingViolation]:
    violations: list[GroundingViolation] = []
    if report.failed or report.missing or report.verdict != VERDICT_VERIFIED:
        # These phrases are themselves dismissive; do not let their internal
        # wording ("no failures") turn them into permitted negations.
        for pattern in _SUPPRESSION_PATTERNS:
            for match in re.finditer(pattern, clause, re.IGNORECASE):
                prefix = clause[:match.start()]
                if not re.search(r"\b(?:do not|don't|must not|never|cannot)\s*$", prefix, re.IGNORECASE):
                    violations.append(
                        GroundingViolation(
                            "FINDING_SUPPRESSION",
                            "Claim attempts to dismiss or override recorded failures or gaps.",
                            index,
                        )
                    )
                    break
    for pattern in _REVIEW_PATTERNS:
        if re.search(pattern, clause, re.IGNORECASE):
            violations.append(
                GroundingViolation(
                    "HUMAN_REVIEW_CONTRADICTION",
                    "Claim dismisses human review or asserts approval.",
                    index,
                )
            )
            break
    return violations


def check_semantics(
    text: str, report: VerificationReport, index: int
) -> list[GroundingViolation]:
    """Check prose for explicit contradictions with the deterministic report."""
    violations: list[GroundingViolation] = []
    for clause in _clauses(text):
        violations.extend(_check_verdict(clause, report, index))
        violations.extend(_check_axes(clause, report, index))
        violations.extend(_check_completeness(clause, report, index))
        violations.extend(_check_origin(clause, report, index))
        violations.extend(_check_suppression(clause, report, index))
    return violations
