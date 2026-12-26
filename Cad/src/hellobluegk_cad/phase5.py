"""Phase 5 simulation validation against standard analytical FEA and CFD benchmarks."""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .calculix_solver import (
    DEFAULT_DETECT_TIMEOUT_SECONDS as CALCULIX_DEFAULT_TIMEOUT,
    detect_calculix,
    parse_dat_displacements,
    run_calculix,
)
from .errors import CadError
from .openfoam_cfd import (
    BLOCKMESH_ENV,
    DEFAULT_DETECT_TIMEOUT_SECONDS as OPENFOAM_DEFAULT_TIMEOUT,
    ICOFOAM_ENV,
    _build_openfoam_env,
    _fatal_error_lines,
    _has_end_marker,
    _numeric_time_dirs,
    detect_openfoam,
    find_openfoam_executable,
    find_openfoam_project_dir,
    parse_blockmesh_stats,
)
from .paraview_viz import (
    DEFAULT_DETECT_TIMEOUT_SECONDS as PARAVIEW_DEFAULT_TIMEOUT,
    detect_paraview,
    inspect_with_paraview,
)
from .paths import prepare_output_dir

DEFAULT_TENSION_TOLERANCE = 0.01  # 1.0% relative error
DEFAULT_CANTILEVER_TOLERANCE = 0.05  # 5.0% relative error
DEFAULT_POISEUILLE_TOLERANCE = 0.05  # 5.0% relative error


@dataclass(frozen=True)
class BenchmarkResult:
    benchmark: str
    solver: str
    ok: bool
    measured: dict[str, Any]
    analytical: dict[str, Any]
    relative_error: dict[str, float]
    tolerance: dict[str, float]
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "benchmark": self.benchmark,
            "solver": self.solver,
            "ok": self.ok,
            "measured": self.measured,
            "analytical": self.analytical,
            "relative_error": self.relative_error,
            "tolerance": self.tolerance,
            "details": self.details,
        }


def compute_relative_error(measured: float, analytical: float) -> float:
    """Compute |measured - analytical| / |analytical| with finite-value validation."""
    if not (math.isfinite(measured) and math.isfinite(analytical)):
        raise ValueError("Measured and analytical values must be finite numbers.")
    denom = abs(analytical)
    if denom == 0.0:
        raise ValueError("Analytical reference value must be non-zero.")
    return abs(measured - analytical) / denom


def evaluate_benchmark_tolerances(
    measured: dict[str, float],
    analytical: dict[str, float],
    tolerances: dict[str, float],
) -> tuple[bool, dict[str, float], list[str]]:
    """Evaluate relative error of each metric against its documented tolerance."""
    relative_errors: dict[str, float] = {}
    violations: list[str] = []
    for metric, limit in tolerances.items():
        if limit <= 0.0 or not math.isfinite(limit):
            raise ValueError(f"Tolerance for {metric!r} must be a positive finite number.")
        if metric not in measured or metric not in analytical:
            raise ValueError(f"Metric {metric!r} missing from measured or analytical dict.")
        rel_err = compute_relative_error(measured[metric], analytical[metric])
        relative_errors[metric] = rel_err
        if rel_err > limit:
            violations.append(
                f"{metric}: relative error {rel_err:.6g} exceeds tolerance {limit:.6g}"
            )
    return len(violations) == 0, relative_errors, violations


def analytical_tension_bar(
    *,
    force_n: float = 10000.0,
    length_mm: float = 100.0,
    width_mm: float = 10.0,
    height_mm: float = 10.0,
    youngs_modulus_mpa: float = 210000.0,
    poisson_ratio: float = 0.3,
) -> dict[str, float]:
    """Closed-form linear elasticity solution for a uniaxial tension bar."""
    if (
        force_n <= 0.0
        or length_mm <= 0.0
        or width_mm <= 0.0
        or height_mm <= 0.0
        or youngs_modulus_mpa <= 0.0
        or not (0.0 <= poisson_ratio < 0.5)
    ):
        raise ValueError("Tension bar parameters must be positive with 0 <= nu < 0.5.")

    area_mm2 = width_mm * height_mm
    axial_stress_mpa = force_n / area_mm2
    axial_strain = axial_stress_mpa / youngs_modulus_mpa
    axial_elongation_mm = axial_strain * length_mm
    lateral_contraction_y_mm = -poisson_ratio * axial_strain * width_mm
    lateral_contraction_z_mm = -poisson_ratio * axial_strain * height_mm
    return {
        "area_mm2": area_mm2,
        "axial_stress_mpa": axial_stress_mpa,
        "axial_strain": axial_strain,
        "axial_elongation_mm": axial_elongation_mm,
        "lateral_contraction_y_mm": lateral_contraction_y_mm,
        "lateral_contraction_z_mm": lateral_contraction_z_mm,
    }


def analytical_cantilever_beam(
    *,
    force_n: float = 100.0,
    length_mm: float = 200.0,
    width_mm: float = 10.0,
    height_mm: float = 10.0,
    youngs_modulus_mpa: float = 210000.0,
    poisson_ratio: float = 0.3,
    shear_factor: float = 5.0 / 6.0,
) -> dict[str, float]:
    """Euler-Bernoulli and Timoshenko analytical tip deflection for a cantilever beam."""
    if (
        force_n <= 0.0
        or length_mm <= 0.0
        or width_mm <= 0.0
        or height_mm <= 0.0
        or youngs_modulus_mpa <= 0.0
        or not (0.0 <= poisson_ratio < 0.5)
        or shear_factor <= 0.0
    ):
        raise ValueError("Cantilever beam parameters must be positive with 0 <= nu < 0.5.")

    area_mm2 = width_mm * height_mm
    moment_of_inertia_mm4 = width_mm * (height_mm**3) / 12.0
    shear_modulus_mpa = youngs_modulus_mpa / (2.0 * (1.0 + poisson_ratio))
    euler_bernoulli_deflection_mm = (
        force_n * (length_mm**3) / (3.0 * youngs_modulus_mpa * moment_of_inertia_mm4)
    )
    shear_deflection_mm = force_n * length_mm / (shear_factor * shear_modulus_mpa * area_mm2)
    tip_deflection_mm = euler_bernoulli_deflection_mm + shear_deflection_mm
    return {
        "area_mm2": area_mm2,
        "moment_of_inertia_mm4": moment_of_inertia_mm4,
        "shear_modulus_mpa": shear_modulus_mpa,
        "euler_bernoulli_deflection_mm": euler_bernoulli_deflection_mm,
        "shear_deflection_mm": shear_deflection_mm,
        "tip_deflection_mm": tip_deflection_mm,
    }


