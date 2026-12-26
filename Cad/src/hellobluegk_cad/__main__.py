"""CLI for optional CadQuery detection and the 50 mm calibration cube."""

from __future__ import annotations

import argparse
import json
import sys

from .detect import detect_cadquery
from .errors import CadError
from .pipeline import run_calibration_cube_safe
from .units import convert_length, convert_volume


def _print(payload: dict) -> int:
    json.dump(payload, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0 if payload.get("ok") else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Optional CadQuery calibration tools. Not a performance solver."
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

    args = parser.parse_args(argv)

    if args.command == "detect":
        return _print(detect_cadquery())
    if args.command == "calibrate":
        return _print(run_calibration_cube_safe(args.output, args.edge_mm))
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
