"""Checks for recorded mesh-refinement studies, separate from mesh metadata presence."""

from __future__ import annotations

from collections.abc import Mapping
import math
import re
from typing import Any

from .models import Finding

STUDY_KEYS = (
    "mesh_study",
    "mesh_studies",
    "mesh_convergence",
    "mesh_convergence_study",
    "mesh_refinement",
    "mesh_refinements",
    "mesh_refinement_study",
    "mesh_independence",
    "mesh_independence_study",
    "grid_convergence",
    "grid_convergence_study",
    "grid_study",
    "grid_refinement",
)
ROOT_FLAGS = (
    "mesh_converged",
    "mesh_independent",
    "mesh_study_passed",
)
ROOT_FAILURE_FLAGS = ("mesh_diverged", "mesh_study_failed")
ROOT_STATUS = ("mesh_convergence_status", "mesh_study_status")
MESH_CONTAINERS = ("mesh", "discretization")
SKIP_KEYS = frozenset(
    {"measured", "analytical", "reference", "tolerance", "units", "relative_error"}
)

_POSITIVE_FLAGS = (
    "converged",
    "mesh_converged",
    "is_converged",
    "convergence_achieved",
    "passed",
    "pass",
    "ok",
    "success",
    "successful",
    "monotonic",
    "mesh_independent",
)
_NEGATIVE_FLAGS = ("diverged", "diverging", "failed")
_STATUS_KEYS = (
    "status",
    "convergence_status",
    "state",
    "outcome",
    "result",
    "convergence",
    "trend",
    "behavior",
)
_FAILURE_WORDS = frozenset(
    {
        "failed", "failure", "fail", "diverged", "diverging", "divergent",
        "divergence", "error", "aborted", "unconverged", "nonconverged",
        "nonconvergence", "nonconvergent", "unsuccessful", "crashed",
        "rejected", "nonmonotonic", "oscillatory",
    }
)
_FAILURE_PHRASES = (
    "not converged",
    "not converging",
    "non converged",
    "non convergent",
    "non convergence",
    "did not converge",
    "does not converge",
    "no convergence",
    "not successful",
    "not passed",
    "non monotonic",
    "not monotonic",
    "not independent",
)
MESH_REVIEW_CODE = "MESH_CONVERGENCE_REVIEW_REQUIRED"
_SUCCESS = frozenset({"converged", "passed", "pass", "success", "successful", "mesh independent"})

_COUNTS = (
    "elements", "element_count", "n_elements", "nodes", "node_count",
    "cells", "cell_count", "dofs", "level", "refinement_level",
)
_SIZES = ("mesh_size", "element_size", "h", "size", "time_step", "dt")
_VALUES = ("value", "values", "solution", "solutions", "result_value")
_ERRORS = (
    "error", "errors", "absolute_error", "absolute_errors", "relative_error",
    "relative_errors", "residual", "residuals", "residual_norm",
    "difference", "differences", "relative_difference", "relative_differences",
    "change", "changes", "relative_change", "relative_changes", "gci",
)
_SERIES = (
    "levels", "results", "steps", "data", "meshes", "runs", "refinements",
    "studies", "points", "samples",
)