def analytical_poiseuille_flow(
    y_positions: list[float],
    *,
    height_m: float = 0.02,
    mean_velocity_m_s: float = 0.5,
    kinematic_viscosity_m2_s: float = 1.0e-3,
) -> dict[str, Any]:
    """Closed-form laminar 2D planar Poiseuille channel flow solution."""
    if (
        height_m <= 0.0
        or mean_velocity_m_s <= 0.0
        or kinematic_viscosity_m2_s <= 0.0
        or not y_positions
    ):
        raise ValueError("Poiseuille parameters must be positive and y_positions non-empty.")

    half_h = 0.5 * height_m
    centerline_velocity_m_s = 1.5 * mean_velocity_m_s
    pressure_gradient_m_s2 = (
        12.0 * kinematic_viscosity_m2_s * mean_velocity_m_s / (height_m**2)
    )
    reynolds_number = mean_velocity_m_s * height_m / kinematic_viscosity_m2_s
    profile_u_m_s = [
        centerline_velocity_m_s * (1.0 - ((y - half_h) / half_h) ** 2)
        for y in y_positions
    ]
    return {
        "centerline_velocity_m_s": centerline_velocity_m_s,
        "pressure_gradient_m_s2": pressure_gradient_m_s2,
        "reynolds_number": reynolds_number,
        "profile_u_m_s": profile_u_m_s,
    }


def generate_tension_bar_deck(
    *,
    force_n: float = 10000.0,
    length_mm: float = 100.0,
    width_mm: float = 10.0,
    height_mm: float = 10.0,
    youngs_modulus_mpa: float = 210000.0,
    poisson_ratio: float = 0.3,
    nx: int = 10,
    ny: int = 2,
    nz: int = 2,
) -> tuple[str, dict[str, Any]]:
    """Generate a CalculiX C3D8 deck for a statically determinate uniaxial tension bar."""
    if nx < 1 or ny < 1 or nz < 1:
        raise ValueError("Mesh divisions nx, ny, nz must be >= 1.")

    dx = length_mm / nx
    dy = width_mm / ny
    dz = height_mm / nz

    def nid(i: int, j: int, k: int) -> int:
        return 1 + i + (nx + 1) * (j + (ny + 1) * k)

    node_lines: list[str] = ["*NODE, NSET=NALL"]
    x0_nodes: list[int] = []
    y0_nodes: list[int] = []
    z0_nodes: list[int] = []
    tip_nodes: list[int] = []
    y_top_nodes: list[int] = []
    z_top_nodes: list[int] = []

    for k in range(nz + 1):
        z = k * dz
        for j in range(ny + 1):
            y = j * dy
            for i in range(nx + 1):
                x = i * dx
                node_id = nid(i, j, k)
                node_lines.append(f"{node_id}, {x:.6f}, {y:.6f}, {z:.6f}")
                if i == 0:
                    x0_nodes.append(node_id)
                if j == 0:
                    y0_nodes.append(node_id)
                if k == 0:
                    z0_nodes.append(node_id)
                if i == nx:
                    tip_nodes.append(node_id)
                if j == ny:
                    y_top_nodes.append(node_id)
                if k == nz:
                    z_top_nodes.append(node_id)

    elem_lines: list[str] = ["*ELEMENT, TYPE=C3D8, ELSET=EALL"]
    eid = 0
    for k in range(nz):
        for j in range(ny):
            for i in range(nx):
                eid += 1
                n1 = nid(i, j, k)
                n2 = nid(i + 1, j, k)
                n3 = nid(i + 1, j + 1, k)
                n4 = nid(i, j + 1, k)
                n5 = nid(i, j, k + 1)
                n6 = nid(i + 1, j, k + 1)
                n7 = nid(i + 1, j + 1, k + 1)
                n8 = nid(i, j + 1, k + 1)
                elem_lines.append(
                    f"{eid}, {n1}, {n2}, {n3}, {n4}, {n5}, {n6}, {n7}, {n8}"
                )

    def _nset_lines(name: str, ids: list[int]) -> list[str]:
        out = [f"*NSET, NSET={name}"]
        for start in range(0, len(ids), 10):
            out.append(", ".join(str(v) for v in ids[start : start + 10]))
        return out

    # Consistent nodal forces for uniform tensile traction sigma_x = F / (W * H) on x = L
    stress_mpa = force_n / (width_mm * height_mm)
    cload_lines = ["*CLOAD"]
    for k in range(nz + 1):
        wk = 0.5 if k in (0, nz) else 1.0
        for j in range(ny + 1):
            wj = 0.5 if j in (0, ny) else 1.0
            nodal_force = stress_mpa * dy * dz * wj * wk
            cload_lines.append(f"{nid(nx, j, k)}, 1, {nodal_force:.10g}")

    lines: list[str] = [
        "** Phase 5 FEA Benchmark 1: Uniaxial Tension Bar (C3D8)",
        *node_lines,
        *elem_lines,
        *_nset_lines("X0", x0_nodes),
        *_nset_lines("Y0", y0_nodes),
        *_nset_lines("Z0", z0_nodes),
        "*MATERIAL, NAME=STEEL",
        "*ELASTIC",
        f"{youngs_modulus_mpa:.6f}, {poisson_ratio:.6f}",
        "*SOLID SECTION, ELSET=EALL, MATERIAL=STEEL",
        "*BOUNDARY",
        "X0, 1, 1, 0.0",
        "Y0, 2, 2, 0.0",
        "Z0, 3, 3, 0.0",
        "*STEP",
        "*STATIC",
        *cload_lines,
        "*NODE PRINT, NSET=NALL",
        "U",
        "*NODE FILE",
        "U",
        "*END STEP",
        "",
    ]

    meta = {
        "node_count": (nx + 1) * (ny + 1) * (nz + 1),
        "element_count": eid,
        "element_type": "C3D8",
        "tip_nodes": tip_nodes,
        "y_top_nodes": y_top_nodes,
        "z_top_nodes": z_top_nodes,
    }
    return "\n".join(lines), meta


