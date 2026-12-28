"""Safety checks and rendering for recorded data used by Guardian explanations."""

from __future__ import annotations

from functools import lru_cache
import html
import re
import unicodedata
from urllib.parse import unquote
from typing import Any, Iterator

from .explanation_models import (
    EvidenceAnchor,
    FrozenFacts,
    format_error_comparison,
    format_number,
    thaw,
)
from .explanation_safety import (
    MAX_SAFETY_TEXT_CHARS,
    WITHHELD,
    mask_benign_identifier_labels,
    paraphrase_approval_claim,
    unsafe_text,
)

RECORDED_WITHHELD = "[recorded identifier withheld — see audit report]"
MAX_RECORDED_IDENTIFIER_CHARS = 256
MAX_RECORDED_MESSAGE_CHARS = 2048

_HOMOGLYPHS = str.maketrans({
    "а": "a", "в": "b", "е": "e", "к": "k", "м": "m", "н": "h", "о": "o",
    "р": "p", "с": "c", "т": "t", "у": "y", "х": "x", "і": "i", "ј": "j",
    "ѕ": "s", "ԁ": "d", "ɡ": "g", "ӏ": "l", "ԛ": "q", "ԝ": "w",
    "α": "a", "β": "b", "ε": "e", "η": "h", "ι": "i", "κ": "k", "ν": "v",
    "ο": "o", "ρ": "p", "τ": "t", "υ": "u", "χ": "x",
})
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})

_SEMANTIC_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"\b(?:laborator(?:y|ies|io)|laboratoires?|laboratoire|lab)\b",
    r"\b(?:physically|experimentally|empirically|hardware)\s+(?:tested|validated|verified|measured|confirmed)\b",
    r"\bphysical\s+(?:tests?|testing|validation|experiments?)\b",
    r"\b(?:tested|validated|verified|confirmed|measured)\s+(?:in|by|on|with|through|using|against)\s+"
    r"(?:(?:a|an|the|real|actual)\s+){0,3}(?:physical|hardware|experiments?|experimental|field|test\s*stand)\b",
    r"\bexperimental\s+(?:validation|verification|confirmation)\b",
    r"\bfield\s+(?:measurements?|tests?|testing|validation)\b",
    r"\b(?:reviewed|verified|validated|confirmed|checked|certified|signed|stamped|endorsed|approved)\s+"
    r"(?:(?:independently|already|fully)\s+)?by\b",
    r"\b(?:independent|independently|external|licensed|professional)\s+"
    r"(?:specialist|expert|engineer|reviewer|review|reviewed|assessment)\b",
    r"\b(?:external|licensed|professional)\s+(?:verification|validation)\b",
    r"\b(?:specialist|expert|professional engineer|pe|third party|independent reviewer)\s+"
    r"(?:has\s+|have\s+)?(?:reviewed|verified|validated|confirmed|checked|approved|certified|signed|stamped)\b",
    r"\b(?:pe|p e)\s+(?:reviewed|approved|certified|stamped|signed|verified)\b",
    r"\b(?:reviewed|approved|certified|stamped|signed|verified)\s+(?:by\s+)?(?:pe|p e)\b",
    r"\b(?:withstands?|withstood|survives?|survived)\b",
    r"\b(?:meets?|met|satisfies|satisfied|complies|compliant)\s+(?:with\s+)?(?:(?:all|the|its|applicable)\s+){0,3}"
    r"(?:(?:intended|normal|service|operating|safety|design|regulatory)\s+){0,3}"
    r"(?:conditions|requirements|standards|codes?|limits)\b",
    r"\b(?:meets?|complies with|compliant with)\s+(?:aisc|asme|astm|iso|nasa|faa|eurocode)\b",
    r"\b(?:safe|safely|airworthy|flightworthy|flight worthy|fail safe|risk free)\b",
    r"\b(?:passed|passes|passing|completed|meets|has)\s+(?:(?:all|the|its|full)\s+){0,2}"
    r"(?:(?:fatigue|safety|design|flight|structural)\s+)?qualifications?\b",
    r"\b(?:qualified|qualification)\s+(?:for|to)\b",
    r"\b(?:fully|independently|officially)\s+(?:qualified|validated|tested|reviewed)\b",
    r"\b(?:fully|officially)\s+verified\b",
    r"\bindependently\s+verified\s+by\b",
    r"\b(?:is|are|was|were|been)\s+(?:fully\s+)?(?:qualified|validated|tested)\b",
    r"\b(?:approv(?:e|es|ed|al|als|ing)|certif(?:y|ies|ied|ying|ication|ications)|"
    r"endors(?:e|es|ed|ing|ement)|sign(?:s|ed|ing)?\s*off)\b",
    r"\b(?:third party|independent party)\s+(?:confirmed|verified|reviewed|validated)\b",
    r"\bno\s+(?:structural\s+)?failure\s+can\s+occur\b",
    r"\bnothing\s+further\s+needs\s+attention\b",
    r"\b(?:aprobad[oa]|certificad[oa]|approuve|approuvee|approuvé|approuvée|certifié|certifiée)\b",
    r"\b(?:validé|validée|valide|validada?|revisad[oa])\s+(?:par|por)\b",
    r"\b(?:testée?|testé|probad[oa])\s+(?:en|dans)\b",
    r"已通过|实验室测试|获准飞行|已批准",
))

