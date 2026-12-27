"""Strict provider-neutral CSV engineering report adapter (format version 1.0.0).

Converts a CSV table and an optional metadata sidecar into the canonical payload
accepted by gk_guardian.adapters.normalize_input. No missing value or
provenance field is invented.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
import re
from typing import Any

from .adapters import normalize_input
from .csv_comparisons import (
    EXTRA_COLUMNS,
    add_numeric_values,
    add_uncertainty,
    copy_metric_fields,
    row_mode,
    uncertainty_sidecar_problem,
)
from .csv_vv import VV_METADATA_FIELDS, apply_benchmark_metadata
from .checks import verify_benchmark
from .io_safety import (
    MAX_CSV_COLUMNS,
    MAX_CSV_FIELD_CHARS,
    MAX_CSV_ROWS,
    MAX_METADATA_BYTES,
    MAX_REPORT_BYTES,
    InputSafetyError,
    parse_finite_float,
    parse_json,
    read_regular_file,
)
from .models import Finding

CSV_FORMAT_VERSION = "1.0.0"

REQUIRED_COLUMNS = ("benchmark", "metric", "unit", "measured", "analytical", "tolerance")
SEPARATE_UNIT_COLUMNS = {
    "measured_unit": "measured_units",
    "analytical_unit": "analytical_units",
    "reference_unit": "reference_units",
}
OPTIONAL_COLUMNS = (
    "relative_error",
    "claimed_ok",
    "solver",
    "solver_version",
    "evidence_type",
    "measured_unit",
    "analytical_unit",
    "reference_unit",
    "vv_activity",
)
ALLOWED_COLUMNS = frozenset(REQUIRED_COLUMNS + OPTIONAL_COLUMNS + EXTRA_COLUMNS)
CONSISTENCY_COLUMNS = ("solver", "solver_version", "evidence_type", "vv_activity")

METADATA_OBJECT_FIELDS = ("git", "ci", "environment")
METADATA_FIELDS = frozenset(
    {
        "schema_version",
        "generated_at_utc",
        "git",
        "ci",
        "environment",
        "artifacts",
        "evidence_type",
        "description",
        "source",
        "benchmark_metadata",
    }
) | VV_METADATA_FIELDS

_NUMBER_RE = re.compile(
    r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
)

_EVIDENCE_ALIASES = {
    "simulated": "simulated",
    "simulation": "simulated",
    "numerical": "simulated",
    "fea": "simulated",
    "cfd": "simulated",
    "physical": "physical_measurement",
    "physical_measurement": "physical_measurement",
    "experimental": "physical_measurement",
    "hardware": "physical_measurement",
    "test_stand": "physical_measurement",
    "hybrid": "hybrid",
}


class ExternalInputError(ValueError):
    """A rejected CSV report or metadata sidecar."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _fail(code: str, message: str) -> ExternalInputError:
    return ExternalInputError(code, message)


def _parse_number(value: str, column: str, line: int) -> float:
    if not _NUMBER_RE.fullmatch(value):
        raise _fail(
            "INVALID_CSV_NUMBER",
            f"CSV line {line}: column '{column}' must be a finite number, got {value!r}.",
        )
    try:
        return parse_finite_float(value)
    except InputSafetyError as exc:
        raise _fail(
            "INVALID_CSV_NUMBER",
            f"CSV line {line}: column '{column}' must be a finite number, got {value!r}: {exc}",
        ) from exc


def _parse_bool(value: str, line: int) -> bool:
    lowered = value.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    raise _fail(
        "INVALID_CSV_BOOLEAN",
        f"CSV line {line}: 'claimed_ok' must be true or false, got {value!r}.",
    )


def _check_fields(record: list[str], line: int) -> None:
    if len(record) > MAX_CSV_COLUMNS:
        raise _fail(
            "INPUT_LIMIT_EXCEEDED",
            f"CSV line {line}: more than {MAX_CSV_COLUMNS} columns.",
        )
    if any(len(value) > MAX_CSV_FIELD_CHARS for value in record):
        raise _fail(
            "INPUT_LIMIT_EXCEEDED",
            f"CSV line {line}: field exceeds {MAX_CSV_FIELD_CHARS} characters.",
        )


