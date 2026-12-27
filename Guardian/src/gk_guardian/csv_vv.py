"""CSV sidecar and column support for V&V and traceability metadata."""

from __future__ import annotations

import copy
from typing import Any

VV_METADATA_FIELDS = frozenset(
    {
        "vv_activity",
        "converged",
        "solver_status",
        "residual_norm",
        "residual",
        "final_residual",
        "residuals",
        "convergence",
        "solver_convergence",
        "mesh",
        "discretization",
        "element_type",
        "node_count",
        "element_count",
        "cell_count",
        "mesh_size",
        "element_size",
        "time_step",
        "timestep",
        "dt",
        "instrument_id",
        "sensor_id",
        "instrument",
        "sensor",
        "calibration_id",
        "calibration_date",
        "calibration",
        "uncertainty",
        "measurement_uncertainty",
        "uncertainty_unit",
        "uncertainty_type",
        "confidence_level",
        "material",
        "materials",
        "material_properties",
        "youngs_modulus",
        "elastic_modulus",
        "traceability",
        "specification",
        "spec",
        "spec_artifact",
        "mesh_converged",
        "mesh_independent",
        "mesh_study_passed",
        "mesh_diverged",
        "mesh_study_failed",
        "mesh_convergence_status",
        "mesh_study_status",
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
        "case_id",
        "revision",
        "load_case_id",
        "spec_sha256",
    }
)


def apply_benchmark_metadata(
    payload: dict[str, Any], benchmarks: dict[str, dict[str, Any]]
) -> str | None:
    """Attach optional per-benchmark sidecar metadata; return an error message if invalid."""
    if "benchmark_metadata" not in payload:
        return None
    metadata = payload.pop("benchmark_metadata")
    if not isinstance(metadata, dict):
        return "Metadata field 'benchmark_metadata' must be an object."
    for name, values in metadata.items():
        if name not in benchmarks:
            return f"Metadata 'benchmark_metadata' refers to unknown CSV benchmark '{name}'."
        if not isinstance(values, dict):
            return f"Metadata 'benchmark_metadata.{name}' must be an object."
        unknown = sorted(str(key) for key in set(values) - VV_METADATA_FIELDS)
        if unknown:
            return (
                f"Metadata 'benchmark_metadata.{name}' contains unsupported field(s): "
                + ", ".join(unknown) + "."
            )
        bench = benchmarks[name]
        for key, value in values.items():
            if key in bench and bench[key] != value:
                return (
                    f"CSV benchmark '{name}' has conflicting '{key}' values "
                    "in the CSV and metadata sidecar."
                )
            bench[key] = copy.deepcopy(value)
    return None
