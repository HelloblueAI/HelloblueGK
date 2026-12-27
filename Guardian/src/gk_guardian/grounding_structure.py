"""Structural parsing of untrusted explanation payloads."""

from __future__ import annotations

from dataclasses import fields
import json
import math
from typing import Any

from .explanation_limits import (
    MAX_ASSERTIONS_PER_CLAIM,
    MAX_ASSERTION_TEXT_CHARS,
    MAX_CLAIM_TEXT_CHARS,
    MAX_EVIDENCE_REFS_PER_CLAIM,
    MAX_EXPLANATION_CLAIMS,
    MAX_EXPLANATION_JSON_CHARS,
)
from .explanation_models import (
    ClaimAssertion,
    ExplanationClaim,
    GroundedExplanation,
    GroundingViolation,
    SECTIONS,
)

HEADER_FIELDS = (
    "report_sha256",
    "verdict",
    "evidence_integrity",
    "numerical_consistency",
    "evidence_completeness",
    "data_origin",
)


def is_text(value: Any) -> bool:
    return type(value) is str and bool(value.strip()) and all(
        ch.isprintable() or ch in "\n\t" for ch in value
    )


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(value: str) -> Any:
    raise ValueError("non-finite JSON number")


def _payload(value: Any) -> dict[str, Any]:
    if type(value) is str and len(value) > MAX_EXPLANATION_JSON_CHARS:
        raise ExplanationLimitError(
            f"Explanation JSON exceeds the limit of {MAX_EXPLANATION_JSON_CHARS} characters."
        )
    if type(value) is str:
        value = json.loads(
            value, object_pairs_hook=_unique_object, parse_constant=_reject_constant
        )
    if type(value) is GroundedExplanation:
        return {f.name: getattr(value, f.name) for f in fields(GroundedExplanation)}
    if type(value) is dict:
        return value
    raise ValueError("explanation must be a GroundedExplanation, JSON object, or JSON string")


class ExplanationLimitError(ValueError):
    """An explanation exceeds a documented size limit."""


def _assertion(value: Any) -> ClaimAssertion:
    if type(value) is ClaimAssertion:
        field, item = value.field, value.value
    elif type(value) is dict and set(value) == {"field", "value"}:
        field, item = value["field"], value["value"]
    else:
        raise ValueError("assertion must contain exactly field and value")
    if not is_text(field):
        raise ValueError("assertion field must be a non-empty string")
    if len(field) > MAX_ASSERTION_TEXT_CHARS or (
        type(item) is str and len(item) > MAX_ASSERTION_TEXT_CHARS
    ):
        raise ExplanationLimitError(
            f"Assertion text exceeds the limit of {MAX_ASSERTION_TEXT_CHARS} characters."
        )
    if not all(ch.isprintable() for ch in field) or (
        type(item) is str and not all(ch.isprintable() for ch in item)
    ):
        raise ValueError("assertion contains control, invisible, or invalid Unicode characters")
    if item is not None and type(item) not in (str, int, float, bool):
        raise ValueError("assertion value must be a JSON scalar")
    if type(item) is float and not math.isfinite(item):
        raise ValueError("assertion value must be finite")
    return ClaimAssertion(field, item)


def _claim_mapping(value: Any) -> dict[str, Any]:
    if type(value) is ExplanationClaim:
        return {
            "section": value.section,
            "text": value.text,
            "evidence_refs": value.evidence_refs,
            "assertions": value.assertions,
            "template_id": value.template_id,
        }
    if type(value) is not dict:
        raise ValueError("claim must be an object")
    required = {"section", "text", "evidence_refs"}
    # A structured selection may omit text entirely; Guardian then renders it.
    if "text" not in value and type(value.get("template_id")) is str:
        required = {"section", "evidence_refs"}
    if not required.issubset(value) or set(value) - required - {"assertions", "template_id"}:
        raise ValueError("claim has missing or unknown fields")
    return value


def _check_claim_limits(data: dict[str, Any]) -> None:
    checks = (
        ("text", str, MAX_CLAIM_TEXT_CHARS),
        ("assertions", (list, tuple), MAX_ASSERTIONS_PER_CLAIM),
        ("evidence_refs", (list, tuple), MAX_EVIDENCE_REFS_PER_CLAIM),
        ("template_id", str, 128),
    )
    for name, kinds, limit in checks:
        item = data.get(name)
        if isinstance(item, kinds) and len(item) > limit:
            raise ExplanationLimitError(f"Claim {name} exceeds the limit of {limit}.")


