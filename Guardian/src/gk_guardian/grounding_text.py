"""Citation and numeric consistency checks for explanation prose."""

from __future__ import annotations

import re
from typing import Any, Iterator

from .explanation_models import EvidenceAnchor, ExplanationClaim, FrozenFacts, GroundingViolation
from .explanation_recorded import has_unsafe_characters, identifier_unsafe, recorded_text_unsafe

NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
_NUM_RE = re.compile(
    r"(?<![\w.])(" + NUMBER + r")(?![\w])(?:\s*(%|percent\b))?",
    re.IGNORECASE,
)
_ANCHOR_RE = re.compile(
    r"\b(?:finding:[A-Za-z_]+:\d+|metric:\d+(?::\d+)?|benchmark:\d+|"
    r"artifact:\d+|provenance:\d+|assessment:[A-Za-z_]+)\b"
)
_CODE_RE = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")
_HASH_RE = re.compile(r"(?<![A-Za-z0-9.])[A-Fa-f0-9]{12,}(?![A-Za-z0-9]|\.\d)")
_EXPLICIT_HASH_RE = re.compile(
    r'''\bSHA-?256\s*(?:=|:|is\b)\s*[\x60'"]?([^\s\x60'";,)]+)''', re.IGNORECASE
)
_QUOTED_NAME_RE = re.compile(
    r"\b(finding(?:[ _]code)?|benchmark(?:_id)?|metric(?:_name)?|artifact(?:[ _]path)?)"
    r'''\s*(?:(?:=|:|named|called)\s*)?([\x60'"])([^\n]+?)\2''',
    re.IGNORECASE,
)
_ASSIGNED_NAME_RE = re.compile(
    r'''\b(finding_code|benchmark_id|metric_name|artifact_path)\s*[:=]\s*([^\s,;\x60'"]+)''',
    re.IGNORECASE,
)
_BARE_NAME_RE = re.compile(
    r"\b(finding|benchmark|metric)\s+(?:named\s+|called\s+)?"
    r"([A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+)",
    re.IGNORECASE,
)

_RATIO_FIELDS = frozenset({"reported_error", "recomputed_error", "tolerance"})
_STATUS_WORDS = frozenset(
    {
        "VERIFIED_REQUIRES_HUMAN_REVIEW",
        "INCOMPLETE_EVIDENCE",
        "EVIDENCE_INTEGRITY",
        "NUMERICAL_CONSISTENCY",
        "EVIDENCE_COMPLETENESS",
    }
)

_FIELD_ALIASES = {
    "finding_code": "code",
    "artifact_path": "path",
    "recomputed_relative_error": "recomputed_error",
    "reported_relative_error": "reported_error",
}
_ASSERTABLE = frozenset(
    {
        "code",
        "subject",
        "severity",
        "benchmark_id",
        "metric_name",
        "measured",
        "analytical",
        "unit",
        "reported_error",
        "recomputed_error",
        "tolerance",
        "passed",
        "path",
        "status",
        "sha256",
        "expected_sha256",
        "actual_sha256",
        "verdict",
        "classification",
    }
)


def walk_values(value: Any) -> Iterator[tuple[str, Any]]:
    """Yield nested fact keys and scalar values."""
    if isinstance(value, FrozenFacts):
        for key, item in value.items:
            if isinstance(item, (FrozenFacts, tuple)):
                yield from walk_values(item)
            else:
                yield key, item
    elif isinstance(value, tuple):
        for item in value:
            yield from walk_values(item)


def _numeric(value: Any) -> bool:
    return type(value) in (int, float)


def _mask(text: str, tokens: list[str]) -> str:
    for token in sorted({t for t in tokens if t}, key=len, reverse=True):
        text = re.sub(
            r"(?<![A-Za-z0-9_])" + re.escape(token) + r"(?![A-Za-z0-9_])",
            " ",
            text,
        )
    return text


def _identifier_tokens(anchors: list[EvidenceAnchor] | tuple[EvidenceAnchor, ...]) -> list[str]:
    tokens = ["SHA-256", "SHA256", "sha256"]
    keys = {
        "code", "subject", "benchmark_id", "metric_name", "path", "unit",
        "solver", "solver_version", "field", "role", "expected_sha256", "actual_sha256",
    }
    for anchor in anchors:
        tokens.append(anchor.anchor_id)
        for key, value in walk_values(anchor.facts):
            if key in keys and isinstance(value, str) and value:
                tokens.append(value)
    return tokens


def _names(catalog: tuple[EvidenceAnchor, ...], kind: str) -> set[str]:
    key = {
        "finding": "code",
        "benchmark": "benchmark_id",
        "metric": "metric_name",
        "artifact": "path",
    }[kind]
    result: set[str] = set()
    for anchor in catalog:
        if kind == "benchmark" and anchor.kind != "benchmark":
            continue
        value = anchor.get(key)
        if isinstance(value, str):
            result.add(value)
    return result