def generate_cantilever_beam_deck(
    *,
    force_n: float = 100.0,
    length_mm: float = 200.0,
    width_mm: float = 10.0,
    height_mm: float = 10.0,
    youngs_modulus_mpa: float = 210000.0,
    poisson_ratio: float = 0.3,
    nx: int = 10,
    ny: int = 2,
    nz: int = 2,
) -> tuple[str, dict[str, Any]]:
    """Generate a CalculiX C3D20R quadratic hex deck for a slender cantilever beam."""
    if nx < 1 or ny < 1 or nz < 1:
        raise ValueError("Mesh divisions nx, ny, nz must be >= 1.")

    # Use integer grid coordinates in half-element steps: ix in [0..2*nx], etc.
    dx2 = length_mm / (2 * nx)
    dy2 = height_mm / (2 * ny)
    dz2 = width_mm / (2 * nz)

    node_map: dict[tuple[int, int, int], int] = {}
    node_coords: list[tuple[int, float, float, float]] = []

    def get_node(ix: int, iy: int, iz: int) -> int:
        key = (ix, iy, iz)
        existing = node_map.get(key)
        if existing is not None:
            return existing
        new_id = len(node_coords) + 1
        node_map[key] = new_id
        node_coords.append((new_id, ix * dx2, iy * dy2, iz * dz2))
        return new_id

    elements: list[tuple[int, list[int]]] = []
    eid = 0
    for k in range(nz):
        kz = 2 * k
        for j in range(ny):
            jy = 2 * j
            for i in range(nx):
                ix = 2 * i
                eid += 1
                # Standard CalculiX/Abaqus C3D20R 20-node brick ordering
                nodes = [
                    # Corners 1..8
                    get_node(ix, jy, kz),
                    get_node(ix + 2, jy, kz),
                    get_node(ix + 2, jy + 2, kz),
                    get_node(ix, jy + 2, kz),
                    get_node(ix, jy, kz + 2),
                    get_node(ix + 2, jy, kz + 2),
                    get_node(ix + 2, jy + 2, kz + 2),
                    get_node(ix, jy + 2, kz + 2),
                    # Midside edges 9..12 (z = kz)
                    get_node(ix + 1, jy, kz),
                    get_node(ix + 2, jy + 1, kz),
                    get_node(ix + 1, jy + 2, kz),
                    get_node(ix, jy + 1, kz),
                    # Midside edges 13..16 (z = kz + 2)
                    get_node(ix + 1, jy, kz + 2),
                    get_node(ix + 2, jy + 1, kz + 2),
                    get_node(ix + 1, jy + 2, kz + 2),
                    get_node(ix, jy + 1, kz + 2),
                    # Vertical edges 17..20
                    get_node(ix, jy, kz + 1),
                    get_node(ix + 2, jy, kz + 1),
                    get_node(ix + 2, jy + 2, kz + 1),
                    get_node(ix, jy + 2, kz + 1),
                ]
                elements.append((eid, nodes))

    root_nodes = [nid for (ix, _, _), nid in node_map.items() if ix == 0]
    tip_nodes = [nid for (ix, _, _), nid in node_map.items() if ix == 2 * nx]
    root_nodes.sort()
    tip_nodes.sort()

    # Distribute downward tip shear load (-force_n in y) across the tip face nodes
    # using consistent 8-node quadratic face integration weights (corners: -1/12, midsides: 1/3)
    # summed over all (ny * nz) tip faces so total force == -force_n exactly.
    face_force = -force_n / (ny * nz)
    tip_forces: dict[int, float] = {nid: 0.0 for nid in tip_nodes}
    ix_tip = 2 * nx
    for k in range(nz):
        kz = 2 * k
        for j in range(ny):
            jy = 2 * j
            corners = (
                node_map[(ix_tip, jy, kz)],
                node_map[(ix_tip, jy + 2, kz)],
                node_map[(ix_tip, jy + 2, kz + 2)],
                node_map[(ix_tip, jy, kz + 2)],
            )
            midsides = (
                node_map[(ix_tip, jy + 1, kz)],
                node_map[(ix_tip, jy + 2, kz + 1)],
                node_map[(ix_tip, jy + 1, kz + 2)],
                node_map[(ix_tip, jy, kz + 1)],
            )
            for nid in corners:
                tip_forces[nid] += (-1.0 / 12.0) * face_force
            for nid in midsides:
                tip_forces[nid] += (1.0 / 3.0) * face_force

    node_lines = ["*NODE, NSET=NALL"] + [
        f"{nid}, {x:.6f}, {y:.6f}, {z:.6f}" for nid, x, y, z in node_coords
    ]

    elem_lines = ["*ELEMENT, TYPE=C3D20R, ELSET=EALL"]
    for el_id, nlist in elements:
        # CalculiX allows at most 16 entries per line
        line1 = ", ".join(str(v) for v in [el_id, *nlist[:15]]) + ","
        line2 = ", ".join(str(v) for v in nlist[15:])
        elem_lines.append(line1)
        elem_lines.append(line2)

    root_nset = ["*NSET, NSET=ROOT"]
    for start in range(0, len(root_nodes), 10):
        root_nset.append(", ".join(str(v) for v in root_nodes[start : start + 10]))

    tip_nset = ["*NSET, NSET=TIP"]
    for start in range(0, len(tip_nodes), 10):
        tip_nset.append(", ".join(str(v) for v in tip_nodes[start : start + 10]))

    cload_lines = ["*CLOAD"] + [
        f"{nid}, 2, {f_val:.10g}" for nid, f_val in sorted(tip_forces.items())
    ]

    lines = [
        "** Phase 5 FEA Benchmark 2: Slender Cantilever Beam under Tip Shear (C3D20R)",
        *node_lines,
        *elem_lines,
        *root_nset,
        *tip_nset,
        "*MATERIAL, NAME=STEEL",
        "*ELASTIC",
        f"{youngs_modulus_mpa:.6f}, {poisson_ratio:.6f}",
        "*SOLID SECTION, ELSET=EALL, MATERIAL=STEEL",
        "*BOUNDARY",
        "ROOT, 1, 3, 0.0",
        "*STEP",
        "*STATIC",
        *cload_lines,
        "*NODE PRINT, NSET=TIP",
        "U",
        "*NODE FILE",
        "U",
        "*END STEP",
        "",
    ]

    meta = {
        "node_count": len(node_coords),
        "element_count": len(elements),
        "element_type": "C3D20R",
        "root_nodes": root_nodes,
        "tip_nodes": tip_nodes,
    }
    return "\n".join(lines), meta


def _foam_header(cls: str, obj: str) -> str:
    return (
        "FoamFile\n"
        "{\n"
        "    version     2.0;\n"
        "    format      ascii;\n"
        f"    class       {cls};\n"
        f"    object      {obj};\n"
        "}\n\n"
    )