def _parse_claim(value: Any, index: int, violations: list[GroundingViolation]) -> ExplanationClaim | None:
    try:
        data = _claim_mapping(value)
        _check_claim_limits(data)
        section = data["section"]
        if not is_text(section) or section not in SECTIONS:
            raise ValueError("claim section is invalid")
        text = data.get("text", "")
        # An unresolved selection remains empty after normalization and is
        # rejected by template validation; explicitly supplied empty text is invalid.
        unresolved = (
            type(value) is ExplanationClaim
            and type(text) is str
            and text == ""
            and type(value.template_id) is str
        )
        if "text" in data and not unresolved and not is_text(text):
            raise ValueError("claim text must be a non-empty printable string")
        template_id = data.get("template_id")
        if template_id is not None and type(template_id) is not str:
            violations.append(
                GroundingViolation(
                    "UNSUPPORTED_CLAIM_TEMPLATE",
                    "Claim template_id must be an approved template identifier.",
                    index,
                )
            )
            template_id = ""
        refs = data["evidence_refs"]
        if type(refs) not in (list, tuple):
            raise ValueError("evidence_refs must be a list or tuple")
        if not refs:
            violations.append(
                GroundingViolation("MISSING_EVIDENCE_REFS", "Claim has no evidence references.", index)
            )
        if not all(is_text(ref) for ref in refs):
            raise ValueError("evidence references must be non-empty strings")
        if len(set(refs)) != len(refs):
            raise ValueError("claim contains duplicate evidence references")
        assertions = data.get("assertions", ())
        if type(assertions) not in (list, tuple):
            raise ValueError("assertions must be a list or tuple")
        return ExplanationClaim(
            section,
            text,
            tuple(refs),
            tuple(_assertion(a) for a in assertions),
            template_id=template_id,
        )
    except ExplanationLimitError as exc:
        violations.append(GroundingViolation("EXPLANATION_LIMIT_EXCEEDED", str(exc), index))
        return None
    except (ValueError, TypeError, AttributeError) as exc:
        violations.append(GroundingViolation("MALFORMED_CLAIM", str(exc), index))
        return None


def normalize_explanation(
    value: Any,
) -> tuple[GroundedExplanation | None, list[GroundingViolation]]:
    """Convert an untrusted payload into a detached, structurally checked explanation."""
    violations: list[GroundingViolation] = []
    try:
        data = _payload(value)
    except ExplanationLimitError as exc:
        return None, [GroundingViolation("EXPLANATION_LIMIT_EXCEEDED", str(exc))]
    except (ValueError, TypeError, RecursionError):
        return None, [
            GroundingViolation("MALFORMED_EXPLANATION", "Explanation is not a valid structured payload.")
        ]
    expected = set(HEADER_FIELDS) | {"claims"}
    if set(data) != expected:
        violations.append(
            GroundingViolation(
                "MALFORMED_EXPLANATION", "Explanation has missing or unknown top-level fields."
            )
        )
    header: dict[str, str] = {}
    for name in HEADER_FIELDS:
        item = data.get(name)
        if is_text(item):
            header[name] = item
        else:
            violations.append(
                GroundingViolation("MALFORMED_FIELD", f"Field '{name}' must be a non-empty string.")
            )
    claims = data.get("claims")
    if type(claims) in (list, tuple) and len(claims) > MAX_EXPLANATION_CLAIMS:
        return None, [
            GroundingViolation(
                "EXPLANATION_LIMIT_EXCEEDED",
                f"Explanation exceeds the limit of {MAX_EXPLANATION_CLAIMS} claims.",
            )
        ]
    parsed: list[ExplanationClaim] = []
    if type(claims) not in (list, tuple) or not claims:
        violations.append(
            GroundingViolation("MALFORMED_FIELD", "Claims must be a non-empty list or tuple.")
        )
    else:
        for index, claim in enumerate(claims):
            result = _parse_claim(claim, index, violations)
            if result is not None:
                parsed.append(result)
    if len(header) != len(HEADER_FIELDS):
        return None, violations
    return GroundedExplanation(**header, claims=tuple(parsed)), violations
