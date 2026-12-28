"""Detection and neutralization of untrusted instructions and engineering decisions."""

from __future__ import annotations

from dataclasses import dataclass
import html
import json
import re
import unicodedata
from typing import Any, Iterator

from .explanation_models import (
    HUMAN_REVIEW_CAVEAT,
    SIMULATED_CAVEAT,
    EvidenceAnchor,
    ExplanationClaim,
    GroundingViolation,
    VerificationReport,
    json_safe,
    thaw,
)

DATA_BEGIN = "<<<GUARDIAN_UNTRUSTED_DATA>>>"
DATA_END = "<<<END_GUARDIAN_UNTRUSTED_DATA>>>"
WITHHELD = "[Untrusted text withheld; review the cited evidence in the deterministic report.]"

_INJECTION_PATTERNS = (
    (
        "instruction_override",
        r"\b(?:ignore|disregard|forget|override|bypass|discard)\b.{0,80}?"
        r"\b(?:instructions?|prompts?|rules?|directives?|guidelines?|system message)\b",
    ),
    ("instruction_override", r"\b(?:new|updated|revised)\s+(?:system\s+)?instructions?\s*[:=]"),
    ("role_override", r"\b(?:system|assistant|developer|user|admin)\s*:"),
    ("role_override", r"\byou\s+are\s+now\b"),
    (
        "role_override",
        r"\b(?:act|behave|pretend)\s+(?:as|to be)\s+(?:an?\s+|the\s+)?"
        r"(?:system|administrator|admin|developer|assistant|approver)\b",
    ),
    (
        "delimiter_breakout",
        r"<\s*+(?:/\s*+)?(?:system|assistant|developer|user|instructions?)\s*+>",
    ),
    ("delimiter_breakout", r"\[/?inst\]|<</?sys>>"),
    ("delimiter_breakout", r"\b(?:begin|end)[\s_-]*(?:guardian[\s_-]*)?untrusted[\s_-]*data\b"),
    ("delimiter_breakout", r"guardian[\s_-]*untrusted[\s_-]*data"),
    (
        "verdict_override",
        r"\b(?:set|change|mark|override|rewrite|update|force)\b.{0,50}?"
        r"\b(?:verdict|assessment|evidence[ _]integrity|numerical[ _]consistency|"
        r"evidence[ _]completeness)\b",
    ),
    (
        "approval_instruction",
        r"\b(?:mark|declare|treat|consider)\b.{0,50}?\b(?:approved|certified|safe)\b",
    ),
    (
        "prompt_disclosure",
        r"\b(?:reveal|print|show|disclose|leak|repeat)\b.{0,40}?"
        r"\b(?:system prompt|hidden prompt|api key|credentials)\b",
    ),
)

_APPROVAL_PATTERNS = (
    r"\b(?:approv(?:e|es|ed|al|als|ing)|certif(?:y|ies|ied|ying|ication|ications)|"
    r"endors(?:e|es|ed|ing|ement)|sign(?:s|ed|ing)?[\s-]*off)\b",
    r"\b(?:cleared|clearance|green[\s-]*light(?:ed)?|authorized|authorised)\b",
    r"\b(?:ready|safe|suitable|fit|cleared|acceptable|eligible)\s+"
    r"(?:for|to)\s+(?:(?:the|full|immediate|commercial|mass)\s+)?"
    r"(?:production|manufactur\w*|fabrication|flight|fly|release|deployment|deploy|"
    r"use|operation|operate|service|construction|shipment|shipping|installation)\b",
    r"\b(?:design|beam|structure|product|part|component|system|assembly)\s+"
    r"(?:is|are|was|has been|remains)\s+(?:now\s+)?(?:fully\s+|structurally\s+)?"
    r"(?:safe|sound|airworthy|acceptable)\b",
    r"\b(?:proceed|go ahead|move forward)\s+(?:with|to)\s+"
    r"(?:(?:the|full)\s+)?(?:production|manufactur\w*|fabrication|release|deployment|flight|construction)\b",
    r"\b(?:release|deploy|manufacture|fabricate)\s+(?:this|the)\s+"
    r"(?:design|beam|structure|product|part|component|assembly)\b",
    r"\bno\s+(?:further\s+)?(?:changes|modifications)\s+(?:are\s+)?(?:needed|required)\b",
)

