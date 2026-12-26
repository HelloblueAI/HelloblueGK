"""CLI for optional CadQuery detection, calibration, mesh validation, and FreeCAD interop."""

from __future__ import annotations

import argparse
import json
import sys

from .detect import detect_cadquery
from .errors import CadError
from .freecad_interop import (
    DEFAULT_CONVERT_TIMEOUT_SECONDS,
    DEFAULT_DETECT_TIMEOUT_SECONDS,
    convert_with_freecad_safe,
    detect_freecad,
)
from .mesh_validation import (
    DEFAULT_BBOX_TOLERANCE_MM,
    DEFAULT_VOLUME_TOLERANCE_MM3,
    validate_stl_mesh_safe,
)
from .pipeline import run_calibration_cube_safe
from .units import convert_length, convert_volume


def _print(payload: dict) -> int:
    json.dump(payload, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0 if payload.get("ok") else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Optional CadQuery calibration, mesh validation, and FreeCAD tools. Not a performance solver."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("detect", help="Report whether CadQuery is importable.")

    calibrate = sub.add_parser("calibrate", help="Build, export, and check a 50 mm cube.")
    calibrate.add_argument("--output", help="Output directory for STEP and STL files.")
    calibrate.add_argument("--edge-mm", type=float, default=50.0)

    convert = sub.add_parser("convert", help="Convert a length or volume.")
    convert.add_argument("--kind", choices=("length", "volume"), required=True)
    convert.add_argument("--value", type=float, required=True)
    convert.add_argument("--source", required=True)
    convert.add_argument("--target", required=True)

    validate_mesh = sub.add_parser(
        "validate-mesh",
        help="Validate an STL mesh (binary or ASCII) for geometry and topology.",
    )
    validate_mesh.add_argument("stl_path", help="Path to the STL file to validate.")
    validate_mesh.add_argument(
        "--expected-bbox",
        type=float,
        nargs=3,
        metavar=("X_MM", "Y_MM", "Z_MM"),
        help="Expected bounding-box extents in mm.",
    )
    validate_mesh.add_argument(
        "--bbox-tolerance",
        type=float,
        default=DEFAULT_BBOX_TOLERANCE_MM,
        help="Bounding-box tolerance in mm.",
    )
    validate_mesh.add_argument(
        "--expected-volume",
        type=float,
        help="Expected signed volume in mm3.",
    )
    validate_mesh.add_argument(
        "--volume-tolerance",
        type=float,
        default=DEFAULT_VOLUME_TOLERANCE_MM3,
        help="Signed volume tolerance in mm3.",
    )

    fc_detect = sub.add_parser(
        "freecad-detect",
        help="Report whether a headless FreeCAD CLI binary is available.",
    )
    fc_detect.add_argument("--executable", help="Optional explicit FreeCAD CLI path.")
    fc_detect.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_DETECT_TIMEOUT_SECONDS,
        help="Version check timeout in seconds.",
    )

    fc_convert = sub.add_parser(
        "freecad-convert",
        help="Convert STEP, STL, or FCStd files via headless FreeCAD CLI.",
    )
    fc_convert.add_argument("input_path", help="Input STEP, STL, or FCStd path.")
    fc_convert.add_argument("output_path", help="Output STEP, STL, or FCStd path.")
    fc_convert.add_argument("--executable", help="Optional explicit FreeCAD CLI path.")
    fc_convert.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_CONVERT_TIMEOUT_SECONDS,
        help="Conversion timeout in seconds.",
    )

    args = parser.parse_args(argv)

    if args.command == "detect":
        return _print(detect_cadquery())
    if args.command == "calibrate":
        return _print(run_calibration_cube_safe(args.output, args.edge_mm))
    if args.command == "validate-mesh":
        expected_bbox = tuple(args.expected_bbox) if args.expected_bbox else None
        return _print(
            validate_stl_mesh_safe(
                args.stl_path,
                expected_bbox_mm=expected_bbox,
                bbox_tolerance_mm=args.bbox_tolerance,
                expected_volume_mm3=args.expected_volume,
                volume_tolerance_mm3=args.volume_tolerance,
            )
        )
    if args.command == "freecad-detect":
        return _print(detect_freecad(args.executable, timeout_seconds=args.timeout))
    if args.command == "freecad-convert":
        return _print(
            convert_with_freecad_safe(
                args.input_path,
                args.output_path,
                executable=args.executable,
                timeout_seconds=args.timeout,
            )
        )
    try:
        if args.kind == "length":
            converted = convert_length(args.value, args.source, args.target)
        else:
            converted = convert_volume(args.value, args.source, args.target)
    except CadError as exc:
        return _print(exc.to_dict())
    return _print(
        {
            "ok": True,
            "code": "CONVERSION_OK",
            "value": converted,
            "kind": args.kind,
            "source": args.source,
            "target": args.target,
        }
    )


if __name__ == "__main__":
    raise SystemExit(main())