def write_poiseuille_case(
    case_dir: Path,
    *,
    length_m: float = 0.40,
    height_m: float = 0.02,
    span_m: float = 0.01,
    mean_velocity_m_s: float = 0.5,
    kinematic_viscosity_m2_s: float = 1.0e-3,
    nx: int = 40,
    ny: int = 20,
    delta_t: float = 0.001,
    end_time: float = 1.0,
) -> tuple[Path, dict[str, Any]]:
    """Write a 2D laminar planar Poiseuille channel flow OpenFOAM case."""
    if nx < 4 or ny < 4:
        raise ValueError("Poiseuille mesh requires nx >= 4 and ny >= 4.")

    (case_dir / "0").mkdir(parents=True, exist_ok=True)
    (case_dir / "constant").mkdir(parents=True, exist_ok=True)
    (case_dir / "system").mkdir(parents=True, exist_ok=True)

    foam_file = case_dir / "case.foam"
    foam_file.write_text("", encoding="utf-8")

    block_mesh = (
        _foam_header("dictionary", "blockMeshDict")
        + "scale 1;\n\n"
        + "vertices\n(\n"
        + f"    (0 0 0)\n"
        + f"    ({length_m} 0 0)\n"
        + f"    ({length_m} {height_m} 0)\n"
        + f"    (0 {height_m} 0)\n"
        + f"    (0 0 {span_m})\n"
        + f"    ({length_m} 0 {span_m})\n"
        + f"    ({length_m} {height_m} {span_m})\n"
        + f"    (0 {height_m} {span_m})\n"
        + ");\n\n"
        + f"blocks\n(\n    hex (0 1 2 3 4 5 6 7) ({nx} {ny} 1) simpleGrading (1 1 1)\n);\n\n"
        + "edges\n(\n);\n\n"
        + "boundary\n(\n"
        + "    inlet\n    {\n        type patch;\n        faces\n        (\n            (0 4 7 3)\n        );\n    }\n"
        + "    outlet\n    {\n        type patch;\n        faces\n        (\n            (1 2 6 5)\n        );\n    }\n"
        + "    walls\n    {\n        type wall;\n        faces\n        (\n            (0 1 5 4)\n            (3 7 6 2)\n        );\n    }\n"
        + "    frontAndBack\n    {\n        type empty;\n        faces\n        (\n            (0 3 2 1)\n            (4 5 6 7)\n        );\n    }\n"
        + ");\n\n"
        + "mergePatchPairs\n(\n);\n"
    )
    (case_dir / "system" / "blockMeshDict").write_text(block_mesh, encoding="utf-8")

    control_dict = (
        _foam_header("dictionary", "controlDict")
        + "application     icoFoam;\n"
        + "startFrom       startTime;\n"
        + "startTime       0;\n"
        + "stopAt          endTime;\n"
        + f"endTime         {end_time};\n"
        + f"deltaT          {delta_t};\n"
        + "writeControl    runTime;\n"
        + f"writeInterval   {end_time};\n"
        + "purgeWrite      0;\n"
        + "writeFormat     ascii;\n"
        + "writePrecision  8;\n"
        + "writeCompression off;\n"
        + "timeFormat      general;\n"
        + "timePrecision   6;\n"
        + "runTimeModifiable true;\n"
    )
    (case_dir / "system" / "controlDict").write_text(control_dict, encoding="utf-8")

    fv_schemes = (
        _foam_header("dictionary", "fvSchemes")
        + "ddtSchemes\n{\n    default         Euler;\n}\n\n"
        + "gradSchemes\n{\n    default         Gauss linear;\n}\n\n"
        + "divSchemes\n{\n    default         none;\n    div(phi,U)      Gauss linear;\n}\n\n"
        + "laplacianSchemes\n{\n    default         Gauss linear orthogonal;\n}\n\n"
        + "interpolationSchemes\n{\n    default         linear;\n}\n\n"
        + "snGradSchemes\n{\n    default         orthogonal;\n}\n"
    )
    (case_dir / "system" / "fvSchemes").write_text(fv_schemes, encoding="utf-8")

    fv_solution = (
        _foam_header("dictionary", "fvSolution")
        + "solvers\n{\n"
        + "    p\n    {\n        solver          PCG;\n        preconditioner  DIC;\n"
        + "        tolerance       1e-08;\n        relTol          0.01;\n    }\n"
        + "    pFinal\n    {\n        $p;\n        relTol          0;\n    }\n"
        + "    U\n    {\n        solver          smoothSolver;\n        smoother        symGaussSeidel;\n"
        + "        tolerance       1e-08;\n        relTol          0;\n    }\n"
        + "}\n\n"
        + "PISO\n{\n    nCorrectors     2;\n    nNonOrthogonalCorrectors 0;\n}\n"
    )
    (case_dir / "system" / "fvSolution").write_text(fv_solution, encoding="utf-8")

    transport_props = (
        _foam_header("dictionary", "transportProperties")
        + f"nu              [0 2 -1 0 0 0 0] {kinematic_viscosity_m2_s};\n"
    )
    (case_dir / "constant" / "transportProperties").write_text(
        transport_props, encoding="utf-8"
    )

    u_field = (
        _foam_header("volVectorField", "U")
        + "dimensions      [0 1 -1 0 0 0 0];\n\n"
        + f"internalField   uniform ({mean_velocity_m_s} 0 0);\n\n"
        + "boundaryField\n{\n"
        + f"    inlet\n    {{\n        type            fixedValue;\n        value           uniform ({mean_velocity_m_s} 0 0);\n    }}\n"
        + "    outlet\n    {\n        type            zeroGradient;\n    }\n"
        + "    walls\n    {\n        type            noSlip;\n    }\n"
        + "    frontAndBack\n    {\n        type            empty;\n    }\n"
        + "}\n"
    )
    (case_dir / "0" / "U").write_text(u_field, encoding="utf-8")

    p_field = (
        _foam_header("volScalarField", "p")
        + "dimensions      [0 2 -2 0 0 0 0];\n\n"
        + "internalField   uniform 0;\n\n"
        + "boundaryField\n{\n"
        + "    inlet\n    {\n        type            zeroGradient;\n    }\n"
        + "    outlet\n    {\n        type            fixedValue;\n        value           uniform 0;\n    }\n"
        + "    walls\n    {\n        type            zeroGradient;\n    }\n"
        + "    frontAndBack\n    {\n        type            empty;\n    }\n"
        + "}\n"
    )
    (case_dir / "0" / "p").write_text(p_field, encoding="utf-8")

    meta = {
        "nx": nx,
        "ny": ny,
        "nz": 1,
        "cell_count": nx * ny,
        "length_m": length_m,
        "height_m": height_m,
        "mean_velocity_m_s": mean_velocity_m_s,
        "kinematic_viscosity_m2_s": kinematic_viscosity_m2_s,
    }
    return foam_file, meta


_VECTOR_INTERNAL_RE = re.compile(
    r"internalField\s+nonuniform\s+List<vector>\s*(\d+)\s*\((.*?)\)\s*;",
    re.DOTALL,
)
_SCALAR_INTERNAL_RE = re.compile(
    r"internalField\s+nonuniform\s+List<scalar>\s*(\d+)\s*\((.*?)\)\s*;",
    re.DOTALL,
)
_VEC3_RE = re.compile(r"\(\s*([^\s()]+)\s+([^\s()]+)\s+([^\s()]+)\s*\)")


