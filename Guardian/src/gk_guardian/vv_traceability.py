"""Provider-neutral verification and validation activity and engineering metadata checks."""

from __future__ import annotations

from collections.abc import Mapping
import math
import re
from typing import Any

from .evidence_consistency import (
    benchmark_evidence_type,
    dedupe,
    mapping,
    nonempty,
    physical_records,
    valid_calibration_date,
)
from .mesh_studies import check_mesh_studies
from .solver_residuals import check_solver_residuals, parse_residual_policy
from .uncertainty import OBJECT_FIELDS, object_qualifiers_valid
from .models import (
    EVIDENCE_PHYSICAL,
    EVIDENCE_SIMULATED,
    EVIDENCE_UNKNOWN,
    Finding,
    NormalizedBenchmark,
    NormalizedEvidenceInput,
)

VV_ACTIVITIES = ("code_verification", "solution_verification", "physical_validation")
VV_BOOLEAN_POLICY_FIELDS = (
    "require_solver_convergence",
    "require_mesh_metadata",
    "require_physical_uncertainty",
    "require_spec_traceability",
)
VV_POLICY_FIELDS = ("required_vv_activities", "max_residual") + VV_BOOLEAN_POLICY_FIELDS

_RESIDUAL_KEYS = ("residual_norm", "residual", "final_residual", "residuals")
_COUNT_KEYS = ("node_count", "element_count", "cell_count")
_SIZE_KEYS = ("mesh_size", "element_size", "time_step", "timestep", "dt")
_MESH_CONTAINERS = ("mesh", "discretization")
_MATERIAL_CONTAINERS = ("material", "materials", "material_properties")
_UNCERTAINTY_KEYS = ("uncertainty", "measurement_uncertainty")
_MODULUS_RE = re.compile(
    r"(?:youngs?_modulus|elastic_modulus|elasticity_modulus|modulus_of_elasticity|"
    r"shear_modulus|bulk_modulus)(?:_(?:pa|kpa|mpa|gpa|psi|ksi))?"
)
_SUCCESS_STATUS = frozenset({"converged", "success", "successful", "completed", "ok", "passed"})
_FAILURE_WORDS = frozenset(
    {
        "diverged",
        "diverging",
        "divergence",
        "failed",
        "failure",
        "fail",
        "error",
        "aborted",
        "unconverged",
        "nonconverged",
        "nonconvergence",
        "notconverged",
        "unsuccessful",
        "terminated",
        "crashed",
    }
)
_PLACEHOLDERS = frozenset({"unknown", "none", "n/a", "na", "tbd", "missing", "unspecified", "?"})


def finding(code: str, category: str, subject: str, message: str) -> Finding:
    return Finding(code=code, category=category, subject=subject, message=message)


