"""Collect and compare every recorded specification-traceability declaration."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .models import Finding, NormalizedBenchmark, NormalizedEvidenceInput

FIELDS = ("case_id", "revision", "load_case_id", "spec_artifact", "spec_sha256")
SPEC_CONTAINERS = ("traceability", "specification", "spec")
WRAPPERS = ("details", "metadata", "provenance")


@dataclass(frozen=True)
class Declaration:
    location: str
    key: str
    value: Any


def comparable(key: str, value: Any) -> str:
    if key == "spec_sha256" and isinstance(value, str):
        return "s:" + value.strip().lower()
    if key == "revision" and isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return "s:" + str(value)
    if isinstance(value, str):
        return "s:" + value.strip()
    return "r:" + repr(value)


def _prefix(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def collect(
    record: Mapping[str, Any],
    path: str = "",
    *,
    in_spec: bool = False,
    seen: set[int] | None = None,
) -> list[Declaration]:
    """Read flat identifiers and identifiers nested in traceability or specification objects."""
    visited = seen if seen is not None else set()
    if id(record) in visited:
        return []
    visited.add(id(record))
    out = [
        Declaration(_prefix(path, key), key, record[key])
        for key in FIELDS
        if key in record
    ]
    if in_spec and "sha256" in record:
        out.append(Declaration(_prefix(path, "sha256"), "spec_sha256", record["sha256"]))
    for key in SPEC_CONTAINERS + WRAPPERS:
        child = record.get(key)
        if isinstance(child, Mapping):
            out.extend(
                collect(
                    child,
                    _prefix(path, key),
                    in_spec=key in ("specification", "spec"),
                    seen=visited,
                )
            )
    return out


def report_declarations(payload: Mapping[str, Any]) -> list[Declaration]:
    return collect(payload)


def local_declarations(
    data: NormalizedEvidenceInput, bench: NormalizedBenchmark
) -> list[Declaration]:
    if data.input_format == "single_benchmark_report":
        return collect(bench.details, f"{bench.name}.details")
    seen: set[int] = set()
    out = collect(bench.raw, bench.name, seen=seen)
    out.extend(collect(bench.details, f"{bench.name}.details", seen=seen))
    return out


def conflicts(subject: str, declarations: list[Declaration]) -> list[Finding]:
    out: list[Finding] = []
    first: dict[str, Declaration] = {}
    for item in declarations:
        previous = first.setdefault(item.key, item)
        if comparable(item.key, previous.value) != comparable(item.key, item.value):
            out.append(
                Finding(
                    code="CONFLICTING_SPEC_TRACEABILITY",
                    category="failed",
                    subject=subject,
                    message=(
                        f"Conflicting values for '{item.key}': {previous.location}="
                        f"{previous.value!r} and {item.location}={item.value!r}."
                    ),
                )
            )
    return out


def manifest_declarations(
    item: Mapping[str, Any], index: int
) -> list[Declaration]:
    """Identifiers declared on a manifest entry; its sha256 remains the manifest hash."""
    path = f"artifacts[{index}]"
    out = [
        Declaration(f"{path}.{key}", key, item[key])
        for key in FIELDS
        if key in item
    ]
    for key in SPEC_CONTAINERS:
        child = item.get(key)
        if isinstance(child, Mapping):
            out.extend(collect(child, f"{path}.{key}", in_spec=key != "traceability"))
    return out