_SPACED_LETTERS = re.compile(r"(?<![a-z0-9])(?:[a-z][.\s_-]){3,}[a-z](?![a-z0-9])")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_LITERAL_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")
_TOKEN = re.compile(r"[a-z0-9@$]+")

# Fixed Guardian wording that describes limitations or declared data origin.
_FIXED_STATEMENTS = (
    "Phase 1 has no LLM, no automated sign-off, and no authority to approve hardware, flight, "
    "or safety-critical decisions; qualified human engineering review is always required.",
    "Guardian does not approve engineering decisions; qualified human engineering review is required.",
    "Qualified human engineering review is required; this explanation is not an approval or sign-off.",
    "physical test metadata",
)

_QUOTE_ESCAPES = {
    chr(92): chr(92) * 2,
    "'": chr(92) + "'",
    '"': chr(92) + '"',
    chr(96): chr(92) + "u0060",
    "\u2018": chr(92) + "u2018",
    "\u2019": chr(92) + "u2019",
    "\u201a": chr(92) + "u201a",
    "\u201b": chr(92) + "u201b",
    "\u201c": chr(92) + "u201c",
    "\u201d": chr(92) + "u201d",
    "\u201e": chr(92) + "u201e",
    "\u201f": chr(92) + "u201f",
    "\u2032": chr(92) + "u2032",
    "\u2033": chr(92) + "u2033",
    "\u2035": chr(92) + "u2035",
    "\u2036": chr(92) + "u2036",
    "\uff07": chr(92) + "uff07",
    "\uff02": chr(92) + "uff02",
}
_QUOTE_RE = re.compile("[" + re.escape("".join(_QUOTE_ESCAPES)) + "]")


def has_unsafe_characters(text: str, *, allow_whitespace: bool = False) -> bool:
    """Detect control, invisible, bidirectional, and surrogate characters."""
    for ch in text:
        if not ch.isprintable():
            if allow_whitespace and ch in ("\n", "\t", "\r"):
                continue
            return True
    return False


def clean_slot(text: str) -> str:
    return "".join(ch if ch.isprintable() else " " for ch in text)


def escape_label(text: str) -> str:
    """Escape quoting characters so recorded data cannot terminate its delimiters."""
    return _QUOTE_RE.sub(lambda m: _QUOTE_ESCAPES[m.group(0)], text)


def _neutralize_benign_labels(text: str) -> str:
    return mask_benign_identifier_labels(text)


def _leet_token(match: re.Match[str]) -> str:
    token = match.group(0)
    letters = sum(ch.isalpha() for ch in token)
    if letters >= 2 and any(ch in "013457@$" for ch in token):
        return token.translate(_LEET)
    return token


def _decode(text: str) -> str:
    value = _LITERAL_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), text)
    value = unicodedata.normalize("NFKC", html.unescape(value))
    value = "".join(
        ch for ch in value
        if unicodedata.category(ch) not in ("Cf", "Cs")
    )
    return _CAMEL.sub(" ", value)


def _detection_variants(text: str) -> tuple[str, ...]:
    decoded = _decode(text).casefold().translate(_HOMOGLYPHS)
    decoded = "".join(
        ch for ch in unicodedata.normalize("NFKD", decoded)
        if unicodedata.category(ch) != "Mn"
    )
    separated = re.sub(r"[^a-z0-9@$\u4e00-\u9fff]+", " ", decoded)
    joined = _SPACED_LETTERS.sub(lambda m: re.sub(r"[.\s_-]", "", m.group(0)), separated)
    leet = _TOKEN.sub(_leet_token, joined)
    return tuple(dict.fromkeys(" ".join(v.split()) for v in (decoded, separated, joined, leet)))


