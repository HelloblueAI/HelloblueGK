"""Optional CadQuery helpers for HelloblueGK calibration geometry, mesh validation, FreeCAD interop, Gmsh/CalculiX, and OpenFOAM/ParaView."""

from .calculix_solver import (
    CalculixRunResult,
    detect_calculix,
    run_calculix,
    run_calculix_safe,
    run_calculix_smoke,
)
from .detect import detect_cadquery
from .errors import CadError
from .freecad_interop import (
    FreeCadConversionResult,
    convert_with_freecad,
    convert_with_freecad_safe,
    detect_freecad,
)
from .gmsh_mesh import GmshMeshResult, detect_gmsh, generate_mesh, generate_mesh_safe
from .mesh_validation import (
    MeshValidationResult,
    validate_stl_mesh,
    validate_stl_mesh_safe,
)
from .openfoam_cfd import (
    OpenFoamRunResult,
    detect_openfoam,
    run_openfoam_smoke,
    run_openfoam_smoke_safe,
)
from .paraview_viz import (
    ParaViewInspectResult,
    detect_paraview,
    inspect_with_paraview,
    inspect_with_paraview_safe,
    run_paraview_smoke,
    run_paraview_smoke_safe,
)
from .phase3 import run_phase3_smoke
from .phase4 import run_phase4_smoke, run_phase4_smoke_safe
from .phase5 import (
    BenchmarkResult,
    analytical_cantilever_beam,
    analytical_poiseuille_flow,
    analytical_tension_bar,
    run_cfd_benchmarks,
    run_cfd_benchmarks_safe,
    run_cfd_poiseuille_benchmark,
    run_fea_benchmarks,
    run_fea_benchmarks_safe,
    run_fea_cantilever_benchmark,
    run_fea_tension_benchmark,
    run_phase5_benchmarks,
    run_phase5_benchmarks_safe,
)
from .phase5_evidence import (
    EVIDENCE_SCHEMA_VERSION,
    audit_phase5_evidence,
    build_phase5_evidence_bundle,
    build_reproducibility_metadata,
    collect_benchmark_artifacts,
    collect_ci_provenance,
    collect_environment_provenance,
    collect_git_provenance,
    compute_file_sha256,
    render_phase5_markdown_report,
    verify_artifact_manifest,
    write_phase5_evidence_outputs,
)
from .pipeline import run_calibration_cube
from .units import convert_length, convert_volume

__all__ = [
    "BenchmarkResult",
    "EVIDENCE_SCHEMA_VERSION",
    "CadError",
    "CalculixRunResult",
    "FreeCadConversionResult",
    "GmshMeshResult",
    "MeshValidationResult",
    "OpenFoamRunResult",
    "ParaViewInspectResult",
    "analytical_cantilever_beam",
    "analytical_poiseuille_flow",
    "analytical_tension_bar",
    "audit_phase5_evidence",
    "build_phase5_evidence_bundle",
    "build_reproducibility_metadata",
    "collect_benchmark_artifacts",
    "collect_ci_provenance",
    "collect_environment_provenance",
    "collect_git_provenance",
    "compute_file_sha256",
    "convert_length",
    "convert_volume",
    "convert_with_freecad",
    "convert_with_freecad_safe",
    "detect_cadquery",
    "detect_calculix",
    "detect_freecad",
    "detect_gmsh",
    "detect_openfoam",
    "detect_paraview",
    "generate_mesh",
    "generate_mesh_safe",
    "inspect_with_paraview",
    "inspect_with_paraview_safe",
    "run_calculix",
    "run_calculix_safe",
    "run_calculix_smoke",
    "run_calibration_cube",
    "run_openfoam_smoke",
    "run_openfoam_smoke_safe",
    "run_paraview_smoke",
    "run_paraview_smoke_safe",
    "run_phase3_smoke",
    "run_phase4_smoke",
    "run_cfd_benchmarks",
    "run_cfd_benchmarks_safe",
    "run_cfd_poiseuille_benchmark",
    "run_fea_benchmarks",
    "run_fea_benchmarks_safe",
    "run_fea_cantilever_benchmark",
    "run_fea_tension_benchmark",
    "run_phase4_smoke_safe",
    "run_phase5_benchmarks",
    "render_phase5_markdown_report",
    "run_phase5_benchmarks_safe",
    "validate_stl_mesh",
    "validate_stl_mesh_safe",
    "verify_artifact_manifest",
    "write_phase5_evidence_outputs",
]