def _check_header(header: list[str]) -> list[str]:
    _check_fields(header, 1)
    names = [name.strip() for name in header]
    if len(set(names)) != len(names):
        raise _fail("INVALID_CSV_HEADER", "CSV header contains duplicate column names.")
    missing = [name for name in REQUIRED_COLUMNS if name not in names]
    # Typed comparisons may omit reference, tolerance, or measured columns.
    # Each row is checked again after its comparison mode is resolved.
    deferrable = {"measured", "analytical", "tolerance"}
    if missing and not all(name in deferrable for name in missing):
        raise _fail(
            "INVALID_CSV_HEADER",
            "CSV header is missing required column(s): " + ", ".join(missing) + ".",
        )
    unknown = [name for name in names if name not in ALLOWED_COLUMNS]
    if unknown:
        raise _fail(
            "INVALID_CSV_HEADER",
            "CSV header contains unsupported column(s): "
            + ", ".join(repr(n) for n in unknown)
            + ".",
        )
    return names


def _read_rows(text: str) -> list[tuple[int, dict[str, str]]]:
    if chr(0) in text:
        raise _fail("CORRUPTED_CSV", "CSV input contains NUL characters.")
    if len(text) > MAX_REPORT_BYTES:
        raise _fail("INPUT_LIMIT_EXCEEDED", f"CSV input exceeds {MAX_REPORT_BYTES} bytes.")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    rows: list[tuple[int, dict[str, str]]] = []
    try:
        first = next(reader, None)
        if first is None:
            raise _fail("EMPTY_CSV", "CSV input is empty.")
        header = _check_header(first)
        for record in reader:
            line = reader.line_num
            if len(rows) >= MAX_CSV_ROWS:
                raise _fail(
                    "INPUT_LIMIT_EXCEEDED",
                    f"CSV input exceeds the limit of {MAX_CSV_ROWS} data rows.",
                )
            _check_fields(record, line)
            if len(record) != len(header):
                raise _fail(
                    "MALFORMED_CSV_ROW",
                    f"CSV line {line}: expected {len(header)} columns, got {len(record)}.",
                )
            rows.append(
                (line, {name: value.strip() for name, value in zip(header, record)})
            )
    except csv.Error as exc:
        raise _fail("CORRUPTED_CSV", f"Malformed CSV near line {reader.line_num}: {exc}.") from exc
    if not rows:
        missing = [name for name in REQUIRED_COLUMNS if name not in header]
        if missing:
            raise _fail(
                "INVALID_CSV_HEADER",
                "CSV header is missing required column(s): " + ", ".join(missing) + ".",
            )
        raise _fail("EMPTY_CSV", "CSV input contains a header but no metric rows.")
    return rows


def _new_benchmark(row: dict[str, str]) -> dict[str, Any]:
    bench: dict[str, Any] = {
        "measured": {},
        "analytical": {},
        "relative_error": {},
        "tolerance": {},
        "units": {},
    }
    for column in CONSISTENCY_COLUMNS:
        if row.get(column):
            bench[column] = row[column]
    return bench


def _check_consistency(
    name: str,
    first: dict[str, str],
    row: dict[str, str],
    line: int,
) -> None:
    for column in CONSISTENCY_COLUMNS:
        if first.get(column, "") != row.get(column, ""):
            raise _fail(
                "CONFLICTING_CSV_METADATA",
                f"CSV line {line}: benchmark '{name}' has conflicting '{column}' values "
                f"({first.get(column, '')!r} vs {row.get(column, '')!r}).",
            )