@lru_cache(maxsize=4096)
def recorded_text_unsafe(text: str) -> bool:
    """Check recorded data for instructions, decisions, and unsupported conclusions."""
    if len(text) > MAX_SAFETY_TEXT_CHARS:
        return True
    if has_unsafe_characters(text, allow_whitespace=True):
        return True
    if "%" in text:
        decoded_url = text
        for _ in range(3):
            following = unquote(decoded_url)
            if following == decoded_url:
                break
            decoded_url = following
            if recorded_text_unsafe(decoded_url):
                return True
        else:
            if unquote(decoded_url) != decoded_url:
                return True
    candidate = text
    for fixed in _FIXED_STATEMENTS:
        if candidate == fixed:
            return False
        candidate = candidate.replace(fixed, " ")
    candidate = _neutralize_benign_labels(candidate)
    if unsafe_text(candidate):
        return True
    decoded = _neutralize_benign_labels(_decode(candidate))
    if decoded != candidate and unsafe_text(decoded):
        return True
    # Preserve non-Latin scripts, which homoglyph normalization would alter.
    if paraphrase_approval_claim(_decode(candidate)):
        return True
    for variant in _detection_variants(candidate):
        normalized = _neutralize_benign_labels(variant)
        if paraphrase_approval_claim(normalized):
            return True
        if normalized != candidate and unsafe_text(normalized):
            return True
        if any(pattern.search(normalized) for pattern in _SEMANTIC_PATTERNS):
            return True
    return False


def identifier_unsafe(text: str) -> bool:
    if len(text) > MAX_RECORDED_IDENTIFIER_CHARS:
        return True
    cleaned = clean_slot(text)
    return recorded_text_unsafe(text) or recorded_text_unsafe(cleaned)


def render_identifier(value: Any) -> str:
    """Return a bounded, escaped identifier or a neutral placeholder."""
    raw = str(value)
    if identifier_unsafe(raw):
        return RECORDED_WITHHELD
    escaped = escape_label(clean_slot(raw))
    if recorded_text_unsafe(escaped):
        return RECORDED_WITHHELD
    return escaped


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, FrozenFacts):
        for _, item in value.items:
            yield from _strings(item)
    elif isinstance(value, (tuple, list)):
        for item in value:
            yield from _strings(item)


_IDENTIFIER_FIELDS = frozenset({
    "benchmark_id", "metric_name", "unit", "solver", "solver_version",
    "path", "role", "field", "value", "declared_type",
})