def _kind(label: str) -> str:
    return re.split(r"[ _]", label.lower())[0]


def _check_named(
    text: str,
    cited: list[EvidenceAnchor],
    catalog: tuple[EvidenceAnchor, ...],
    index: int,
) -> list[GroundingViolation]:
    violations: list[GroundingViolation] = []
    matches: list[tuple[str, str]] = []
    for match in _QUOTED_NAME_RE.finditer(text):
        matches.append((_kind(match.group(1)), match.group(3)))
    for pattern in (_ASSIGNED_NAME_RE, _BARE_NAME_RE):
        for match in pattern.finditer(text):
            matches.append((_kind(match.group(1)), match.group(2).rstrip(".")))
    for kind, name in matches:
        if name not in _names(catalog, kind):
            violations.append(
                GroundingViolation(
                    f"UNKNOWN_{kind.upper()}",
                    f"Claim refers to a {kind} that is not recorded in the verification report.",
                    index,
                )
            )
        elif name not in _names(tuple(cited), kind):
            violations.append(
                GroundingViolation(
                    "UNCITED_EVIDENCE",
                    f"Claim mentions a {kind} without citing its evidence anchor.",
                    index,
                )
            )
    return violations


def _known_codes(catalog: tuple[EvidenceAnchor, ...] | list[EvidenceAnchor]) -> set[str]:
    codes = set(_STATUS_WORDS)
    for anchor in catalog:
        codes.update(_CODE_RE.findall(anchor.statement))
        for _, value in walk_values(anchor.facts):
            if isinstance(value, str):
                codes.update(_CODE_RE.findall(value))
    return codes


def _hashes(anchors: tuple[EvidenceAnchor, ...] | list[EvidenceAnchor]) -> set[str]:
    hashes: set[str] = set()
    for anchor in anchors:
        texts = [anchor.statement]
        texts.extend(v for _, v in walk_values(anchor.facts) if isinstance(v, str))
        for text in texts:
            hashes.update(m.group(0).lower() for m in _HASH_RE.finditer(text))
    return hashes


def _hash_matches(value: str, hashes: set[str]) -> bool:
    candidate = value.lower()
    if len(candidate) < 8 or not re.fullmatch(r"[a-f0-9]+", candidate):
        return False
    return any(h.startswith(candidate) for h in hashes)


def _check_hashes(
    text: str,
    cited: list[EvidenceAnchor],
    catalog: tuple[EvidenceAnchor, ...],
    index: int,
) -> list[GroundingViolation]:
    candidates = [
        m.group(0)
        for m in _HASH_RE.finditer(text)
        if len(m.group(0)) >= 40 or any(c.isdigit() for c in m.group(0))
    ]
    for match in _EXPLICIT_HASH_RE.finditer(text):
        value = match.group(1).rstrip(".")
        if value.lower() not in {"unavailable", "none", "missing"}:
            candidates.append(value)
    violations: list[GroundingViolation] = []
    all_hashes, cited_hashes = _hashes(catalog), _hashes(cited)
    for candidate in dict.fromkeys(candidates):
        if not _hash_matches(candidate, all_hashes):
            violations.append(
                GroundingViolation("UNKNOWN_ARTIFACT_HASH", "Claim contains an unrecorded hash.", index)
            )
        elif not _hash_matches(candidate, cited_hashes):
            violations.append(
                GroundingViolation(
                    "UNCITED_EVIDENCE", "Claim mentions a hash without citing its evidence anchor.", index
                )
            )
    return violations


def check_references(
    claim: ExplanationClaim,
    cited: list[EvidenceAnchor],
    catalog: tuple[EvidenceAnchor, ...],
    index: int,
) -> list[GroundingViolation]:
    """Check identifiers mentioned in prose against the report and cited anchors."""
    text = claim.text
    violations = _check_named(text, cited, catalog, index)
    by_id = {a.anchor_id: a for a in catalog}
    for match in _ANCHOR_RE.finditer(text):
        ref = match.group(0)
        if ref not in by_id:
            violations.append(
                GroundingViolation("UNKNOWN_EVIDENCE_REF", "Claim mentions an unknown evidence anchor.", index)
            )
        elif ref not in claim.evidence_refs:
            violations.append(
                GroundingViolation("UNCITED_EVIDENCE", "Claim mentions an anchor that it does not cite.", index)
            )
    codes = _known_codes(catalog)
    finding_codes = _names(catalog, "finding")
    cited_codes = _known_codes(cited)
    for code in _CODE_RE.findall(text):
        if code not in codes:
            violations.append(
                GroundingViolation("UNKNOWN_FINDING_CODE", "Claim mentions an unrecorded identifier or code.", index)
            )
        elif code in finding_codes and code not in cited_codes:
            violations.append(
                GroundingViolation(
                    "UNCITED_EVIDENCE", "Claim mentions a finding code without citing that finding.", index
                )
            )
    violations.extend(_check_hashes(text, cited, catalog, index))
    return violations