def parse_openfoam_vector_field(field_text: str) -> list[tuple[float, float, float]]:
    """Parse an ASCII OpenFOAM nonuniform List<vector> internalField."""
    match = _VECTOR_INTERNAL_RE.search(field_text or "")
    if not match:
        raise ValueError("OpenFOAM vector field does not contain a nonuniform List<vector>.")
    expected_count = int(match.group(1))
    body = match.group(2)
    vectors = [
        (float(m.group(1)), float(m.group(2)), float(m.group(3)))
        for m in _VEC3_RE.finditer(body)
    ]
    if len(vectors) != expected_count:
        raise ValueError(
            f"Expected {expected_count} vectors in OpenFOAM field, parsed {len(vectors)}."
        )
    return vectors


def parse_openfoam_scalar_field(field_text: str) -> list[float]:
    """Parse an ASCII OpenFOAM nonuniform List<scalar> internalField."""
    match = _SCALAR_INTERNAL_RE.search(field_text or "")
    if not match:
        raise ValueError("OpenFOAM scalar field does not contain a nonuniform List<scalar>.")
    expected_count = int(match.group(1))
    tokens = match.group(2).split()
    values = [float(tok) for tok in tokens]
    if len(values) != expected_count:
        raise ValueError(
            f"Expected {expected_count} scalars in OpenFOAM field, parsed {len(values)}."
        )
    return values


def run_fea_tension_benchmark(
    output_dir: str | Path | None = None,
    *,
    executable: str | None = None,
    timeout_seconds: float = CALCULIX_DEFAULT_TIMEOUT,
    tolerance: float = DEFAULT_TENSION_TOLERANCE,
) -> BenchmarkResult:
    """Run FEA Benchmark 1 (uniaxial tension bar) in CalculiX and compare against exact elasticity."""
    t0 = time.monotonic()
    directory = prepare_output_dir(output_dir) / "fea_tension_bar"
    directory.mkdir(parents=True, exist_ok=True)

    params = {
        "force_n": 10000.0,
        "length_mm": 100.0,
        "width_mm": 10.0,
        "height_mm": 10.0,
        "youngs_modulus_mpa": 210000.0,
        "poisson_ratio": 0.3,
    }
    analytical = analytical_tension_bar(**params)
    deck_text, mesh_meta = generate_tension_bar_deck(**params)
    inp_path = directory / "tension_bar.inp"
    inp_path.write_text(deck_text, encoding="utf-8")

    run_result = run_calculix(
        inp_path,
        output_dir=directory,
        executable=executable,
        timeout_seconds=timeout_seconds,
    )
    dat_text = Path(run_result.dat_path).read_text(encoding="utf-8", errors="replace")
    disp_rows = parse_dat_displacements(dat_text)
    disp_by_node = {nid: (ux, uy, uz) for nid, ux, uy, uz in disp_rows}

    tip_ux = [disp_by_node[n][0] for n in mesh_meta["tip_nodes"] if n in disp_by_node]
    y_top_uy = [disp_by_node[n][1] for n in mesh_meta["y_top_nodes"] if n in disp_by_node]
    z_top_uz = [disp_by_node[n][2] for n in mesh_meta["z_top_nodes"] if n in disp_by_node]
    if not tip_ux or not y_top_uy or not z_top_uz:
        raise CadError(
            "BENCHMARK_PARSE_FAILED",
            "CalculiX tension bar .dat output is missing expected nodal displacements.",
            {"dat_path": run_result.dat_path, "parsed_nodes": len(disp_by_node)},
        )

    measured = {
        "axial_elongation_mm": sum(tip_ux) / len(tip_ux),
        "lateral_contraction_y_mm": sum(y_top_uy) / len(y_top_uy),
        "lateral_contraction_z_mm": sum(z_top_uz) / len(z_top_uz),
    }
    analytical_targets = {
        "axial_elongation_mm": analytical["axial_elongation_mm"],
        "lateral_contraction_y_mm": analytical["lateral_contraction_y_mm"],
        "lateral_contraction_z_mm": analytical["lateral_contraction_z_mm"],
    }
    tolerances = {
        "axial_elongation_mm": tolerance,
        "lateral_contraction_y_mm": tolerance,
        "lateral_contraction_z_mm": tolerance,
    }
    passed, rel_errors, violations = evaluate_benchmark_tolerances(
        measured, analytical_targets, tolerances
    )
    elapsed_s = round(time.monotonic() - t0, 4)
    result = BenchmarkResult(
        benchmark="fea_uniaxial_tension_bar",
        solver="calculix",
        ok=passed,
        measured=measured,
        analytical=analytical_targets,
        relative_error=rel_errors,
        tolerance=tolerances,
        details={
            "solver_version": run_result.frd_version,
            "executable": run_result.executable,
            "element_type": mesh_meta["element_type"],
            "node_count": mesh_meta["node_count"],
            "element_count": mesh_meta["element_count"],
            "runtime_seconds": elapsed_s,
            "inp_path": str(inp_path),
            "dat_path": run_result.dat_path,
            "violations": violations,
        },
    )
    if not passed:
        raise CadError(
            "BENCHMARK_TOLERANCE_EXCEEDED",
            "CalculiX uniaxial tension bar benchmark exceeded tolerance.",
            result.to_dict(),
        )
    return result


def run_fea_cantilever_benchmark(
    output_dir: str | Path | None = None,
    *,
    executable: str | None = None,
    timeout_seconds: float = CALCULIX_DEFAULT_TIMEOUT,
    tolerance: float = DEFAULT_CANTILEVER_TOLERANCE,
) -> BenchmarkResult:
    """Run FEA Benchmark 2 (slender cantilever beam) in CalculiX vs Timoshenko beam theory."""
    t0 = time.monotonic()
    directory = prepare_output_dir(output_dir) / "fea_cantilever_beam"
    directory.mkdir(parents=True, exist_ok=True)

    params = {
        "force_n": 100.0,
        "length_mm": 200.0,
        "width_mm": 10.0,
        "height_mm": 10.0,
        "youngs_modulus_mpa": 210000.0,
        "poisson_ratio": 0.3,
    }
    analytical = analytical_cantilever_beam(**params)
    deck_text, mesh_meta = generate_cantilever_beam_deck(**params)
    inp_path = directory / "cantilever_beam.inp"
    inp_path.write_text(deck_text, encoding="utf-8")

    run_result = run_calculix(
        inp_path,
        output_dir=directory,
        executable=executable,
        timeout_seconds=timeout_seconds,
    )
    dat_text = Path(run_result.dat_path).read_text(encoding="utf-8", errors="replace")
    disp_rows = parse_dat_displacements(dat_text)
    disp_by_node = {nid: (ux, uy, uz) for nid, ux, uy, uz in disp_rows}

    tip_uy = [disp_by_node[n][1] for n in mesh_meta["tip_nodes"] if n in disp_by_node]
    if not tip_uy:
        raise CadError(
            "BENCHMARK_PARSE_FAILED",
            "CalculiX cantilever beam .dat output is missing tip nodal displacements.",
            {"dat_path": run_result.dat_path, "parsed_nodes": len(disp_by_node)},
        )

    mean_tip_uy = sum(tip_uy) / len(tip_uy)
    measured = {
        "tip_deflection_mm": -mean_tip_uy,
    }
    analytical_targets = {
        "tip_deflection_mm": analytical["tip_deflection_mm"],
    }
    tolerances = {
        "tip_deflection_mm": tolerance,
    }
    passed, rel_errors, violations = evaluate_benchmark_tolerances(
        measured, analytical_targets, tolerances
    )
    elapsed_s = round(time.monotonic() - t0, 4)
    result = BenchmarkResult(
        benchmark="fea_cantilever_beam",
        solver="calculix",
        ok=passed,
        measured=measured,
        analytical=analytical_targets,
        relative_error=rel_errors,
        tolerance=tolerances,
        details={
            "solver_version": run_result.frd_version,
            "executable": run_result.executable,
            "element_type": mesh_meta["element_type"],
            "node_count": mesh_meta["node_count"],
            "element_count": mesh_meta["element_count"],
            "euler_bernoulli_deflection_mm": analytical["euler_bernoulli_deflection_mm"],
            "shear_deflection_mm": analytical["shear_deflection_mm"],
            "runtime_seconds": elapsed_s,
            "inp_path": str(inp_path),
            "dat_path": run_result.dat_path,
            "violations": violations,
        },
    )
    if not passed:
        raise CadError(
            "BENCHMARK_TOLERANCE_EXCEEDED",
            "CalculiX cantilever beam benchmark exceeded tolerance.",
            result.to_dict(),
        )
    return result


