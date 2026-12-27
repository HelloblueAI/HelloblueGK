"""Authorization and prompt-bundle helpers for Guardian explanations."""

from __future__ import annotations

from typing import Any

from .explanation_models import (
    AXES,
    EvidenceAnchor,
    VerificationReport,
    json_safe,
)
from .explanation_safety import WITHHELD, ExternalAIConfig, detect_prompt_injection

_ABSENT = object()
_REDACTED = "[REDACTED]"
_REDACTED_SAFE_FACTS = frozenset(
    {
        "verdict",
        "axis",
        "status",
        "classification",
        "code",
        "severity",
        "passed",
        "independent_ok",
        "contradicts_claimed_ok",
        "contradiction",
    }
)


def declared_transmission(provider: Any) -> list[Any]:
    values = [
        getattr(provider, attr, _ABSENT)
        for attr in ("is_external", "requires_external_transmission")
    ]
    return [value for value in values if value is not _ABSENT]


def resolve_authorization(
    allow_external_ai: bool, config: ExternalAIConfig | None
) -> bool | None:
    if type(allow_external_ai) is not bool:
        return None
    if config is None:
        return allow_external_ai
    if type(config) is not ExternalAIConfig or type(config.allow_external_ai) is not bool:
        return None
    return allow_external_ai or config.allow_external_ai


def redact_anchor(anchor: EvidenceAnchor) -> dict[str, Any]:
    facts = {
        key: json_safe(value)
        for key, value in anchor.facts.items
        if key in _REDACTED_SAFE_FACTS
    }
    if anchor.kind == "finding":
        statement = f"{anchor.get('severity')} finding {anchor.get('code')}; details redacted."
    elif anchor.kind == "verdict":
        statement = f"Guardian's overall verdict is {anchor.get('verdict')}."
    elif anchor.kind == "assessment":
        statement = f"{anchor.get('axis')} is {anchor.get('status')}; details redacted."
    else:
        statement = f"{anchor.kind} evidence; details redacted."
    return {
        "anchor_id": anchor.anchor_id,
        "kind": anchor.kind,
        "statement": statement,
        "facts": facts,
    }


def redact_report(report: VerificationReport) -> dict[str, Any]:
    data: dict[str, Any] = {
        "guardian_schema_version": report.guardian_schema_version,
        "verdict": report.verdict,
        "redacted": True,
        "evidence_classification": {
            "classification": report.evidence_classification.classification,
        },
        "assessment": {
            axis: {"status": getattr(report.assessment, axis).status}
            for axis in AXES
        },
    }
    for category in ("failed", "missing", "human_review", "passed"):
        data[category] = [
            {"code": f.code, "category": f.category, "subject": _REDACTED, "message": _REDACTED}
            for f in getattr(report, category)
        ]
    return data


def neutralize_prompt_data(value: Any) -> Any:
    """Withhold recognized prompt-injection text from exported prompt data."""
    if isinstance(value, str):
        return WITHHELD if detect_prompt_injection(value) else value
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for i, (key, item) in enumerate(value.items()):
            name = str(key)
            if detect_prompt_injection(name):
                name = f"[withheld key {i}]"
            result[name] = neutralize_prompt_data(item)
        return result
    if isinstance(value, list):
        return [neutralize_prompt_data(item) for item in value]
    return value
