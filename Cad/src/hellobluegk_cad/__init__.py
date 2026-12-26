"""Optional CadQuery helpers for HelloblueGK calibration geometry, mesh validation, FreeCAD interop, and Gmsh/CalculiX."""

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
from .phase3 import run_phase3_smoke
from .pipeline import run_calibration_cube
from .units import convert_length, convert_volume

__all__ = [
    "CadError",
    "CalculixRunResult",
    "FreeCadConversionResult",
    "GmshMeshResult",
    "MeshValidationResult",
    "convert_length",
    "convert_volume",
    "convert_with_freecad",
    "convert_with_freecad_safe",
    "detect_cadquery",
    "detect_calculix",
    "detect_freecad",
    "detect_gmsh",
    "generate_mesh",
    "generate_mesh_safe",
    "run_calculix",
    "run_calculix_safe",
    "run_calculix_smoke",
    "run_calibration_cube",
    "run_phase3_smoke",
    "validate_stl_mesh",
    "validate_stl_mesh_safe",
]
