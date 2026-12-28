"""Consistency checks between recorded solver convergence and residual magnitudes."""

from __future__ import annotations

from collections.abc import Mapping
import math
from typing import Any

from .models import Finding, NormalizedBenchmark, NormalizedEvidenceInput
from .numeric_precision import decimal_text, exact_decimal, preserve_number

RESIDUAL_KEYS = ("residual_norm", "residual", "final_residual", "residuals")
DEFAULT_RESIDUAL_LIMIT = 1.0
_SUCCESS = frozenset({"converged", "success", "successful", "passed"})


def valid_limit(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value)) and value >= 0
    except OverflowError:
        return False


def parse_residual_policy(data: Mapping[str, Any], errors: list[str]) -> dict[str, Any]:
    if "max_residual" not in data:
        return {}
    value = data["max_residual"]
    if valid_limit(value):
        try:
            return {"max_residual": preserve_number(value)}
        except (ValueError, OverflowError):
            pass
    errors.append("Policy field 'max_residual' must be a finite non-negative number.")
    return {}


def _records(roots: list[Any]) -> list[Mapping[str, Any]]:
    out: list[Mapping[str, Any]] = []
    seen: set[int] = set()
    for root in roots:
        if not isinstance(root, Mapping):
            continue
        candidates = [root, root.get("convergence"), root.get("solver_convergence")]
        for record in candidates:
            if isinstance(record, Mapping) and id(record) not in seen:
                seen.add(id(record))
                out.append(record)
    return out


def _claims_convergence(records: list[Mapping[str, Any]]) -> bool:
    for record in records:
        if record.get("converged") is True:
            return True
        status = record.get("solver_status")
        if isinstance(status, str) and status.strip().lower() in _SUCCESS:
            return True
    return False


def _values(value: Any) -> list[Any]:
    if isinstance(value, Mapping):
        return list(value.values())
    if isinstance(value, list):
        return value
    return [value]


def _exceeds(value: Any, limit: Any, auditor: bool) -> bool:
    if not valid_limit(value):
        # Invalid residual values are reported separately as invalid metadata.
        return False
    actual, maximum = exact_decimal(value), exact_decimal(limit)
    return actual > maximum if auditor else actual >= maximum


def _check_records(
    subject: str, records: list[Mapping[str, Any]], limit: Any, auditor: bool
) -> list[Finding]:
    out: list[Finding] = []
    for record in records:
        for key in RESIDUAL_KEYS:
            if key not in record:
                continue
            try:
                bad = next(
                    (value for value in _values(record[key]) if _exceeds(value, limit, auditor)),
                    None,
                )
                if bad is None:
                    continue
                recorded, maximum = decimal_text(bad), decimal_text(limit)
            except (ValueError, OverflowError):
                out.append(Finding(
                    code="INVALID_CONVERGENCE_METADATA",
                    category="failed",
                    subject=subject,
                    message=f"Field '{key}' cannot be compared as a bounded residual.",
                ))
                continue
            requirement = (
                f"must not exceed the auditor's maximum residual {maximum}"
                if auditor
                else f"must be below {maximum} for a converged solver result"
            )
            out.append(Finding(
                code="SOLVER_RESIDUAL_EXCEEDED",
                category="failed",
                subject=subject,
                message=f"Recorded '{key}' contains {recorded}, which {requirement}.",
            ))
    return out


def _benchmark_records(
    payload: Mapping[str, Any], data: NormalizedEvidenceInput, bench: NormalizedBenchmark
) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    local = _records([bench.raw, bench.details])
    if data.input_format == "single_benchmark_report":
        return local, []
    return local, _records([payload, payload.get("details")])


def check_solver_residuals(
    payload: Mapping[str, Any], data: NormalizedEvidenceInput, policy: Any
) -> list[Finding]:
    configured = getattr(policy, "max_residual", None) if policy is not None else None
    auditor = configured is not None
    if auditor and not valid_limit(configured):
        return [Finding(
            code="INVALID_POLICY",
            category="failed",
            subject="policy.max_residual",
            message="Policy field 'max_residual' must be a finite non-negative number.",
        )]
    limit = configured if auditor else DEFAULT_RESIDUAL_LIMIT
    required = policy is not None and getattr(policy, "require_solver_convergence", False) is True
    out: list[Finding] = []
    for bench in data.benchmarks:
        local, inherited = _benchmark_records(payload, data, bench)
        records = local + inherited
        subject = f"{bench.name}.convergence"
        if not auditor and inherited and any(
            key in record for record in local for key in RESIDUAL_KEYS
        ):
            # A benchmark's own residual takes precedence over a report-level
            # default. A report-level convergence claim must still agree with
            # the report-level residual.
            inherited_claim = _claims_convergence(inherited)
            if required or inherited_claim or _claims_convergence(local):
                out.extend(_check_records(subject, local, limit, False))
            if inherited_claim:
                out.extend(_check_records(subject, inherited, limit, False))
        elif auditor or required or _claims_convergence(records):
            out.extend(_check_records(subject, records, limit, auditor))
        if auditor and _simulated(bench, data):
            if not any(key in record for record in records for key in RESIDUAL_KEYS):
                out.append(Finding(
                    code="MISSING_SOLVER_CONVERGENCE",
                    category="missing",
                    subject=subject,
                    message="Auditor policy sets 'max_residual', but no solver residual was recorded.",
                ))
    return out


def _simulated(bench: NormalizedBenchmark, data: NormalizedEvidenceInput) -> bool:
    from .evidence_consistency import benchmark_evidence_type

    return benchmark_evidence_type(bench, data) != "physical_measurement"