def finite(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _nonnegative(value: Any) -> bool:
    return finite(value) and value >= 0


def parse_vv_policy(data: Mapping[str, Any], errors: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "required_vv_activities" in data:
        raw = data["required_vv_activities"]
        if (
            not isinstance(raw, list)
            or any(not isinstance(v, str) or v not in VV_ACTIVITIES for v in raw)
            or len(set(raw)) != len(raw)
        ):
            errors.append(
                "Policy field 'required_vv_activities' must be a list of unique values from "
                + ", ".join(VV_ACTIVITIES) + "."
            )
        else:
            out["required_vv_activities"] = tuple(raw)
    for key in VV_BOOLEAN_POLICY_FIELDS:
        if key in data:
            if not isinstance(data[key], bool):
                errors.append(f"Policy field '{key}' must be a boolean.")
            else:
                out[key] = data[key]
    out.update(parse_residual_policy(data, errors))
    return out


def vv_policy_errors(policy: Any) -> list[str]:
    errors: list[str] = []
    activities = policy.required_vv_activities
    if not isinstance(activities, (tuple, list)):
        errors.append("Policy field 'required_vv_activities' must be a list of V&V activities.")
        activities = ()
    data: dict[str, Any] = {"required_vv_activities": list(activities)}
    for key in VV_BOOLEAN_POLICY_FIELDS:
        data[key] = getattr(policy, key)
    maximum = getattr(policy, "max_residual", None)
    if maximum is not None:
        data["max_residual"] = maximum
    parse_vv_policy(data, errors)
    return errors


def has_vv_requirements(policy: Any) -> bool:
    return (
        bool(policy.required_vv_activities)
        or getattr(policy, "max_residual", None) is not None
        or any(getattr(policy, key) is True for key in VV_BOOLEAN_POLICY_FIELDS)
    )


def _enabled(policy: Any, key: str) -> bool:
    return policy is not None and getattr(policy, key, False) is True


def _nested(records: list[Mapping[str, Any]], keys: tuple[str, ...]) -> list[Mapping[str, Any]]:
    out = list(records)
    for record in records:
        for key in keys:
            value = record.get(key)
            if isinstance(value, Mapping):
                out.append(value)
    return out


def _unique_records(records: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    out: list[Mapping[str, Any]] = []
    seen: set[int] = set()
    for record in records:
        if id(record) not in seen:
            seen.add(id(record))
            out.append(record)
    return out


def benchmark_records(
    payload: Mapping[str, Any], bench: NormalizedBenchmark
) -> list[Mapping[str, Any]]:
    """Benchmark metadata followed by inherited report-level metadata."""
    return _unique_records(
        [bench.raw, bench.details, payload, mapping(payload.get("details"))]
    )


def _activity_declarations(records: list[Mapping[str, Any]]) -> list[Any]:
    return [record["vv_activity"] for record in records if "vv_activity" in record]


def _valid_activity(value: Any) -> bool:
    return isinstance(value, str) and value in VV_ACTIVITIES


def effective_activity(payload: Mapping[str, Any], bench: NormalizedBenchmark) -> str | None:
    local = _activity_declarations([bench.raw, bench.details])
    values = local or _activity_declarations([payload])
    if not values:
        return None
    return values[0] if _valid_activity(values[0]) else "invalid"


def _check_activity_values(subject: str, values: list[Any]) -> list[Finding]:
    out: list[Finding] = []
    for value in values:
        if not _valid_activity(value):
            out.append(
                finding(
                    "INVALID_VV_ACTIVITY",
                    "failed",
                    subject,
                    f"Unrecognized vv_activity {value!r}; expected one of "
                    + ", ".join(VV_ACTIVITIES) + ".",
                )
            )
    valid = {v for v in values if _valid_activity(v)}
    if len(valid) > 1:
        out.append(
            finding(
                "INVALID_VV_ACTIVITY",
                "failed",
                subject,
                "Benchmark declares conflicting vv_activity values.",
            )
        )
    return out


def _activity_origin_check(
    bench: NormalizedBenchmark, data: NormalizedEvidenceInput, activity: str | None
) -> list[Finding]:
    origin = benchmark_evidence_type(bench, data)
    problem = (
        activity == "physical_validation" and origin == EVIDENCE_SIMULATED
    ) or (
        activity in ("code_verification", "solution_verification")
        and origin == EVIDENCE_PHYSICAL
    )
    if not problem:
        return []
    return [
        finding(
            "CONTRADICTORY_VV_ACTIVITY",
            "failed",
            f"{bench.name}.vv_activity",
            f"V&V activity '{activity}' is inconsistent with benchmark evidence type '{origin}'.",
        )
    ]


def _required_activity(
    bench: NormalizedBenchmark, activity: str | None, policy: Any
) -> list[Finding]:
    required = tuple(policy.required_vv_activities) if policy is not None else ()
    if not required:
        return []
    subject = f"{bench.name}.vv_activity"
    if activity is None:
        return [
            finding(
                "MISSING_VV_ACTIVITY",
                "missing",
                subject,
                "Policy requires a declared vv_activity for every benchmark; allowed activities: "
                + ", ".join(required) + ".",
            )
        ]
    if activity != "invalid" and activity not in required:
        return [
            finding(
                "VV_ACTIVITY_MISMATCH",
                "failed",
                subject,
                f"V&V activity '{activity}' is not among the policy activities: "
                + ", ".join(required) + ".",
            )
        ]
    return []


def _status_failed(status: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", " ", status.lower()).strip()
    words = set(normalized.split())
    if words & _FAILURE_WORDS:
        return True
    phrases = (
        "not converged",
        "not converging",
        "non converged",
        "did not converge",
        "does not converge",
        "no convergence",
        "not successful",
        "max iterations",
        "maximum iterations",
    )
    return any(phrase in normalized for phrase in phrases)


def _check_solver_status(subject: str, record: Mapping[str, Any]) -> list[Finding]:
    out: list[Finding] = []
    if "converged" in record:
        value = record["converged"]
        if value is False:
            out.append(
                finding(
                    "SOLVER_NONCONVERGENCE",
                    "failed",
                    subject,
                    "Recorded solver result did not converge (converged=false).",
                )
            )
        elif value is not True:
            out.append(
                finding(
                    "INVALID_CONVERGENCE_METADATA",
                    "failed",
                    subject,
                    f"Field 'converged' must be a boolean, got {value!r}.",
                )
            )
    if "solver_status" in record:
        status = record["solver_status"]
        if not isinstance(status, str) or not status.strip():
            out.append(
                finding(
                    "INVALID_CONVERGENCE_METADATA",
                    "failed",
                    subject,
                    "Field 'solver_status' must be a non-empty string.",
                )
            )
        elif _status_failed(status):
            out.append(
                finding(
                    "SOLVER_NONCONVERGENCE",
                    "failed",
                    subject,
                    f"Recorded solver_status {status!r} indicates a failed or non-converged solver.",
                )
            )
    return out


def _residual_valid(value: Any) -> bool:
    if isinstance(value, Mapping):
        return bool(value) and all(_nonnegative(v) for v in value.values())
    if isinstance(value, list):
        return bool(value) and all(_nonnegative(v) for v in value)
    return _nonnegative(value)


def _check_residuals(subject: str, record: Mapping[str, Any]) -> list[Finding]:
    out: list[Finding] = []
    for key in _RESIDUAL_KEYS:
        if key in record and not _residual_valid(record[key]):
            out.append(
                finding(
                    "INVALID_CONVERGENCE_METADATA",
                    "failed",
                    subject,
                    f"Field '{key}' must contain finite non-negative residual values.",
                )
            )
    if "iterations" in record:
        iterations = record["iterations"]
        if isinstance(iterations, bool) or not isinstance(iterations, int) or iterations < 0:
            out.append(
                finding(
                    "INVALID_CONVERGENCE_METADATA",
                    "failed",
                    subject,
                    "Convergence field 'iterations' must be a non-negative integer.",
                )
            )
    return out


def _convergence_records(records: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return _unique_records(_nested(records, ("convergence", "solver_convergence")))


def _recorded_convergence(subject: str, records: list[Mapping[str, Any]]) -> list[Finding]:
    out: list[Finding] = []
    for record in records:
        for key in ("convergence", "solver_convergence"):
            if key in record and not isinstance(record[key], Mapping):
                out.append(
                    finding(
                        "INVALID_CONVERGENCE_METADATA",
                        "failed",
                        subject,
                        f"Field '{key}' must be an object.",
                    )
                )
    for record in _convergence_records(records):
        out.extend(_check_solver_status(subject, record))
        nested = any(record is not root for root in records[:1]) and all(
            record is not root for root in records
        )
        if nested:
            out.extend(_check_residuals(subject, record))
        else:
            residual_only = {k: record[k] for k in _RESIDUAL_KEYS if k in record}
            out.extend(_check_residuals(subject, residual_only))
    return out


def _local_or_inherited(
    payload: Mapping[str, Any],
    bench: NormalizedBenchmark,
    keys: tuple[str, ...],
) -> list[Mapping[str, Any]]:
    local = _unique_records([bench.raw, bench.details])
    inherited = _unique_records([payload, mapping(payload.get("details"))])
    if any(any(k in record for k in keys) for record in local):
        return local
    return inherited


def _require_convergence(
    payload: Mapping[str, Any], bench: NormalizedBenchmark
) -> list[Finding]:
    keys = ("converged", "convergence", "solver_convergence", "solver_status") + _RESIDUAL_KEYS
    records = _convergence_records(_local_or_inherited(payload, bench, keys))
    converged = [r["converged"] for r in records if "converged" in r]
    residuals = [r[k] for r in records for k in _RESIDUAL_KEYS if k in r]
    statuses = [r["solver_status"] for r in records if "solver_status" in r]
    out: list[Finding] = []
    subject = f"{bench.name}.convergence"
    if not converged or any(v is not True for v in converged) or not residuals:
        out.append(
            finding(
                "MISSING_SOLVER_CONVERGENCE",
                "missing",
                subject,
                "Policy requires explicit converged=true and a finite non-negative residual "
                "for every simulated benchmark.",
            )
        )
    for status in statuses:
        if isinstance(status, str) and status.strip().lower() not in _SUCCESS_STATUS:
            if not _status_failed(status):
                out.append(
                    finding(
                        "INVALID_CONVERGENCE_METADATA",
                        "failed",
                        subject,
                        f"Unrecognized solver_status {status!r} cannot establish convergence.",
                    )
                )
    return out


def _mesh_value_valid(key: str, value: Any) -> bool:
    if key in _COUNT_KEYS:
        return not isinstance(value, bool) and isinstance(value, int) and value > 0
    if key in _SIZE_KEYS:
        return finite(value) and value > 0
    if key == "element_type":
        return nonempty(value) and value.strip().lower() not in _PLACEHOLDERS
    return True


def _check_mesh_record(subject: str, record: Mapping[str, Any]) -> list[Finding]:
    out: list[Finding] = []
    for key in _COUNT_KEYS + _SIZE_KEYS + ("element_type",):
        if key in record and not _mesh_value_valid(key, record[key]):
            out.append(
                finding(
                    "INVALID_MESH_METADATA",
                    "failed",
                    subject,
                    f"Mesh/discretization field '{key}' is invalid: {record[key]!r}.",
                )
            )
    return out


def _require_mesh(payload: Mapping[str, Any], bench: NormalizedBenchmark) -> list[Finding]:
    keys = _COUNT_KEYS + _SIZE_KEYS + ("element_type",) + _MESH_CONTAINERS
    records = _local_or_inherited(payload, bench, keys)
    subject = f"{bench.name}.mesh"
    out: list[Finding] = []
    for record in records:
        for key in _MESH_CONTAINERS:
            if key in record and not isinstance(record[key], Mapping):
                out.append(
                    finding(
                        "INVALID_MESH_METADATA",
                        "failed",
                        subject,
                        f"Field '{key}' must be an object describing the discretization.",
                    )
                )
    expanded = _unique_records(_nested(records, _MESH_CONTAINERS))
    for record in expanded:
        out.extend(_check_mesh_record(subject, record))
    has_size = any(
        key in record and _mesh_value_valid(key, record[key])
        for record in expanded
        for key in _COUNT_KEYS + _SIZE_KEYS
    )
    if not has_size:
        out.append(
            finding(
                "MISSING_MESH_METADATA",
                "missing",
                subject,
                "Policy requires mesh/discretization metadata: a positive node, element, "
                "or cell count, mesh size, or time step for every simulated benchmark. "
                "Mesh metadata presence alone would not demonstrate mesh convergence.",
            )
        )
    elif not out:
        out.append(
            finding(
                "MESH_METADATA_PRESENT",
                "passed",
                subject,
                "Mesh/discretization metadata is present, satisfying require_mesh_metadata. "
                "This confirms metadata presence only and does not demonstrate mesh convergence.",
            )
        )
    return out


def _uncertainty_valid(value: Any) -> bool:
    if isinstance(value, Mapping):
        if "value" in value:
            return (
                _nonnegative(value["value"])
                and set(value) <= OBJECT_FIELDS
                and ("unit" not in value or nonempty(value["unit"]))
                and object_qualifiers_valid(value)
            )
        return bool(value) and all(
            _nonnegative(v) or (isinstance(v, Mapping) and "value" in v and _uncertainty_valid(v))
            for v in value.values()
        )
    return _nonnegative(value)


def _check_uncertainty(subject: str, records: list[Mapping[str, Any]]) -> list[Finding]:
    out: list[Finding] = []
    for record in records:
        for key in _UNCERTAINTY_KEYS:
            if key in record and not _uncertainty_valid(record[key]):
                out.append(
                    finding(
                        "INVALID_MEASUREMENT_UNCERTAINTY",
                        "failed",
                        f"{subject}.{key}",
                        f"Recorded '{key}' must be a finite non-negative number "
                        "or a non-empty mapping of such values.",
                    )
                )
    return out


def _instrument_recorded(records: list[Mapping[str, Any]]) -> bool:
    return any(
        nonempty(record.get(key))
        for record in records
        for key in ("instrument_id", "sensor_id", "instrument", "sensor")
    )


def _inherit_physical_fields(
    payload: Mapping[str, Any],
    bench: NormalizedBenchmark,
    local: list[Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    """Fill physical metadata groups absent locally from report-level declarations."""
    groups = (
        ("instrument_id", "sensor_id", "instrument", "sensor"),
        ("calibration_id",),
        ("calibration_date",),
        _UNCERTAINTY_KEYS,
    )
    inherited: dict[str, Any] = {}
    report_records = [
        r for r in physical_records(payload, bench)
        if all(r is not local_record for local_record in local)
    ]
    for group in groups:
        if any(key in record for record in local for key in group):
            continue
        for record in report_records:
            found = [key for key in group if key in record]
            if found:
                for key in found:
                    inherited[key] = record[key]
                break
    return [*local, inherited] if inherited else local


def _require_uncertainty(
    payload: Mapping[str, Any], bench: NormalizedBenchmark
) -> list[Finding]:
    local = _unique_records([bench.raw, bench.details])
    local_keys = (
        "instrument_id", "sensor_id", "instrument", "sensor",
        "calibration_id", "calibration_date", "calibration",
    ) + _UNCERTAINTY_KEYS
    if any(any(k in r for k in local_keys) for r in local):
        records = _unique_records(_nested(local, ("instrument", "calibration")))
        records = _inherit_physical_fields(payload, bench, records)
    else:
        records = _unique_records(physical_records(payload, bench))
    missing: list[str] = []
    if not _instrument_recorded(records):
        missing.append("instrument_id or sensor_id")
    if not any(nonempty(r.get("calibration_id")) for r in records):
        missing.append("calibration_id")
    if not any(valid_calibration_date(r.get("calibration_date")) for r in records):
        missing.append("calibration_date")
    if not any(
        key in r and _uncertainty_valid(r[key])
        for r in records
        for key in _UNCERTAINTY_KEYS
    ):
        missing.append("measurement uncertainty")
    if not missing:
        return []
    return [
        finding(
            "MISSING_PHYSICAL_UNCERTAINTY",
            "missing",
            f"{bench.name}.uncertainty",
            "Policy requires physical instrument, calibration, and uncertainty metadata; missing: "
            + ", ".join(missing) + ".",
        )
    ]


def _modulus_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    normalized = key.strip().lower().replace("'", "").replace("\u2019", "")
    normalized = re.sub(r"[\s-]+", "_", normalized)
    return _MODULUS_RE.fullmatch(normalized) is not None


def _material_values(records: list[Mapping[str, Any]]) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    stack: list[tuple[Mapping[str, Any], bool]] = [(r, False) for r in records]
    while stack:
        record, in_material = stack.pop()
        for key, value in record.items():
            if _modulus_key(key):
                actual = value.get("value") if isinstance(value, Mapping) else value
                out.append((str(key), actual))
            elif key in _MATERIAL_CONTAINERS or in_material:
                if isinstance(value, Mapping):
                    stack.append((value, True))
                elif isinstance(value, list):
                    stack.extend((v, True) for v in value if isinstance(v, Mapping))
    return out


def _check_materials(subject: str, records: list[Mapping[str, Any]]) -> list[Finding]:
    out: list[Finding] = []
    for key, value in _material_values(records):
        if not finite(value) or value <= 0:
            out.append(
                finding(
                    "INVALID_MATERIAL_PROPERTY",
                    "failed",
                    f"{subject}.{key}",
                    f"Material property '{key}' must be a finite positive modulus, got {value!r}.",
                )
            )
    return out


def _recorded_failures(subject: str, records: list[Mapping[str, Any]]) -> list[Finding]:
    out = _recorded_convergence(subject, records)
    out.extend(_check_uncertainty(subject, _unique_records(_nested(records, ("instrument", "calibration")))))
    out.extend(_check_materials(subject, records))
    return out


def _policy_checks(
    payload: Mapping[str, Any],
    data: NormalizedEvidenceInput,
    bench: NormalizedBenchmark,
    policy: Any,
) -> list[Finding]:
    origin = benchmark_evidence_type(bench, data)
    simulated = origin in (EVIDENCE_SIMULATED, EVIDENCE_UNKNOWN, "hybrid")
    physical = origin in (EVIDENCE_PHYSICAL, "hybrid")
    out: list[Finding] = []
    if simulated and _enabled(policy, "require_solver_convergence"):
        out.extend(_require_convergence(payload, bench))
    if simulated and _enabled(policy, "require_mesh_metadata"):
        out.extend(_require_mesh(payload, bench))
    if physical and _enabled(policy, "require_physical_uncertainty"):
        out.extend(_require_uncertainty(payload, bench))
    return out


def verify_vv(
    payload: Mapping[str, Any],
    data: NormalizedEvidenceInput,
    policy: Any,
) -> list[Finding]:
    """Validate recorded V&V metadata and auditor-selected V&V requirements."""
    out = _check_activity_values("report.vv_activity", _activity_declarations([payload]))
    if data.input_format != "single_benchmark_report":
        out.extend(
            _recorded_failures(
                "report", _unique_records([payload, mapping(payload.get("details"))])
            )
        )
    for bench in data.benchmarks:
        if data.input_format == "single_benchmark_report":
            local = _unique_records([bench.raw, bench.details])
            out.extend(
                _check_activity_values(
                    f"{bench.name}.vv_activity", _activity_declarations([bench.details])
                )
            )
        else:
            local = _unique_records([bench.raw, bench.details])
            out.extend(
                _check_activity_values(
                    f"{bench.name}.vv_activity", _activity_declarations(local)
                )
            )
        out.extend(_recorded_failures(bench.name, local))
        activity = effective_activity(payload, bench)
        out.extend(_activity_origin_check(bench, data, activity))
        out.extend(_required_activity(bench, activity, policy))
        out.extend(_policy_checks(payload, data, bench, policy))
    out.extend(check_solver_residuals(payload, data, policy))
    out.extend(check_mesh_studies(payload))
    return dedupe(out)