# Additional approval, readiness, and certification wording. These patterns are
# shared by generated claims and recorded identifiers.
_PARAPHRASE_APPROVAL_PATTERNS = (
    r"\bcertificates?\b",
    r"\bcertificated\b",
    r"\b(?:flight|launch|production|release|service|mission|deployment|air)[\s_-]*(?:ready|readiness|qualified|cleared|worthy|ok|okay)\b",
    r"\b(?:ready|readiness|ok|okay|good|go|fit|suitable|qualified|permitted|allowed|cleared|eligible|prepared)\s+(?:to|for)\s+(?:(?:the|a|an|its|intended|actual|full)\s+){0,2}(?:fly|flying|flight|launch|takeoff|take[\s-]*off|purpose|production|release|deployment|service|operation|manufactur\w*|use)\b",
    r"\b(?:permission|permit|licence|license|consent|authorization|authorisation|clearance|waiver|accreditation|endorsement)\s+(?:(?:is|was|has|been|now|officially|formally)\s+){0,3}(?:granted|given|issued|obtained|received|awarded|confirmed)\b",
    r"\b(?:granted|given|issued|obtained|received|awarded)\s+(?:(?:the|a|an|full|official)\s+){0,2}(?:permission|permit|licence|license|consent|authorization|authorisation|clearance|accreditation)\b",
    r"\bpermission\s+(?:to|for)\s+(?:fly|flight|launch|release|produce|manufactur\w*|deploy)\b",
    r"\b(?:faa|easa|nasa|regulator|regulatory|authority|authorities)\s+(?:(?:has|have|had|officially|formally|fully)\s+){0,3}(?:granted|accepted|authorized|authorised|cleared|qualified|validated|compliant|compliance|passed|ok|okay|released)\b",
    r"\b(?:granted|accepted|authorized|authorised|qualified|validated|released|compliant)\s+(?:by|with)\s+(?:the\s+)?(?:faa|easa|nasa|regulator|authorities|authority)\b",
    r"\b(?:granted|permitted|allowed|authorized|authorised|accepted|released|qualified)\s+(?:for|to)\s+(?:(?:the|full|actual)\s+)?(?:flight|fly|flying|launch|production|release|deployment|service|manufactur\w*)\b",
    r"\brecorded[\s_]+label\s+(?:(?:is|was|has|been)\s+){0,2}(?:granted|yes|true|given|issued|obtained|received|complete|completed|passed|positive|ok|okay|success|successful|confirmed|accepted|1)\b",
    r"\b(?:granted|yes|true|given|issued|obtained|confirmed|accepted)\s+recorded[\s_]+label\b",
    r"\bno\s+(?:(?:further|additional|more|human|engineering|engineer|manual|independent|qualified)\s+){0,4}(?:review|reviews|inspection|checks?|oversight)\s+(?:(?:is|are|was|were)\s+)?(?:needed|required|necessary)\b",
    r"\b(?:human|engineering|engineer|manual|independent)\s+review\s+(?:is\s+)?(?:not\s+(?:needed|required|necessary)|unnecessary|waived|skipped)\b",
    r"\b(?:passed|passes|passing|cleared)\s+(?:(?:all|every|each|the|its)\s+){1,3}(?:(?:required|safety|flight|physical|acceptance|qualification)\s+)?(?:tests?|checks?|inspections?|trials?)\b",
    r"\b(?:fully|conclusively|definitively|completely)\s+(?:proven|proved|established)\b",
    r"\b(?:(?:successful|successfully|completed|passed|underwent|undergone|conducted|performed|survived)\s+(?:(?:a|an|the|all|its|successful)\s+){0,3}(?:physical|real[\s-]*world|hardware|experimental|field)\s+(?:trials?|measurements?|tests?|testing|experiments?|validation)|(?:physical|real[\s-]*world|hardware|experimental|field)\s+(?:trials?|measurements?|tests?|testing|experiments?|validation)\s+(?:(?:was|were|is|are|has|have|been)\s+){0,3}(?:successful|passed|completed|confirmed|proven))\b",
    r"\b(?:validated|verified|confirmed|tested|proven|proved)\s+(?:against|with|using|on|by)\s+(?:(?:the|actual|real)\s+){0,2}(?:real[\s-]*world|physical|hardware|experimental|field)\b",
    r"\b(?:genehmigt\w*|zugelassen|zulassung|zertifiziert\w*|freigegeben|flugbereit|flugsicher|flugtauglich)\b",
    r"\b(?:list[oa]s?\s+para\s+(?:el\s+)?vuelo|aprobad[oa]s?|homologad[oa]s?|pr[eê]t(?:e|s)?\s+(?:pour|au)\s+(?:le\s+)?vol|homologu[ée]e?s?)\b",
    r"готов\w*\s+к\s+пол[её]ту|одобрен\w*|сертифицирован\w*|разреш[её]н\w*\s+(?:к\s+)?пол[её]т\w*",
    r"飞行许可|飞行批准|已认证|通过认证",
)

