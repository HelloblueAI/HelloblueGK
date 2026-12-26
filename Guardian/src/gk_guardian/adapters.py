"""Provider-neutral input adapters for GK Guardian.

Supports:
1. Generic Guardian verification payloads.
2. Single-benchmark simulation JSON reports (e.g., Phase 5 raw cantilever beam output).
3. Multi-benchmark evidence bundles (e.g., Phase 5.1 schema_version 1.0.0 bundles).

Guardian never imports simulation provider packages and never fabricates missing fields.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .models import NormalizedBenchmark, NormalizedEvidenceInput


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def _extract_str(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    return None


def _normalize_single_benchmark(
    name: str,
    raw: Mapping[str, Any],
    *,
    fallback_evidence_type: str | None = None,
) -> NormalizedBenchmark:
    details = _as_dict(raw.get("details"))
    solver = _extract_str(raw.get("solver")) or _extract_str(details.get("solver"))
    solver_version = _extract_str(raw.get("solver_version")) or _extract_str(
        details.get("solver_version")
    )
    evidence_type = (
        _extract_str(raw.get("evidence_type"))
        or _extract_str(raw.get("source_type"))
        or _extract_str(details.get("evidence_type"))
        or fallback_evidence_type
    )
    return NormalizedBenchmark(
        name=name,
        solver=solver,
        solver_version=solver_version,
        claimed_ok=raw.get("ok"),
        measured=_as_dict(raw.get("measured")),
        analytical=_as_dict(raw.get("analytical")),
        relative_error=_as_dict(raw.get("relative_error")),
        tolerance=_as_dict(raw.get("tolerance")),
        units=_as_dict(raw.get("units") or details.get("units")),
        details=details,
        evidence_type=evidence_type,
        raw=dict(raw),
    )


def _issue(code: str, subject: str, message: str) -> dict[str, str]:
    return {"code": code, "subject": subject, "message": message}


def _type_name(value: Any) -> str:
    return "null" if value is None else type(value).__name__


def _collect_artifacts(
    payload: Mapping[str, Any],
    issues: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Collect artifact manifest entries, recording malformed containers/entries instead of dropping them."""
    artifacts: list[dict[str, Any]] = []
    if "artifacts" not in payload:
        return artifacts
    raw_artifacts = payload.get("artifacts")
    if raw_artifacts is None:
        return artifacts
    if not isinstance(raw_artifacts, list):
        issues.append(
            _issue(
                "MALFORMED_ARTIFACTS_CONTAINER",
                "artifacts",
                "Field 'artifacts' must be a list of artifact manifest objects, got "
                f"{_type_name(raw_artifacts)}.",
            )
        )
        return artifacts
    for idx, item in enumerate(raw_artifacts):
        if isinstance(item, Mapping):
            artifacts.append(dict(item))
        else:
            issues.append(
                _issue(
                    "MALFORMED_ARTIFACT_ENTRY",
                    f"artifacts[{idx}]",
                    f"Artifact manifest entry artifacts[{idx}] must be an object, got "
                    f"{_type_name(item)}; it was not silently ignored.",
                )
            )
    return artifacts


def _check_benchmark_entry(
    label: str,
    value: Any,
    issues: list[dict[str, str]],
) -> bool:
    """Return True when a benchmark entry is an object; otherwise record a malformed-entry failure."""
    if not isinstance(value, Mapping):
        issues.append(
            _issue(
                "MALFORMED_BENCHMARK_ENTRY",
                label,
                f"Benchmark entry {label} must be an object, got {_type_name(value)}; "
                "it was not silently ignored.",
            )
        )
        return False
    if not value:
        issues.append(
            _issue(
                "MALFORMED_BENCHMARK_ENTRY",
                label,
                f"Benchmark entry {label} is an empty object with no benchmark structure.",
            )
        )
        return False
    return True


