"""Structural limits and final consistency checks for verification inputs and reports."""

from __future__ import annotations

from collections.abc import Mapping
import math
from typing import Any

from .io_safety import (
    MAX_ARTIFACTS,
    MAX_BENCHMARKS,
    MAX_METRICS,
    InputSafetyError,
    has_surrogate,
)
from .models import NormalizedEvidenceInput

_METRIC_FIELDS = ("measured", "analytical", "relative_error", "tolerance", "units")


def check_evidence_limits(data: NormalizedEvidenceInput) -> None:
    if len(data.artifacts) > MAX_ARTIFACTS:
        raise InputSafetyError(
            f"Report exceeds the limit of {MAX_ARTIFACTS} artifact manifest entries.",
            "INPUT_LIMIT_EXCEEDED",
        )
    if len(data.benchmarks) > MAX_BENCHMARKS:
        raise InputSafetyError(
            f"Report exceeds the limit of {MAX_BENCHMARKS} benchmarks.",
            "INPUT_LIMIT_EXCEEDED",
        )
    count = 0
    for bench in data.benchmarks:
        keys: set[str] = set()
        for name in _METRIC_FIELDS:
            values = getattr(bench, name)
            if isinstance(values, Mapping):
                keys.update(values)
        errors = bench.raw.get("error")
        if isinstance(errors, Mapping):
            keys.update(errors)
        count += len(keys)
        if count > MAX_METRICS:
            raise InputSafetyError(
                f"Report exceeds the limit of {MAX_METRICS} metrics.",
                "INPUT_LIMIT_EXCEEDED",
            )


def safe_source_path(path: str | None) -> str | None:
    if path is None:
        return None
    return path.encode("utf-8", "backslashreplace").decode("utf-8")


def report_content_problem(value: Any) -> str | None:
    """Return a description if a generated report contains non-finite or unencodable data."""
    stack = [value]
    while stack:
        node = stack.pop()
        if isinstance(node, float) and not math.isfinite(node):
            return "Verification produced or recorded a non-finite numeric value."
        if isinstance(node, str) and has_surrogate(node):
            return "Verification report contains a lone Unicode surrogate."
        if isinstance(node, dict):
            stack.extend(node.keys())
            stack.extend(node.values())
        elif isinstance(node, (list, tuple)):
            stack.extend(node)
    return None


def contains_nonfinite(value: Any) -> bool:
    stack = [value]
    while stack:
        node = stack.pop()
        if isinstance(node, float) and not math.isfinite(node):
            return True
        if isinstance(node, Mapping):
            stack.extend(node.values())
        elif isinstance(node, (list, tuple)):
            stack.extend(node)
    return False