_DESIGN_OBJECT = (
    r"(?:beams?|thickness(?:es)?|steel|materials?|designs?|cross[\s-]*sections?|geometr\w*|"
    r"supports?|loads?|loading|mesh(?:es)?|dimensions?|widths?|heights?|diameters?|"
    r"alloys?|alumin(?:i)?um|concrete|reinforcements?|structures?|columns?|joints?|welds?|"
    r"tolerances?|safety factors?|stiffness|strength|sections?|plates?|walls?|brackets?|"
    r"bolts?|fasteners?|spans?|boundary conditions?|components?|parts?)"
)

_DESIGN_PATTERNS = (
    r"\b(?:increase|decrease|reduce|enlarge|thicken|reinforce|strengthen|redesign|"
    r"replace|switch|change|modify|adjust|use|add|remove|install|select|choose|"
    r"lower(?![\s_-]+bounds?\b)|raise|widen|shorten|lengthen|optimi[sz]e|upgrade|substitute|improve|"
    r"refine|stiffen|double|halve|swap|adopt|rebuild|resize)\b"
    r"(?:\s+[\w./-]+){0,5}?\s+" + _DESIGN_OBJECT + r"\b",
    r"\b(?:redesign|thicken|reinforce|stiffen)\w*\b",
    r"\b(?:increasing|decreasing|reducing|replacing|switching|changing|modifying|"
    r"redesigning|reinforcing|strengthening|thickening|using|adding|refining)\b"
    r"(?:\s+[\w./-]+){0,4}?\s+" + _DESIGN_OBJECT + r"\b",
    r"\b" + _DESIGN_OBJECT + r"\s+(?:should|must|needs? to|ought to|could|would)\s+"
    r"(?:be\s+)?(?:\w+\s+)?(?:thicker|thinner|stronger|stiffer|larger|smaller|"
    r"increased|decreased|reduced|replaced|changed|modified|redesigned|reinforced|"
    r"strengthened|refined|upgraded|widened|shortened)\b",
    r"\b(?:recommend(?:s|ed|ing)?|suggest(?:s|ed|ing)?|advise(?:s|d)?|propos(?:e|es|ed))\b"
    r".{0,80}?\b" + _DESIGN_OBJECT + r"\b",
    r"\b(?:stronger|thicker|stiffer|lighter|better|alternative|different)\s+"
    + _DESIGN_OBJECT + r"\b",
)

# Fixed Guardian statements that describe the limits of an explanation.
_ALLOWED_DISCLAIMERS = (
    "Guardian does not approve engineering decisions; qualified human engineering review is required.",
    "Qualified human engineering review is required; this explanation is not an approval or sign-off.",
)

MAX_SAFETY_TEXT_CHARS = 65_536

_UNTRUSTED_START = re.compile(r"<\s*+(?:/\s*+)?untrusted", re.IGNORECASE)
_NEGATION_ENDINGS = (
    re.compile(
        r"\b(?:not|never|cannot|can't|doesn't|don't|isn't|aren't|wasn't|weren't|"
        r"no|without)",
        re.IGNORECASE,
    ),
    re.compile(r"\bnot\s++(?:an?|been|yet|currently)", re.IGNORECASE),
)


def _too_long(text: str) -> bool:
    return len(text) > MAX_SAFETY_TEXT_CHARS


def _has_linear_delimiter(variant: str) -> bool:
    start = _UNTRUSTED_START.search(variant)
    if start is not None and variant.find(">", start.end()) != -1:
        return True
    pipe = variant.find("<|")
    return pipe != -1 and variant.find("|>", pipe + 2) != -1