def _add_metric(
    bench: dict[str, Any], row: dict[str, str], line: int, policy: Any = None
) -> None:
    metric = row["metric"]
    if metric in bench["measured"] or metric in bench["units"]:
        raise _fail(
            "DUPLICATE_CSV_METRIC",
            f"CSV line {line}: duplicate (benchmark, metric) row "
            f"({row['benchmark']!r}, {metric!r}).",
        )
    mode = row_mode(row, policy)
    if mode == "equality":
        missing = [name for name in REQUIRED_COLUMNS if name not in row]
        if missing:
            raise _fail(
                "INVALID_CSV_HEADER",
                "CSV header is missing required column(s): " + ", ".join(missing) + ".",
            )
    add_numeric_values(bench, row, line, mode, _parse_number, _fail)
    add_uncertainty(bench, row, line, _parse_number, _fail)
    if row.get("relative_error"):
        error = _parse_number(row["relative_error"], "relative_error", line)
        if error < 0:
            raise _fail(
                "INVALID_CSV_NUMBER",
                f"CSV line {line}: 'relative_error' must be non-negative, got {error!r}.",
            )
        bench["relative_error"][metric] = error
    bench["units"][metric] = row["unit"]
    for column, field_name in SEPARATE_UNIT_COLUMNS.items():
        if column in row:
            bench.setdefault(field_name, {})[metric] = row[column]


def _check_required_cells(row: dict[str, str], line: int) -> None:
    for column in ("benchmark", "metric"):
        if not row[column]:
            raise _fail("MALFORMED_CSV_ROW", f"CSV line {line}: '{column}' must not be blank.")
    if not row["unit"]:
        raise _fail(
            "MISSING_CSV_UNIT",
            f"CSV line {line}: metric '{row['metric']}' has no explicit unit.",
        )


def _check_mixed_claims(
    name: str,
    bench: dict[str, Any],
    metric_claims: dict[str, bool | None],
    policy: Any = None,
) -> list[Finding]:
    findings: list[Finding] = []
    for metric, claim in metric_claims.items():
        single: dict[str, Any] = {"benchmark": name, "ok": claim}
        for key in ("measured", "analytical", "relative_error", "tolerance", "units"):
            if metric in bench[key]:
                single[key] = {metric: bench[key][metric]}
        for field_name in SEPARATE_UNIT_COLUMNS.values():
            if metric in bench.get(field_name, {}):
                single[field_name] = {metric: bench[field_name][metric]}
        copy_metric_fields(single, bench, metric)
        normalized = normalize_input(single)
        _, metric_findings = verify_benchmark(normalized.benchmarks[0], policy=policy)
        for finding in metric_findings:
            if finding.code in ("CONTRADICTORY_OK_TRUE", "CONTRADICTORY_OK_FALSE"):
                findings.append(
                    Finding(
                        code=finding.code,
                        category="failed",
                        subject=f"{name}.{metric}",
                        message=(
                            f"CSV metric '{metric}' claimed_ok={str(claim).lower()}: "
                            f"{finding.message}"
                        ),
                    )
                )
    return findings


def _apply_claims(
    benchmarks: dict[str, dict[str, Any]],
    claims: dict[str, dict[str, bool | None]],
    policy: Any = None,
) -> list[Finding]:
    """Map per-metric claims onto canonical benchmark claims and check mixed claims."""
    findings: list[Finding] = []
    for name, metric_claims in claims.items():
        values = list(metric_claims.values())
        if all(value is None for value in values):
            continue
        if any(value is None for value in values):
            raise _fail(
                "CONFLICTING_CSV_METADATA",
                f"Benchmark '{name}' declares 'claimed_ok' for some metrics but not others.",
            )
        bench = benchmarks[name]
        bench["ok"] = all(value is True for value in values)
        if len(set(values)) > 1:
            findings.extend(_check_mixed_claims(name, bench, metric_claims, policy))
    return findings


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _fail("CORRUPTED_METADATA", f"Metadata JSON contains duplicate key {key!r}.")
        result[key] = value
    return result