def _add_text_numbers(text: str, plain: list[float], percentages: list[float]) -> None:
    for match in _NUM_RE.finditer(text):
        value = float(match.group(1))
        if match.group(2):
            percentages.append(value)
        else:
            plain.append(value)


def _allowed_numbers(cited: list[EvidenceAnchor]) -> tuple[list[float], list[float]]:
    plain: list[float] = []
    percentages: list[float] = []
    tokens = _identifier_tokens(cited)
    for anchor in cited:
        for key, value in walk_values(anchor.facts):
            if _numeric(value):
                plain.append(float(value))
                if key in _RATIO_FIELDS:
                    percentages.append(float(value) * 100.0)
            elif isinstance(value, str):
                _add_text_numbers(_mask(value, tokens), plain, percentages)
        _add_text_numbers(_mask(anchor.statement, tokens), plain, percentages)
    return plain, percentages


def _number_matches(raw: str, percentage: bool, allowed: list[float]) -> bool:
    value = float(raw)
    for candidate in allowed:
        if value == candidate:
            return True
        formatted = f"{candidate:.4f}" if percentage else f"{candidate:.6g}"
        if value == float(formatted):
            return True
    return False


_LABEL_RE = re.compile(
    r"\b(measured(?: value)?|analytical(?: value)?|"
    r"recomputed(?:[ _]relative)?[ _]error|reported(?:[ _]relative)?[ _]error|"
    r"relative[ _]error|tolerance)"
    r"\s*(?:=|:|\bis\b|\bwas\b|\bof\b)\s*(" + NUMBER + r")"
    r"(?:\s*(%|percent\b))?",
    re.IGNORECASE,
)


def _label_field(label: str) -> str:
    label = label.lower().replace("_", " ")
    if label.startswith("measured"):
        return "measured"
    if label.startswith("analytical"):
        return "analytical"
    if label.startswith("reported"):
        return "reported_error"
    if label == "tolerance":
        return "tolerance"
    return "recomputed_error"


def _relevant_metrics(text: str, cited: list[EvidenceAnchor]) -> list[EvidenceAnchor]:
    metrics = [a for a in cited if a.kind == "metric"]
    mentioned = [
        a for a in metrics
        if isinstance(a.get("metric_name"), str) and a.get("metric_name") in text
    ]
    return mentioned if len(mentioned) == 1 else metrics


def _field_matches(raw: str, percentage: bool, field: str, metric: EvidenceAnchor) -> bool:
    value = metric.get(field)
    if not _numeric(value):
        return False
    if percentage:
        if field not in _RATIO_FIELDS:
            return False
        return _number_matches(raw, True, [float(value) * 100.0])
    return _number_matches(raw, False, [float(value)])


def _check_labeled(
    text: str, metrics: list[EvidenceAnchor], index: int
) -> list[GroundingViolation]:
    violations: list[GroundingViolation] = []
    if not metrics:
        return violations
    for match in _LABEL_RE.finditer(text):
        field = _label_field(match.group(1))
        raw, percentage = match.group(2), bool(match.group(3))
        matching = [m for m in metrics if _field_matches(raw, percentage, field, m)]
        if not matching:
            violations.append(
                GroundingViolation(
                    "NUMERIC_CONTRADICTION",
                    f"Claim gives a value for '{field}' that differs from the cited metric.",
                    index,
                )
            )
            continue
        violations.extend(_check_trailing_unit(text[match.end():], matching, index))
    return violations


_COMMON_UNITS = frozenset(
    {"mm", "cm", "m", "km", "in", "ft", "MPa", "kPa", "GPa", "Pa", "N", "kN", "kg", "g", "s", "ms", "Hz", "K", "C"}
)


def _check_trailing_unit(
    rest: str, metrics: list[EvidenceAnchor], index: int
) -> list[GroundingViolation]:
    match = re.match(r"\s*([A-Za-z]+)\b", rest)
    if not match:
        return []
    unit = match.group(1)
    if unit not in _COMMON_UNITS:
        return []
    if any(m.get("unit") == unit for m in metrics):
        return []
    return [GroundingViolation("UNIT_CONTRADICTION", "Claim gives a unit that differs from the cited metric.", index)]