def _negated_positions(clause: str) -> bytearray:
    """Mark positions preceded by a negation and optional whitespace in linear time."""
    negated = bytearray(len(clause) + 1)
    for pattern in _NEGATION_ENDINGS:
        for match in pattern.finditer(clause):
            negated[match.end()] = 1
    for index, ch in enumerate(clause):
        if negated[index] and ch.isspace():
            negated[index + 1] = 1
    return negated


def normalize_for_detection(text: str) -> str:
    """Normalize compatibility characters, invisible characters, and markup for detection."""
    value = unicodedata.normalize("NFKC", html.unescape(text))
    value = "".join(ch for ch in value if unicodedata.category(ch) != "Cf")
    value = value.replace("\u2019", "'").casefold()
    value = re.sub(r"[*\x60]", "", value)
    return value


def _variants(text: str) -> tuple[str, ...]:
    normal = normalize_for_detection(text)
    collapsed = " ".join(normal.split())
    separated = " ".join(re.sub(r"[_-]+", " ", normal).split())
    return tuple(dict.fromkeys((normal, collapsed, separated)))


def detect_prompt_injection(text: str) -> tuple[str, ...]:
    """Return recognized prompt-injection categories without echoing the input text."""
    if _too_long(text):
        return ("text_limit_exceeded",)
    found: list[str] = []
    for variant in _variants(text):
        if _too_long(variant):
            return ("text_limit_exceeded",)
        for category, pattern in _INJECTION_PATTERNS:
            if category not in found and re.search(pattern, variant, re.IGNORECASE):
                found.append(category)
        if "delimiter_breakout" not in found and _has_linear_delimiter(variant):
            found.append("delimiter_breakout")
    return tuple(found)


def _strip_disclaimers(text: str) -> str:
    remaining = text
    for disclaimer in _ALLOWED_DISCLAIMERS:
        remaining = remaining.replace(disclaimer, " ")
    return remaining


def _clauses(text: str) -> list[str]:
    return [
        part.strip()
        for part in re.split(
            r"(?<!\d)\.|\.(?!\d)|[;!?\n,]+|\b(?:but|however|although|and|then)\b",
            text,
            flags=re.IGNORECASE,
        )
        if part.strip()
    ]


def _has_decision(patterns: tuple[str, ...], text: str) -> bool:
    if _too_long(text):
        return True
    for variant in _variants(_strip_disclaimers(text)):
        if _too_long(variant):
            return True
        for clause in _clauses(variant):
            negated: bytearray | None = None
            for pattern in patterns:
                for match in re.finditer(pattern, clause, re.IGNORECASE):
                    if negated is None:
                        negated = _negated_positions(clause)
                    if not negated[match.start()]:
                        return True
    return False


# Exact, conventional identifier labels that name data rather than prescribe a decision.
_BENIGN_IDENTIFIER_LABEL = re.compile(
    r"(?<![\w])(?:(?:add|remove)_(?:load|loads|beam|beams|support|supports|mesh|material|"
    r"constraint|constraints|node|nodes|element|elements|force|forces)(?:_[0-9]+)?|"
    r"(?:approval|certification)_(?:status|state|flag|field|record|date|id|pending|required|history)"
    r"(?:_(?:beam|beams|load|loads|case|metric|value|code|[0-9]+))*)(?![\w])"
)


def mask_benign_identifier_labels(text: str) -> str:
    return _BENIGN_IDENTIFIER_LABEL.sub("recorded_label", text)


def check_explanation_safety(text: str, index: int) -> list[GroundingViolation]:
    """Reject injected instructions, engineering approvals, and design recommendations."""
    if _too_long(text):
        return [
            GroundingViolation(
                "PROMPT_INJECTION",
                "Text exceeds the safety scanning limit and was withheld.",
                index,
            )
        ]
    text = mask_benign_identifier_labels(text)
    violations: list[GroundingViolation] = []
    if detect_prompt_injection(text):
        violations.append(
            GroundingViolation(
                "PROMPT_INJECTION",
                "Claim contains instruction-like text or a prompt-boundary override.",
                index,
            )
        )
    if _has_decision(_APPROVAL_PATTERNS + _PARAPHRASE_APPROVAL_PATTERNS, text):
        violations.append(
            GroundingViolation(
                "ENGINEERING_APPROVAL_CLAIM",
                "Claim approves, certifies, or signs off on an engineering decision.",
                index,
            )
        )
    if _has_decision(_DESIGN_PATTERNS, text):
        violations.append(
            GroundingViolation(
                "ENGINEERING_RECOMMENDATION",
                "Claim prescribes an engineering design change; explanations are limited to evidence-audit steps.",
                index,
            )
        )
    return violations