def normalize_input(
    payload: Mapping[str, Any],
    *,
    source_path: str | None = None,
) -> NormalizedEvidenceInput:
    """Normalize supported provider-neutral report payloads without inventing missing fields."""
    top_evidence_type = _extract_str(payload.get("evidence_type")) or _extract_str(
        payload.get("source_type")
    )
    generated_at = payload.get("generated_at_utc")
    if generated_at is None:
        generated_at = payload.get("timestamp")

    git_info = _as_dict(payload.get("git"))
    if "commit_sha" not in git_info and "commit_sha" in payload:
        git_info["commit_sha"] = payload.get("commit_sha")

    ci_info = _as_dict(payload.get("ci"))
    if "run_url" not in ci_info and "ci_run_url" in payload:
        ci_info["run_url"] = payload.get("ci_run_url")

    env_info = _as_dict(payload.get("environment"))

    structural_issues: list[dict[str, str]] = []
    artifacts = _collect_artifacts(payload, structural_issues)

    # Format 1: Multi-benchmark evidence bundle (e.g., Phase 5.1 bundle or generic suite)
    raw_benchmarks = payload.get("benchmarks")
    if isinstance(raw_benchmarks, Mapping):
        input_format = (
            "evidence_bundle_v1"
            if payload.get("schema_version") == "1.0.0"
            else "multi_benchmark_report"
        )
        benchmarks = [
            _normalize_single_benchmark(
                str(bench_key),
                bench_val,
                fallback_evidence_type=top_evidence_type,
            )
            for bench_key, bench_val in raw_benchmarks.items()
            if _check_benchmark_entry(f"benchmarks.{bench_key}", bench_val, structural_issues)
        ]
        return NormalizedEvidenceInput(
            input_format=input_format,
            source_path=source_path,
            claimed_overall_ok=payload.get("ok"),
            generated_at_utc=generated_at,
            evidence_type=top_evidence_type,
            git=git_info,
            ci=ci_info,
            environment=env_info,
            benchmarks=benchmarks,
            artifacts=artifacts,
            raw_metadata={
                "schema_version": payload.get("schema_version"),
                "code": payload.get("code"),
                "message": payload.get("message"),
            },
            structural_issues=structural_issues,
        )

    if isinstance(raw_benchmarks, list):
        benchmarks = []
        for idx, item in enumerate(raw_benchmarks):
            if _check_benchmark_entry(f"benchmarks[{idx}]", item, structural_issues):
                bench_name = _extract_str(item.get("benchmark")) or _extract_str(
                    item.get("name")
                ) or f"benchmark_{idx}"
                benchmarks.append(
                    _normalize_single_benchmark(
                        bench_name,
                        item,
                        fallback_evidence_type=top_evidence_type,
                    )
                )
        return NormalizedEvidenceInput(
            input_format="multi_benchmark_list",
            source_path=source_path,
            claimed_overall_ok=payload.get("ok"),
            generated_at_utc=generated_at,
            evidence_type=top_evidence_type,
            git=git_info,
            ci=ci_info,
            environment=env_info,
            benchmarks=benchmarks,
            artifacts=artifacts,
            raw_metadata={
                "schema_version": payload.get("schema_version"),
            },
            structural_issues=structural_issues,
        )

    # A present but non-container 'benchmarks' value is malformed and must not be silently ignored.
    if "benchmarks" in payload:
        structural_issues.append(
            _issue(
                "MALFORMED_BENCHMARKS_CONTAINER",
                "benchmarks",
                "Field 'benchmarks' must be an object or a list of benchmark objects, got "
                f"{_type_name(raw_benchmarks)}.",
            )
        )

    # Format 2: Single benchmark report (e.g., raw Phase 5 cantilever beam JSON)
    bench_name = (
        _extract_str(payload.get("benchmark"))
        or _extract_str(payload.get("name"))
        or "unnamed_benchmark"
    )
    single = _normalize_single_benchmark(
        bench_name,
        payload,
        fallback_evidence_type=top_evidence_type,
    )
    return NormalizedEvidenceInput(
        input_format="single_benchmark_report",
        source_path=source_path,
        claimed_overall_ok=payload.get("ok"),
        generated_at_utc=generated_at,
        evidence_type=top_evidence_type,
        git=git_info,
        ci=ci_info,
        environment=env_info,
        benchmarks=[single],
        artifacts=artifacts,
        raw_metadata={},
        structural_issues=structural_issues,
    )