def _finite(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _normalize(status: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", status.lower()).strip()


def status_failed(status: str) -> bool:
    text = _normalize(status)
    for negated in ("no divergence", "without divergence", "not diverged", "not diverging"):
        text = text.replace(negated, "")
    return bool(set(text.split()) & _FAILURE_WORDS) or any(p in text for p in _FAILURE_PHRASES)


def _flag_problem(key: str, value: Any) -> str | None:
    if value is True:
        return None
    if value is False:
        return f"{key}=false"
    return f"{key} is not a valid boolean ({value!r})"


def _status_problems(record: Mapping[str, Any], keys: tuple[str, ...]) -> list[str]:
    out: list[str] = []
    for key in keys:
        value = record.get(key)
        if isinstance(value, str) and status_failed(value):
            out.append(f"{key}={value!r}")
    return out


def _record_problems(record: Mapping[str, Any]) -> list[str]:
    out: list[str] = []
    for key in _POSITIVE_FLAGS:
        if key in record:
            problem = _flag_problem(key, record[key])
            if problem:
                out.append(problem)
    for key in _NEGATIVE_FLAGS:
        if key in record and record[key] is not False:
            out.append(f"{key}={record[key]!r}")
    out.extend(_status_problems(record, _STATUS_KEYS))
    convergence = record.get("convergence")
    if convergence is False:
        out.append("convergence=false")
    return out


def _order(rows: list[Any]) -> list[Any]:
    if not rows or not all(isinstance(r, Mapping) for r in rows):
        return rows
    for keys, reverse in ((_COUNTS, False), (_SIZES, True)):
        for key in keys:
            if all(_finite(r.get(key)) for r in rows):
                return sorted(rows, key=lambda r: r[key], reverse=reverse)
    return rows


def _changes(values: list[float]) -> list[float]:
    return [abs(float(b) - float(a)) for a, b in zip(values, values[1:])]


def _tolerance(values: list[float]) -> float:
    scale = max((abs(float(v)) for v in values), default=0.0)
    return 1e-12 * max(scale, 1.0)


def _value_problem(values: list[float]) -> str | None:
    if len(values) < 2:
        return None
    changes = _changes(values)
    tol = _tolerance(values)
    if len(values) == 2:
        first, second = float(values[0]), float(values[1])
        if changes[0] > tol:
            return (
                f"solution changes between two refinement levels ({first:g} -> {second:g}); "
                "two levels do not establish convergence"
            )
        return None
    for previous, current in zip(changes, changes[1:]):
        if current > previous + tol:
            return "successive changes between refined meshes increase"
    directions = [
        1 if float(b) > float(a) else -1
        for a, b in zip(values, values[1:])
        if abs(float(b) - float(a)) > tol
    ]
    if any(a != b for a, b in zip(directions, directions[1:])):
        return "solution changes direction between refined meshes"
    return None


def _error_problem(values: list[float]) -> str | None:
    magnitudes = [abs(float(v)) for v in values]
    tol = _tolerance(magnitudes)
    for previous, current in zip(magnitudes, magnitudes[1:]):
        if current > previous + tol:
            return "recorded refinement errors or differences increase"
    return None


def _series_problem(values: Any, *, error: bool = False) -> str | None:
    if not isinstance(values, list) or not values:
        return None
    if not all(_finite(v) for v in values):
        return "mesh refinement series contains non-finite or non-numeric values"
    return _error_problem(values) if error else _value_problem(values)


def _rows_problems(rows: list[Any]) -> list[str]:
    if not rows:
        return []
    if all(not isinstance(r, (Mapping, list)) for r in rows):
        if all(isinstance(r, str) for r in rows):
            return [f"status={r!r}" for r in rows if status_failed(r)]
        problem = _series_problem(rows)
        return [problem] if problem else []
    ordered = _order(rows)
    out: list[str] = []
    for keys, error in ((_VALUES, False), (_ERRORS, True)):
        for key in keys:
            present = [r[key] for r in ordered if isinstance(r, Mapping) and key in r]
            if len(present) >= 2:
                problem = _series_problem(present, error=error)
                if problem:
                    out.append(f"{key}: {problem}")
    return out


def _parallel_rows(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    columns = {
        key: record[key]
        for key in _COUNTS + _SIZES + _VALUES + _ERRORS
        if isinstance(record.get(key), list)
    }
    lengths = {len(v) for v in columns.values()}
    if len(lengths) != 1:
        return []
    length = next(iter(lengths))
    return [{key: column[i] for key, column in columns.items()} for i in range(length)]


def _mapping_problems(record: Mapping[str, Any]) -> list[str]:
    out: list[str] = []
    parallel = _parallel_rows(record)
    if parallel:
        out.extend(_rows_problems(parallel))
    else:
        for keys, error in ((_VALUES, False), (_ERRORS, True)):
            for key in keys:
                if isinstance(record.get(key), list):
                    problem = _series_problem(record[key], error=error)
                    if problem:
                        out.append(f"{key}: {problem}")
    return out


def _study_problems(value: Any, numerical: list[str] | None = None) -> list[str]:
    out: list[str] = []
    numeric = numerical if numerical is not None else []
    stack: list[Any] = [value]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if isinstance(current, str):
            if status_failed(current):
                out.append(f"status={current!r}")
        elif current is False:
            out.append("mesh study=false")
        elif isinstance(current, (Mapping, list)):
            if id(current) in seen:
                continue
            seen.add(id(current))
            if isinstance(current, list):
                if current and all(isinstance(r, str) for r in current):
                    out.extend(_rows_problems(current))
                else:
                    numeric.extend(_rows_problems(current))
                stack.extend(r for r in current if isinstance(r, (Mapping, list)))
            else:
                out.extend(_record_problems(current))
                numeric.extend(_mapping_problems(current))
                stack.extend(_children(current))
    return list(dict.fromkeys(out))


def _children(record: Mapping[str, Any]) -> list[Any]:
    out: list[Any] = []
    for key in _SERIES + STUDY_KEYS + ("convergence",):
        child = record.get(key)
        if isinstance(child, (Mapping, list)):
            out.append(child)
    return out


def _root_problems(
    record: Mapping[str, Any],
    numerical: list[tuple[str, list[str]]] | None = None,
) -> list[tuple[str, list[str]]]:
    out: list[tuple[str, list[str]]] = []
    for key in ROOT_FLAGS:
        if key in record:
            problem = _flag_problem(key, record[key])
            if problem:
                out.append((key, [problem]))
    for key in ROOT_FAILURE_FLAGS:
        if key in record and record[key] is not False:
            out.append((key, [f"{key}={record[key]!r}"]))
    for key in ROOT_STATUS:
        problems = _status_problems(record, (key,))
        if problems:
            out.append((key, problems))
    for key in STUDY_KEYS:
        if key in record:
            numeric: list[str] = []
            problems = _study_problems(record[key], numeric)
            if problems:
                out.append((key, problems))
            if numeric and numerical is not None:
                numerical.append((key, list(dict.fromkeys(numeric))))
    return out


def _walk(payload: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    out: list[tuple[str, Mapping[str, Any]]] = []
    stack: list[tuple[str, Any]] = [("", payload)]
    seen: set[int] = set()
    while stack:
        path, current = stack.pop()
        if not isinstance(current, (Mapping, list)) or id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, list):
            stack.extend((f"{path}[{i}]", item) for i, item in reversed(list(enumerate(current))))
            continue
        out.append((path or "report", current))
        for key, child in reversed(list(current.items())):
            if key in SKIP_KEYS or key in STUDY_KEYS:
                continue
            if isinstance(child, (Mapping, list)):
                stack.append((f"{path}.{key}" if path else str(key), child))
    return out


def _container_problems(
    record: Mapping[str, Any], numerical: list[tuple[str, list[str]]]
) -> list[tuple[str, list[str]]]:
    out: list[tuple[str, list[str]]] = []
    for key in MESH_CONTAINERS:
        child = record.get(key)
        if isinstance(child, Mapping):
            problems = _record_problems(child)
            convergence = child.get("convergence")
            if isinstance(convergence, Mapping):
                numeric: list[str] = []
                problems.extend(_study_problems(convergence, numeric))
                if numeric:
                    numerical.append((key, list(dict.fromkeys(numeric))))
            if problems:
                out.append((key, problems))
    return out


def _recorded_success(record: Mapping[str, Any]) -> bool:
    if record.get("mesh_converged") is True:
        return True
    for key in STUDY_KEYS:
        value = record.get(key)
        if value is True:
            return True
        if isinstance(value, str) and _normalize(value) in _SUCCESS:
            return True
        if isinstance(value, Mapping):
            if value.get("converged") is True or value.get("passed") is True:
                return True
            status = value.get("status")
            if isinstance(status, str) and _normalize(status) in _SUCCESS:
                return True
    return False


def check_mesh_studies(payload: Mapping[str, Any]) -> list[Finding]:
    """Fail explicit mesh-study failures and request review for numerical patterns."""
    out: list[Finding] = []
    successes: list[str] = []
    for path, record in _walk(payload):
        numerical: list[tuple[str, list[str]]] = []
        explicit = _root_problems(record, numerical) + _container_problems(record, numerical)
        for key, problems in numerical:
            subject = key if path == "report" else f"{path}.{key}"
            out.append(
                Finding(
                    code=MESH_REVIEW_CODE,
                    category="human_review",
                    subject=subject,
                    message=(
                        "Mesh convergence is unverified and requires engineering review: "
                        + "; ".join(problems)
                        + ". Numerical refinement patterns alone do not establish "
                        "mesh convergence or mesh-study failure."
                    ),
                )
            )
        for key, problems in explicit:
            subject = key if path == "report" else f"{path}.{key}"
            out.append(
                Finding(
                    code="MESH_STUDY_FAILED",
                    category="failed",
                    subject=subject,
                    message="Recorded mesh study failed or did not converge: "
                    + "; ".join(dict.fromkeys(problems)) + ".",
                )
            )
        if _recorded_success(record):
            successes.append(path)
    if not out:
        for path in successes:
            out.append(
                Finding(
                    code="MESH_CONVERGENCE_RECORDED",
                    category="passed",
                    subject=path,
                    message=(
                        "The input records a converged mesh study. Guardian checked the recorded "
                        "study; it did not independently rerun the mesh refinement."
                    ),
                )
            )
    return out