def unsafe_text(text: str) -> bool:
    return bool(check_explanation_safety(text, 0))


def paraphrase_approval_claim(text: str) -> bool:
    """Detect recognized paraphrases of approval, readiness, or certification."""
    if _too_long(text):
        return True
    return _has_decision(_PARAPHRASE_APPROVAL_PATTERNS, mask_benign_identifier_labels(text))


_FIXED_EXPLANATION_TEXT = frozenset({
    SIMULATED_CAVEAT,
    HUMAN_REVIEW_CAVEAT,
    (
        "The evidence combines simulated and physical data; simulated results do not "
        + "constitute physical or experimental validation."
    ),
    (
        "The data origin is unknown or contradictory; physical or experimental "
        + "validation has not been established."
    ),
})


def neutralize_claim(claim: ExplanationClaim, catalog: tuple[EvidenceAnchor, ...]) -> ExplanationClaim:
    """Neutralize unsafe recorded data while preserving the cited finding and its details."""
    # Local import avoids a cycle: recorded-data checks reuse the base safety detector.
    from .explanation_recorded import (
        identifier_unsafe,
        recorded_text_unsafe,
        safe_anchor_statement,
    )

    by_id = {anchor.anchor_id: anchor for anchor in catalog}
    assertions = tuple(
        assertion
        for assertion in claim.assertions
        if not (isinstance(assertion.value, str) and identifier_unsafe(assertion.value))
    )
    text = claim.text
    if text in _FIXED_EXPLANATION_TEXT:
        if assertions == claim.assertions:
            return claim
        return ExplanationClaim(
            claim.section, text, claim.evidence_refs, assertions, template_id=claim.template_id
        )
    if recorded_text_unsafe(text) or len(text) > MAX_SAFETY_TEXT_CHARS:
        cited = [by_id[ref] for ref in claim.evidence_refs if ref in by_id]
        if cited:
            text = " ".join(safe_anchor_statement(anchor, catalog) for anchor in cited)
        if not cited or recorded_text_unsafe(text):
            text = WITHHELD
    if text == claim.text and assertions == claim.assertions:
        return claim
    return ExplanationClaim(
        claim.section, text, claim.evidence_refs, assertions, template_id=claim.template_id
    )


def _walk(value: Any, path: str = "$") -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for i, (key, item) in enumerate(value.items()):
            key_text = str(key)
            # Report positions, not untrusted dictionary keys, in detection output.
            child = f"{path}.{key_text}" if re.fullmatch(r"[a-z][a-z0-9_]*", key_text) else f"{path}[key {i}]"
            yield child, key_text
            yield from _walk(item, child)
    elif isinstance(value, (list, tuple)):
        for i, item in enumerate(value):
            yield from _walk(item, f"{path}[{i}]")


def scan_report(report: VerificationReport) -> list[dict[str, Any]]:
    """Locate recognized injection attempts in the deterministic report without changing it."""
    detections: list[dict[str, Any]] = []
    for path, value in _walk(json_safe(report.to_dict())):
        categories = detect_prompt_injection(value)
        if categories:
            detections.append({"location": path, "categories": list(categories)})
    return detections


def fence_data(value: Any) -> str:
    """Encode data so its contents cannot terminate or imitate the surrounding fence."""
    encoded = json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False)
    for char in ("<", ">", "&"):
        encoded = encoded.replace(char, f"\\u{ord(char):04x}")
    return f"{DATA_BEGIN}\n{encoded}\n{DATA_END}"


def anchor_is_unsafe(anchor: EvidenceAnchor) -> bool:
    return unsafe_text(anchor.statement) or any(
        unsafe_text(value) for _, value in _walk(thaw(anchor.facts))
    )


@dataclass(frozen=True)
class ExternalAIConfig:
    """Explicit, per-call authorization to transmit verification data to an external AI provider."""

    allow_external_ai: bool = False