def check_numbers(
    claim: ExplanationClaim,
    cited: list[EvidenceAnchor],
    index: int,
) -> list[GroundingViolation]:
    """Reject numeric values unsupported by the cited evidence."""
    tokens = _identifier_tokens(cited)
    text = _mask(claim.text, tokens)
    text = _HASH_RE.sub(
        lambda match: " " if any(c.isalpha() for c in match.group(0)) else match.group(0),
        text,
    )
    plain, percentages = _allowed_numbers(cited)
    violations: list[GroundingViolation] = []
    for match in _NUM_RE.finditer(text):
        percentage = bool(match.group(2))
        allowed = percentages if percentage else plain
        if not _number_matches(match.group(1), percentage, allowed):
            violations.append(
                GroundingViolation(
                    "NUMERIC_CONTRADICTION",
                    "Claim contains a numeric value not supported by its cited evidence.",
                    index,
                )
            )
    metrics = _relevant_metrics(claim.text, cited)
    violations.extend(_check_labeled(text, metrics, index))
    for match in re.finditer(r"\bunits?\s*[:=]\s*([^\s,;)]+)", claim.text, re.IGNORECASE):
        unit = match.group(1).rstrip('.').strip(chr(96) + chr(39) + chr(34))
        if metrics and not any((m.get("unit") or "unavailable") == unit for m in metrics):
            violations.append(
                GroundingViolation(
                    "UNIT_CONTRADICTION",
                    "Claim gives a unit that differs from the cited metric.",
                    index,
                )
            )
    return violations


def _assertion_values(anchor: EvidenceAnchor, field: str) -> list[Any]:
    if field == "sha256":
        return [
            anchor.get(k) for k in ("expected_sha256", "actual_sha256")
            if anchor.get(k) is not None
        ]
    value = anchor.get(field)
    keys = {k for k, _ in anchor.facts.items}
    return [value] if field in keys else []


def _same(field: str, expected: Any, actual: Any) -> bool:
    if field in {"sha256", "expected_sha256", "actual_sha256"} and isinstance(actual, str):
        return isinstance(expected, str) and _hash_matches(actual, {expected.lower()})
    if _numeric(expected) and _numeric(actual):
        return expected == actual
    return type(expected) is type(actual) and expected == actual


def _unsafe_assertion(field: str, value: Any) -> str:
    if has_unsafe_characters(field) or (
        isinstance(value, str) and has_unsafe_characters(value)
    ):
        return "Assertion contains control, invisible, or invalid Unicode characters."
    if recorded_text_unsafe(field):
        return "Assertion field contains unsafe or unsupported recorded wording."
    if isinstance(value, str) and identifier_unsafe(value):
        return "Assertion value contains unsafe or unsupported recorded wording."
    return ""


def check_assertions(
    claim: ExplanationClaim,
    cited: list[EvidenceAnchor],
    catalog: tuple[EvidenceAnchor, ...],
    index: int,
) -> list[GroundingViolation]:
    """Validate optional structured assertions against cited anchors."""
    violations: list[GroundingViolation] = []
    unknown_codes = {
        "code": "UNKNOWN_FINDING_CODE",
        "benchmark_id": "UNKNOWN_BENCHMARK",
        "metric_name": "UNKNOWN_METRIC",
        "sha256": "UNKNOWN_ARTIFACT_HASH",
        "expected_sha256": "UNKNOWN_ARTIFACT_HASH",
        "actual_sha256": "UNKNOWN_ARTIFACT_HASH",
        "path": "UNKNOWN_ARTIFACT",
    }
    for assertion in claim.assertions:
        field = _FIELD_ALIASES.get(assertion.field, assertion.field)
        unsafe = _unsafe_assertion(assertion.field, assertion.value)
        if (
            not unsafe
            and isinstance(assertion.value, str)
            and any(assertion.value in anchor.contextual_unsafe for anchor in catalog[:1])
        ):
            unsafe = "Assertion value contradicts the deterministic verification report."
        if unsafe:
            violations.append(GroundingViolation("UNSAFE_ASSERTION", unsafe, index))
            continue
        if field not in _ASSERTABLE:
            violations.append(
                GroundingViolation("MALFORMED_ASSERTION", "Claim contains an unsupported assertion field.", index)
            )
            continue
        if any(_same(field, v, assertion.value) for a in cited for v in _assertion_values(a, field)):
            continue
        code = "ASSERTION_CONTRADICTION"
        if field in unknown_codes:
            exists = any(
                _same(field, v, assertion.value)
                for a in catalog for v in _assertion_values(a, field)
            )
            code = "UNCITED_EVIDENCE" if exists else unknown_codes[field]
        elif field in {"measured", "analytical", "reported_error", "recomputed_error", "tolerance"}:
            code = "NUMERIC_CONTRADICTION"
        violations.append(
            GroundingViolation(code, f"Assertion for '{field}' is not supported by the cited evidence.", index)
        )
    return violations
