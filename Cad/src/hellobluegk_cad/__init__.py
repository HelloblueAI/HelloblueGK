"""Optional CadQuery helpers for HelloblueGK calibration geometry, mesh validation, and FreeCAD interop."""

from .detect import detect_cadquery
from .errors import CadError
from .freecad_interop import (
    FreeCadConversionResult,
    convert_with_freecad,
    convert_with_freecad_safe,
    detect_freecad,
)
from .mesh_validation import (
    MeshValidationResult,
    validate_stl_mesh,
    validate_stl_mesh_safe,
)
from .pipeline import run_calibration_cube
from .units import convert_length, convert_volume

__all__ = [
    "CadError",
    "FreeCadConversionResult",
    "MeshValidationResult",
    "convert_length",
    "convert_volume",
    "convert_with_freecad",
    "convert_with_freecad_safe",
    "detect_cadquery",
    "detect_freecad",
    "run_calibration_cube",
    "validate_stl_mesh",
    "validate_stl_mesh_safe",
]