def run_cfd_poiseuille_benchmark(
    output_dir: str | Path | None = None,
    *,
    blockmesh_executable: str | None = None,
    icofoam_executable: str | None = None,
    project_dir: str | Path | None = None,
    pvpython_executable: str | None = None,
    timeout_seconds: float = OPENFOAM_DEFAULT_TIMEOUT,
    paraview_timeout_seconds: float = PARAVIEW_DEFAULT_TIMEOUT,
    tolerance: float = DEFAULT_POISEUILLE_TOLERANCE,
) -> BenchmarkResult:
    """Run CFD Benchmark (2D planar Poiseuille channel flow) in OpenFOAM + ParaView verification."""
    t0 = time.monotonic()
    wm_dir = find_openfoam_project_dir(project_dir)
    bm_exe = find_openfoam_executable(
        "blockMesh",
        blockmesh_executable,
        env_var=BLOCKMESH_ENV,
        project_dir=wm_dir,
    )
    ico_exe = find_openfoam_executable(
        "icoFoam",
        icofoam_executable,
        env_var=ICOFOAM_ENV,
        project_dir=wm_dir,
    )
    if not bm_exe or not ico_exe:
        raise CadError(
            "OPENFOAM_NOT_FOUND",
            "OpenFOAM binaries (blockMesh and icoFoam) are required for the Poiseuille benchmark.",
            {
                "blockmesh_executable": bm_exe,
                "icofoam_executable": ico_exe,
                "project_dir": wm_dir,
            },
        )

    of_detect = detect_openfoam(
        bm_exe, ico_exe, project_dir=wm_dir, timeout_seconds=min(timeout_seconds, 15.0)
    )

    directory = prepare_output_dir(output_dir)
    case_dir = directory / "cfd_poiseuille"
    if case_dir.exists():
        shutil.rmtree(case_dir)

    foam_file, case_meta = write_poiseuille_case(case_dir)
    env = _build_openfoam_env(wm_dir)

    bm_log_path = case_dir / "log.blockMesh"
    ico_log_path = case_dir / "log.icoFoam"

    # Step 1: blockMesh
    try:
        bm_completed = subprocess.run(
            [bm_exe, "-case", str(case_dir)],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise CadError(
            "OPENFOAM_TIMEOUT",
            "OpenFOAM blockMesh timed out during Poiseuille benchmark.",
            {"timeout_seconds": timeout_seconds, "case_dir": str(case_dir)},
        ) from exc
    except OSError as exc:
        raise CadError(
            "OPENFOAM_EXECUTION_FAILED",
            "OpenFOAM blockMesh could not be launched.",
            {"executable": bm_exe, "error": str(exc)},
        ) from exc

    bm_output = (bm_completed.stdout or "") + "\n" + (bm_completed.stderr or "")
    bm_log_path.write_text(bm_output, encoding="utf-8")
    bm_fatal = _fatal_error_lines(bm_output)
    if bm_completed.returncode != 0 or bm_fatal or not _has_end_marker(bm_output):
        raise CadError(
            "OPENFOAM_MESH_FAILED",
            "OpenFOAM blockMesh failed for Poiseuille benchmark.",
            {
                "returncode": bm_completed.returncode,
                "fatal_errors": bm_fatal,
                "has_end_marker": _has_end_marker(bm_output),
                "log_path": str(bm_log_path),
            },
        )
    cell_count, point_count = parse_blockmesh_stats(bm_output)

    # Step 2: icoFoam
    try:
        ico_completed = subprocess.run(
            [ico_exe, "-case", str(case_dir)],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise CadError(
            "OPENFOAM_TIMEOUT",
            "OpenFOAM icoFoam timed out during Poiseuille benchmark.",
            {"timeout_seconds": timeout_seconds, "case_dir": str(case_dir)},
        ) from exc
    except OSError as exc:
        raise CadError(
            "OPENFOAM_EXECUTION_FAILED",
            "OpenFOAM icoFoam could not be launched.",
            {"executable": ico_exe, "error": str(exc)},
        ) from exc

    ico_output = (ico_completed.stdout or "") + "\n" + (ico_completed.stderr or "")
    ico_log_path.write_text(ico_output, encoding="utf-8")
    ico_fatal = _fatal_error_lines(ico_output)
    if ico_completed.returncode != 0 or ico_fatal or not _has_end_marker(ico_output):
        raise CadError(
            "OPENFOAM_SOLVE_FAILED",
            "OpenFOAM icoFoam failed for Poiseuille benchmark.",
            {
                "returncode": ico_completed.returncode,
                "fatal_errors": ico_fatal,
                "has_end_marker": _has_end_marker(ico_output),
                "log_path": str(ico_log_path),
            },
        )

    time_dirs = _numeric_time_dirs(case_dir)
    nonzero_times = [t for t in time_dirs if float(t) > 0.0]
    if not nonzero_times:
        raise CadError(
            "OPENFOAM_OUTPUT_MISSING",
            "OpenFOAM icoFoam wrote no non-zero time directory for Poiseuille benchmark.",
            {"case_dir": str(case_dir), "time_directories": time_dirs},
        )

    final_time = nonzero_times[-1]
    final_dir = case_dir / final_time
    u_path = final_dir / "U"
    p_path = final_dir / "p"
    if not u_path.is_file() or not p_path.is_file():
        raise CadError(
            "OPENFOAM_OUTPUT_MISSING",
            "OpenFOAM Poiseuille final time directory is missing U or p field.",
            {"final_time": final_time, "case_dir": str(case_dir)},
        )

    try:
        u_vectors = parse_openfoam_vector_field(u_path.read_text(encoding="utf-8"))
        p_scalars = parse_openfoam_scalar_field(p_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise CadError(
            "BENCHMARK_PARSE_FAILED",
            f"Failed to parse OpenFOAM Poiseuille fields: {exc}",
            {"final_time": final_time, "case_dir": str(case_dir)},
        ) from exc

    nx = case_meta["nx"]
    ny = case_meta["ny"]
    length_m = case_meta["length_m"]
    height_m = case_meta["height_m"]
    if len(u_vectors) != nx * ny or len(p_scalars) != nx * ny:
        raise CadError(
            "BENCHMARK_PARSE_FAILED",
            "OpenFOAM Poiseuille field length does not match structured mesh cell count.",
            {"expected": nx * ny, "u_len": len(u_vectors), "p_len": len(p_scalars)},
        )

    # Sample fully-developed profile at 75% channel length (i_sample = 3 * nx // 4)
    i_sample = (3 * nx) // 4
    dx = length_m / nx
    dy = height_m / ny
    y_positions = [(j + 0.5) * dy for j in range(ny)]
    measured_u_profile = [u_vectors[j * nx + i_sample][0] for j in range(ny)]

    analytical = analytical_poiseuille_flow(
        y_positions,
        height_m=height_m,
        mean_velocity_m_s=case_meta["mean_velocity_m_s"],
        kinematic_viscosity_m2_s=case_meta["kinematic_viscosity_m2_s"],
    )
    analytical_profile = analytical["profile_u_m_s"]

    # Centerline velocity: max of measured profile (average of two middle cells for even ny)
    measured_u_max = max(measured_u_profile)
    analytical_u_max = analytical["centerline_velocity_m_s"]

    # Profile L2 relative error over all ny cell centers at x = (i_sample + 0.5) * dx
    l2_diff = math.sqrt(
        sum((m - a) ** 2 for m, a in zip(measured_u_profile, analytical_profile))
    )
    l2_ref = math.sqrt(sum(a**2 for a in analytical_profile))
    profile_l2_rel_error = l2_diff / l2_ref

    # Pressure gradient in the fully developed region: between i1 = nx // 2 and i2 = (7 * nx) // 8
    i1 = nx // 2
    i2 = (7 * nx) // 8
    p_mean_1 = sum(p_scalars[j * nx + i1] for j in range(ny)) / ny
    p_mean_2 = sum(p_scalars[j * nx + i2] for j in range(ny)) / ny
    measured_dp_dx = (p_mean_1 - p_mean_2) / ((i2 - i1) * dx)

    # Cross-verify solved OpenFOAM dataset with ParaView headlessly
    paraview_inspect = inspect_with_paraview(
        foam_file,
        pvpython_executable=pvpython_executable,
        timeout_seconds=paraview_timeout_seconds,
    )

    measured = {
        "centerline_velocity_m_s": measured_u_max,
        "pressure_gradient_m_s2": measured_dp_dx,
    }
    analytical_targets = {
        "centerline_velocity_m_s": analytical_u_max,
        "pressure_gradient_m_s2": analytical["pressure_gradient_m_s2"],
    }
    tolerances = {
        "centerline_velocity_m_s": tolerance,
        "pressure_gradient_m_s2": tolerance,
    }
    passed_scalar, rel_errors, violations = evaluate_benchmark_tolerances(
        measured, analytical_targets, tolerances
    )
    rel_errors["velocity_profile_l2"] = profile_l2_rel_error
    tolerances["velocity_profile_l2"] = tolerance
    if profile_l2_rel_error > tolerance:
        violations.append(
            f"velocity_profile_l2: relative error {profile_l2_rel_error:.6g} "
            f"exceeds tolerance {tolerance:.6g}"
        )
    passed = passed_scalar and profile_l2_rel_error <= tolerance
    elapsed_s = round(time.monotonic() - t0, 4)

    result = BenchmarkResult(
        benchmark="cfd_planar_poiseuille_flow",
        solver="openfoam",
        ok=passed,
        measured={**measured, "velocity_profile_l2_error": profile_l2_rel_error},
        analytical=analytical_targets,
        relative_error=rel_errors,
        tolerance=tolerances,
        details={
            "solver_version": of_detect.get("version"),
            "blockmesh_executable": bm_exe,
            "icofoam_executable": ico_exe,
            "cell_count": cell_count if cell_count is not None else case_meta["cell_count"],
            "point_count": point_count,
            "reynolds_number": analytical["reynolds_number"],
            "sample_x_m": (i_sample + 0.5) * dx,
            "final_time": final_time,
            "runtime_seconds": elapsed_s,
            "case_dir": str(case_dir),
            "foam_file": str(foam_file),
            "paraview_inspect": paraview_inspect.to_dict(),
            "violations": violations,
        },
    )
    if not passed:
        raise CadError(
            "BENCHMARK_TOLERANCE_EXCEEDED",
            "OpenFOAM planar Poiseuille flow benchmark exceeded tolerance.",
            result.to_dict(),
        )
    return result


def run_fea_benchmarks(
    output_dir: str | Path | None = None,
    *,
    executable: str | None = None,
    timeout_seconds: float = CALCULIX_DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Run both CalculiX FEA validation benchmarks (tension bar + cantilever beam)."""
    calculix_status = detect_calculix(executable, timeout_seconds=min(timeout_seconds, 15.0))
    if not calculix_status.get("ok"):
        raise CadError(
            "CALCULIX_NOT_FOUND",
            "CalculiX is required for Phase 5 FEA benchmarks.",
            {"calculix": calculix_status},
        )
    directory = prepare_output_dir(output_dir)
    tension = run_fea_tension_benchmark(
        directory, executable=executable, timeout_seconds=timeout_seconds
    )
    cantilever = run_fea_cantilever_benchmark(
        directory, executable=executable, timeout_seconds=timeout_seconds
    )
    return {
        "ok": True,
        "code": "FEA_BENCHMARKS_PASSED",
        "message": "CalculiX FEA benchmarks (uniaxial tension bar and cantilever beam) passed within tolerance.",
        "output_dir": str(directory),
        "calculix": calculix_status,
        "benchmarks": {
            "uniaxial_tension_bar": tension.to_dict(),
            "cantilever_beam": cantilever.to_dict(),
        },
    }


def run_fea_benchmarks_safe(
    output_dir: str | Path | None = None,
    *,
    executable: str | None = None,
    timeout_seconds: float = CALCULIX_DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Run run_fea_benchmarks and return a JSON-serializable dict, catching CadError."""
    try:
        return run_fea_benchmarks(
            output_dir, executable=executable, timeout_seconds=timeout_seconds
        )
    except CadError as exc:
        return exc.to_dict()


def run_cfd_benchmarks(
    output_dir: str | Path | None = None,
    *,
    blockmesh_executable: str | None = None,
    icofoam_executable: str | None = None,
    project_dir: str | Path | None = None,
    pvpython_executable: str | None = None,
    timeout_seconds: float = OPENFOAM_DEFAULT_TIMEOUT,
    paraview_timeout_seconds: float = PARAVIEW_DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Run the OpenFOAM + ParaView CFD validation benchmark (planar Poiseuille flow)."""
    openfoam_status = detect_openfoam(
        blockmesh_executable,
        icofoam_executable,
        project_dir=project_dir,
        timeout_seconds=min(timeout_seconds, 15.0),
    )
    paraview_status = detect_paraview(
        pvpython_executable,
        timeout_seconds=min(paraview_timeout_seconds, 15.0),
    )
    missing = [
        st["code"] for st in (openfoam_status, paraview_status) if not st.get("ok")
    ]
    if missing:
        raise CadError(
            "PHASE5_CFD_TOOLS_MISSING",
            "OpenFOAM and ParaView are required for Phase 5 CFD benchmarks.",
            {
                "openfoam": openfoam_status,
                "paraview": paraview_status,
                "failures": missing,
            },
        )
    directory = prepare_output_dir(output_dir)
    poiseuille = run_cfd_poiseuille_benchmark(
        directory,
        blockmesh_executable=blockmesh_executable,
        icofoam_executable=icofoam_executable,
        project_dir=project_dir,
        pvpython_executable=pvpython_executable,
        timeout_seconds=timeout_seconds,
        paraview_timeout_seconds=paraview_timeout_seconds,
    )
    return {
        "ok": True,
        "code": "CFD_BENCHMARKS_PASSED",
        "message": "OpenFOAM CFD Poiseuille benchmark passed within tolerance and was verified with ParaView.",
        "output_dir": str(directory),
        "openfoam": openfoam_status,
        "paraview": paraview_status,
        "benchmarks": {
            "planar_poiseuille_flow": poiseuille.to_dict(),
        },
    }


def run_cfd_benchmarks_safe(
    output_dir: str | Path | None = None,
    *,
    blockmesh_executable: str | None = None,
    icofoam_executable: str | None = None,
    project_dir: str | Path | None = None,
    pvpython_executable: str | None = None,
    timeout_seconds: float = OPENFOAM_DEFAULT_TIMEOUT,
    paraview_timeout_seconds: float = PARAVIEW_DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Run run_cfd_benchmarks and return a JSON-serializable dict, catching CadError."""
    try:
        return run_cfd_benchmarks(
            output_dir,
            blockmesh_executable=blockmesh_executable,
            icofoam_executable=icofoam_executable,
            project_dir=project_dir,
            pvpython_executable=pvpython_executable,
            timeout_seconds=timeout_seconds,
            paraview_timeout_seconds=paraview_timeout_seconds,
        )
    except CadError as exc:
        return exc.to_dict()


def run_phase5_benchmarks(
    output_dir: str | Path | None = None,
    *,
    calculix_executable: str | None = None,
    blockmesh_executable: str | None = None,
    icofoam_executable: str | None = None,
    project_dir: str | Path | None = None,
    pvpython_executable: str | None = None,
    timeout_seconds: float = OPENFOAM_DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Run the complete Phase 5 FEA + CFD simulation validation benchmark suite."""
    directory = prepare_output_dir(output_dir)

    calculix_status = detect_calculix(
        calculix_executable, timeout_seconds=min(timeout_seconds, 15.0)
    )
    openfoam_status = detect_openfoam(
        blockmesh_executable,
        icofoam_executable,
        project_dir=project_dir,
        timeout_seconds=min(timeout_seconds, 15.0),
    )
    paraview_status = detect_paraview(
        pvpython_executable,
        timeout_seconds=min(timeout_seconds, 15.0),
    )
    missing = [
        st["code"]
        for st in (calculix_status, openfoam_status, paraview_status)
        if not st.get("ok")
    ]
    if missing:
        raise CadError(
            "PHASE5_TOOLS_MISSING",
            "Phase 5 benchmarks require CalculiX, OpenFOAM, and ParaView to be installed.",
            {
                "calculix": calculix_status,
                "openfoam": openfoam_status,
                "paraview": paraview_status,
                "failures": missing,
            },
        )

    tension = run_fea_tension_benchmark(
        directory, executable=calculix_executable, timeout_seconds=timeout_seconds
    )
    cantilever = run_fea_cantilever_benchmark(
        directory, executable=calculix_executable, timeout_seconds=timeout_seconds
    )
    poiseuille = run_cfd_poiseuille_benchmark(
        directory,
        blockmesh_executable=blockmesh_executable,
        icofoam_executable=icofoam_executable,
        project_dir=project_dir,
        pvpython_executable=pvpython_executable,
        timeout_seconds=timeout_seconds,
    )

    return {
        "ok": True,
        "code": "PHASE5_BENCHMARKS_PASSED",
        "message": (
            "All Phase 5 simulation benchmarks (uniaxial tension bar, cantilever beam, "
            "and 2D planar Poiseuille flow with ParaView verification) passed within tolerance."
        ),
        "output_dir": str(directory),
        "calculix": calculix_status,
        "openfoam": openfoam_status,
        "paraview": paraview_status,
        "benchmarks": {
            "uniaxial_tension_bar": tension.to_dict(),
            "cantilever_beam": cantilever.to_dict(),
            "planar_poiseuille_flow": poiseuille.to_dict(),
        },
    }


def run_phase5_benchmarks_safe(
    output_dir: str | Path | None = None,
    *,
    calculix_executable: str | None = None,
    blockmesh_executable: str | None = None,
    icofoam_executable: str | None = None,
    project_dir: str | Path | None = None,
    pvpython_executable: str | None = None,
    timeout_seconds: float = OPENFOAM_DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Run run_phase5_benchmarks and return a JSON-serializable dict, catching CadError."""
    try:
        return run_phase5_benchmarks(
            output_dir,
            calculix_executable=calculix_executable,
            blockmesh_executable=blockmesh_executable,
            icofoam_executable=icofoam_executable,
            project_dir=project_dir,
            pvpython_executable=pvpython_executable,
            timeout_seconds=timeout_seconds,
        )
    except CadError as exc:
        return exc.to_dict()