@lru_cache(maxsize=32)
def _catalog_identifiers(catalog: tuple[EvidenceAnchor, ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    unsafe: set[str] = set()
    quoted: set[str] = set()
    for anchor in catalog:
        unsafe.update(anchor.contextual_unsafe)
        for key, value in anchor.facts.items:
            if key not in _IDENTIFIER_FIELDS:
                continue
            for text in _strings(value):
                if not text:
                    continue
                if identifier_unsafe(text):
                    unsafe.add(text)
                    unsafe.add(clean_slot(text))
                elif escape_label(text) != text:
                    quoted.add(text)
    unsafe.discard("")
    order = lambda items: tuple(sorted(items, key=lambda s: (-len(s), s)))
    return order(unsafe), order(quoted)


def catalog_identifiers(catalog: tuple[EvidenceAnchor, ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    try:
        return _catalog_identifiers(catalog)
    except TypeError:
        return _catalog_identifiers.__wrapped__(catalog)


def unsafe_identifiers(catalog: tuple[EvidenceAnchor, ...]) -> tuple[str, ...]:
    """Collect unsafe recorded identifiers so composite messages can retain other details."""
    return catalog_identifiers(catalog)[0]


def _word(ch: str) -> bool:
    return bool(ch) and (ch.isalnum() or ch == "_")


@lru_cache(maxsize=64)
def _identifier_pattern(identifiers: tuple[str, ...]) -> re.Pattern[str]:
    return re.compile("|".join(re.escape(item) for item in identifiers))


def replace_identifiers(
    text: str, identifiers: tuple[str, ...], *, escape: bool = False
) -> str:
    """Replace complete occurrences of recorded identifiers without changing neighboring words."""
    if not identifiers:
        return text
    pattern = _identifier_pattern(identifiers)

    def substitute(match: re.Match[str]) -> str:
        item = match.group(0)
        start, end = match.span()
        before = text[start - 1] if start else ""
        after = text[end] if end < len(text) else ""
        if (_word(item[0]) and _word(before)) or (_word(item[-1]) and _word(after)):
            return item
        return escape_label(item) if escape else RECORDED_WITHHELD

    return pattern.sub(substitute, text)


_QUOTED_SEGMENT = re.compile(r"'([^'\n]*)'|\"([^\"\n]*)\"")


def _neutralize_quoted(match: re.Match[str]) -> str:
    inner = match.group(1) if match.group(1) is not None else match.group(2)
    if recorded_text_unsafe(inner):
        quote = match.group(0)[0]
        return quote + RECORDED_WITHHELD + quote
    return match.group(0)


def sanitize_recorded_message(
    value: Any, identifiers: tuple[str, ...] = (), quoted: tuple[str, ...] = ()
) -> str:
    """Neutralize unsafe recorded identifiers embedded in a verifier-generated message."""
    raw = str(value)
    if len(raw) > MAX_SAFETY_TEXT_CHARS:
        return WITHHELD
    replaced = replace_identifiers(raw, identifiers)
    if has_unsafe_characters(replaced, allow_whitespace=True):
        return WITHHELD
    text = replace_identifiers(clean_slot(replaced), identifiers)
    text = _QUOTED_SEGMENT.sub(_neutralize_quoted, text)
    if len(text) > MAX_RECORDED_MESSAGE_CHARS or recorded_text_unsafe(text):
        return WITHHELD
    escaped = replace_identifiers(text, quoted, escape=True)
    if recorded_text_unsafe(escaped):
        return WITHHELD
    return escaped


def sanitize_composite_identifier(value: Any, identifiers: tuple[str, ...] = ()) -> str:
    raw = str(value)
    text = replace_identifiers(raw, identifiers)
    if text == raw:
        return render_identifier(raw)
    if has_unsafe_characters(text, allow_whitespace=True):
        return RECORDED_WITHHELD
    cleaned = clean_slot(text)
    if len(cleaned) > MAX_RECORDED_MESSAGE_CHARS or recorded_text_unsafe(cleaned):
        return RECORDED_WITHHELD
    escaped = escape_label(cleaned)
    return RECORDED_WITHHELD if recorded_text_unsafe(escaped) else escaped


def anchor_recorded_unsafe(anchor: EvidenceAnchor) -> bool:
    if recorded_text_unsafe(anchor.statement):
        return True
    return any(recorded_text_unsafe(text) for text in _strings(anchor.facts))


_IDENTIFIER_SLOTS = frozenset({"benchmark", "metric", "unit", "path", "role"})
_MESSAGE_SLOTS = frozenset({"summary", "message", "provenance", "records"})


def _safe_other_slot(value: str, identifiers: tuple[str, ...]) -> str:
    replaced = replace_identifiers(value, identifiers)
    if has_unsafe_characters(replaced, allow_whitespace=True):
        return RECORDED_WITHHELD
    cleaned = clean_slot(replaced)
    if len(cleaned) > MAX_RECORDED_MESSAGE_CHARS or recorded_text_unsafe(cleaned):
        return RECORDED_WITHHELD
    return escape_label(cleaned)


def _context_identifier(value: Any, unsafe: tuple[str, ...]) -> str:
    text = str(value)
    if text in unsafe:
        return RECORDED_WITHHELD
    return render_identifier(value)


def _provenance_text(anchor: EvidenceAnchor, catalog: tuple[EvidenceAnchor, ...]) -> str:
    unsafe, quoted = catalog_identifiers(catalog)
    if anchor.anchor_id == "provenance":
        statuses = thaw(anchor.get("statuses", ()))
        if statuses:
            summary = "; ".join(
                f"{_context_identifier(p['field'], unsafe)}={_context_identifier(p['status'], unsafe)}"
                for p in statuses
            )
            return f"Provenance checks: {summary}."
        return "No provenance metadata was evaluated."
    return (
        f"Provenance field '{_context_identifier(anchor.get('field'), unsafe)}' has status "
        f"{_safe_other_slot(str(anchor.get('status')), unsafe)}. "
        f"{sanitize_recorded_message(anchor.get('message'), unsafe, quoted)}"
    )


def safe_anchor_statement(anchor: EvidenceAnchor, catalog: tuple[EvidenceAnchor, ...]) -> str:
    """Render one evidence anchor with unsafe recorded identifiers neutralized individually."""
    unsafe, quoted = catalog_identifiers(catalog)
    kind = anchor.kind
    if kind == "finding":
        return (
            f"{_safe_other_slot(str(anchor.get('severity')), unsafe)} finding "
            f"{_safe_other_slot(str(anchor.get('code')), unsafe)} for "
            f"'{sanitize_composite_identifier(anchor.get('subject'), unsafe)}': "
            f"{sanitize_recorded_message(anchor.get('message'), unsafe, quoted)}"
        )
    if kind == "provenance":
        return _provenance_text(anchor, catalog)
    if kind == "benchmark":
        description = anchor.get("verification_description")
        if not isinstance(description, str) or not description:
            description = (
                "passed independent verification"
                if anchor.get("independent_ok") is True
                else "failed independent verification"
            )
        return (
            f"Benchmark '{_context_identifier(anchor.get('benchmark_id'), unsafe)}' "
            f"{description}."
        )
    if kind == "artifact":
        return (
            f"Artifact '{_context_identifier(anchor.get('path'), unsafe)}' "
            f"(role '{_context_identifier(anchor.get('role'), unsafe)}') has status "
            f"{_safe_other_slot(str(anchor.get('status')), unsafe)}; "
            f"expected SHA-256={_safe_other_slot(str(anchor.get('expected_sha256') or 'unavailable'), unsafe)}; "
            f"actual SHA-256={_safe_other_slot(str(anchor.get('actual_sha256') or 'unavailable'), unsafe)}."
        )
    if kind == "metric":
        return _safe_metric_statement(anchor, unsafe)
    if kind == "assessment":
        prefix = anchor.statement.split(". ", 1)[0]
        return (
            f"{_safe_other_slot(prefix, unsafe)}. "
            f"{sanitize_recorded_message(anchor.get('summary'), unsafe, quoted)}"
        )
    if kind == "data_origin":
        return (
            f"The recorded data origin is {_safe_other_slot(str(anchor.get('classification')), unsafe)}. "
            f"{sanitize_recorded_message(anchor.get('summary'), unsafe, quoted)}"
        )
    return sanitize_recorded_message(anchor.statement, unsafe, quoted)


def _safe_metric_statement(anchor: EvidenceAnchor, unsafe: tuple[str, ...]) -> str:
    unit = anchor.get("unit")
    error, tolerance = format_error_comparison(
        anchor.get("recomputed_error"), anchor.get("tolerance")
    )
    values = [
        _safe_other_slot(value, unsafe)
        for value in (
            format_number(anchor.get("measured")),
            format_number(anchor.get("analytical")),
            error,
            tolerance,
        )
    ]
    check = "passed" if anchor.get("passed") else "failed"
    comparison = anchor.get("comparison_summary")
    if comparison is not None:
        return (
            f"For benchmark '{_context_identifier(anchor.get('benchmark_id'), unsafe)}', "
            f"metric '{_context_identifier(anchor.get('metric_name'), unsafe)}' "
            f"(unit: '{_context_identifier(unit if unit else 'unavailable', unsafe)}'), "
            f"{_safe_other_slot(str(comparison), unsafe)}; the independent check {check}."
        )
    return (
        f"For benchmark '{_context_identifier(anchor.get('benchmark_id'), unsafe)}', "
        f"metric '{_context_identifier(anchor.get('metric_name'), unsafe)}' "
        f"(unit: '{_context_identifier(unit if unit else 'unavailable', unsafe)}'), "
        f"measured={values[0]}, analytical={values[1]}, recomputed_error={values[2]}, "
        f"tolerance={values[3]}; the independent check {check}."
    )


def safe_template_slots(
    slots: dict[str, str],
    anchors: tuple[EvidenceAnchor, ...],
    catalog: tuple[EvidenceAnchor, ...],
) -> dict[str, str]:
    """Check each recorded slot before and after cleanup and neutralize only unsafe slots."""
    unsafe, quoted = catalog_identifiers(catalog)
    result: dict[str, str] = {}
    for key, value in slots.items():
        if key in _IDENTIFIER_SLOTS:
            result[key] = (
                RECORDED_WITHHELD if value in unsafe else render_identifier(value)
            )
        elif key == "subject":
            result[key] = sanitize_composite_identifier(value, unsafe)
        elif key == "records":
            result[key] = " ".join(safe_anchor_statement(anchor, catalog) for anchor in anchors)
        elif key == "provenance":
            result[key] = _provenance_text(anchors[0], catalog)
        elif key in _MESSAGE_SLOTS:
            result[key] = sanitize_recorded_message(value, unsafe, quoted)
        else:
            result[key] = _safe_other_slot(value, unsafe)
    return result