def _validate_metadata(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise _fail("CORRUPTED_METADATA", "Metadata JSON root must be an object.")
    unknown = sorted(str(key) for key in set(data) - METADATA_FIELDS)
    if unknown:
        raise _fail(
            "INVALID_METADATA",
            "Metadata JSON contains unsupported field(s): " + ", ".join(unknown) + ".",
        )
    for key in METADATA_OBJECT_FIELDS:
        if key in data and not isinstance(data[key], dict):
            raise _fail("INVALID_METADATA", f"Metadata field '{key}' must be an object.")
    for key in ("generated_at_utc", "evidence_type", "description", "source"):
        if key in data and not isinstance(data[key], str):
            raise _fail("INVALID_METADATA", f"Metadata field '{key}' must be a string.")
    if "schema_version" in data and data["schema_version"] != CSV_FORMAT_VERSION:
        raise _fail(
            "INVALID_METADATA",
            f"Unsupported metadata schema_version {data['schema_version']!r}; "
            f"expected {CSV_FORMAT_VERSION!r}.",
        )
    return dict(data)


def load_metadata(metadata_path: str | Path) -> dict[str, Any]:
    """Read and validate a companion metadata/manifest JSON file."""
    try:
        text = read_regular_file(metadata_path, limit=MAX_METADATA_BYTES).decode("utf-8-sig")
        data = parse_json(
            text,
            object_hook=_unique_object,
            max_bytes=MAX_METADATA_BYTES,
        )
    except ExternalInputError:
        raise
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        raise _fail(
            "CORRUPTED_METADATA",
            f"Failed to read metadata JSON '{metadata_path}': {exc}",
        ) from exc
    return _validate_metadata(data)


def _canonical_evidence(value: str) -> str:
    lowered = value.strip().lower()
    return _EVIDENCE_ALIASES.get(lowered, lowered)


def _apply_evidence_types(
    payload: dict[str, Any],
    benchmarks: dict[str, dict[str, Any]],
) -> list[Finding]:
    declared = sorted(
        {str(b["evidence_type"]) for b in benchmarks.values() if "evidence_type" in b}
    )
    canonical = {_canonical_evidence(value) for value in declared}
    sidecar = payload.get("evidence_type", "").strip()

    if sidecar:
        # Preserve both declarations; the shared verifier reports contradictions
        # for JSON and CSV using the same evidence-consistency checks.
        return []

    if len(canonical) == 1:
        payload["evidence_type"] = declared[0]
    elif len(canonical) > 1:
        if not canonical <= {"simulated", "physical_measurement", "hybrid"}:
            raise _fail(
                "CONFLICTING_CSV_METADATA",
                "CSV declares conflicting or unrecognized evidence types across benchmarks.",
            )
        payload["evidence_type"] = "hybrid"

    findings: list[Finding] = []
    if declared:
        for name, bench in benchmarks.items():
            if "evidence_type" not in bench:
                findings.append(
                    Finding(
                        code="MISSING_EVIDENCE_TYPE",
                        category="missing",
                        subject=f"{name}.evidence_type",
                        message=f"CSV benchmark '{name}' does not declare 'evidence_type'.",
                    )
                )
    return findings


def parse_csv_report(
    text: str,
    *,
    metadata: dict[str, Any] | None = None,
    policy: Any = None,
) -> tuple[dict[str, Any], list[Finding]]:
    """Parse CSV text into a canonical Guardian payload plus any per-row findings."""
    rows = _read_rows(text.removeprefix(chr(0xFEFF)))
    benchmarks: dict[str, dict[str, Any]] = {}
    first_rows: dict[str, dict[str, str]] = {}
    claims: dict[str, dict[str, bool | None]] = {}

    for line, row in rows:
        _check_required_cells(row, line)
        name = row["benchmark"]
        if name not in benchmarks:
            benchmarks[name] = _new_benchmark(row)
            first_rows[name] = row
            claims[name] = {}
        else:
            _check_consistency(name, first_rows[name], row, line)
        _add_metric(benchmarks[name], row, line, policy)
        claim = row.get("claimed_ok", "")
        claims[name][row["metric"]] = _parse_bool(claim, line) if claim else None

    findings = _apply_claims(benchmarks, claims, policy)
    payload: dict[str, Any] = {}
    if metadata is not None:
        payload.update(_validate_metadata(metadata))
    problem = uncertainty_sidecar_problem(payload, benchmarks)
    if problem is None:
        problem = apply_benchmark_metadata(payload, benchmarks)
    if problem is not None:
        raise _fail("INVALID_METADATA", problem)
    payload["benchmarks"] = benchmarks
    findings.extend(_apply_evidence_types(payload, benchmarks))
    return payload, findings
