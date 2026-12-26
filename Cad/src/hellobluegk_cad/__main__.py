"""CLI for optional CadQuery detection, calibration, mesh validation, FreeCAD interop, Gmsh/CalculiX, and OpenFOAM/ParaView."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .calculix_solver import (
    DEFAULT_SOLVE_TIMEOUT_SECONDS,
    detect_calculix,
    run_calculix_safe,
    run_calculix_smoke_safe,
)
from .detect import detect_cadquery
from .errors import CadError
from .freecad_interop import (
    DEFAULT_CONVERT_TIMEOUT_SECONDS,
    DEFAULT_DETECT_TIMEOUT_SECONDS as DEFAULT_FREECAD_DETECT_TIMEOUT_SECONDS,
    convert_with_freecad_safe,
    detect_freecad,
)
from .gmsh_mesh import (
    DEFAULT_DETECT_TIMEOUT_SECONDS as DEFAULT_GMSH_DETECT_TIMEOUT_SECONDS,
    DEFAULT_MESH_TIMEOUT_SECONDS,
    detect_gmsh,
    generate_mesh_safe,
)
from .mesh_validation import (
    DEFAULT_BBOX_TOLERANCE_MM,
    DEFAULT_VOLUME_TOLERANCE_MM3,
    validate_stl_mesh_safe,
)
from .openfoam_cfd import (
    DEFAULT_DETECT_TIMEOUT_SECONDS as DEFAULT_OPENFOAM_DETECT_TIMEOUT_SECONDS,
    DEFAULT_SOLVE_TIMEOUT_SECONDS as DEFAULT_OPENFOAM_SOLVE_TIMEOUT_SECONDS,
    detect_openfoam,
    run_openfoam_smoke_safe,
)
from .paraview_viz import (
    DEFAULT_DETECT_TIMEOUT_SECONDS as DEFAULT_PARAVIEW_DETECT_TIMEOUT_SECONDS,
    DEFAULT_INSPECT_TIMEOUT_SECONDS as DEFAULT_PARAVIEW_INSPECT_TIMEOUT_SECONDS,
    detect_paraview,
    inspect_with_paraview_safe,
    run_paraview_smoke_safe,
)
from .phase3 import run_phase3_smoke_safe
from .phase4 import run_phase4_smoke_safe
from .phase5 import (
    run_cfd_benchmarks_safe,
    run_fea_benchmarks_safe,
    run_phase5_benchmarks_safe,
)
from .phase5_evidence import (
    audit_phase5_evidence,
    build_phase5_evidence_bundle,
    verify_artifact_manifest,
    write_phase5_evidence_outputs,
)
from .pipeline import run_calibration_cube_safe
from .units import convert_length, convert_volume


def _print(payload: dict) -> int:
    json.dump(payload, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0 if payload.get("ok") else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Optional CadQuery calibration, mesh validation, FreeCAD, Gmsh, "
            "CalculiX, OpenFOAM, and ParaView tools. Not a performance solver."
        )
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
        default=DEFAULT_FREECAD_DETECT_TIMEOUT_SECONDS,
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

    gmsh_detect = sub.add_parser(
        "gmsh-detect", help="Report whether the Gmsh mesh generator CLI is available."
    )
    gmsh_detect.add_argument("--executable", help="Optional explicit Gmsh CLI path.")
    gmsh_detect.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_GMSH_DETECT_TIMEOUT_SECONDS,
        help="Version check timeout in seconds.",
    )

    gmsh_mesh = sub.add_parser(
        "gmsh-mesh",
        help="Mesh a STEP, BREP, or STL file with Gmsh into .msh or CalculiX .inp.",
    )
    gmsh_mesh.add_argument("input_path", help="Input STEP (.step/.stp), BREP (.brep), or STL (.stl) path.")
    gmsh_mesh.add_argument("output_path", help="Output mesh path (.msh or .inp).")
    gmsh_mesh.add_argument(
        "--dim",
        type=int,
        choices=(2, 3),
        default=None,
        help="Mesh dimension: 2 surface or 3 volume. Default: 3 for STEP/BREP, 2 for STL.",
    )
    gmsh_mesh.add_argument("--clmax", type=float, default=None, help="Optional maximum element size.")
    gmsh_mesh.add_argument("--executable", help="Optional explicit Gmsh CLI path.")
    gmsh_mesh.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_MESH_TIMEOUT_SECONDS,
        help="Mesh generation timeout in seconds.",
    )

    ccx_detect = sub.add_parser(
        "calculix-detect", help="Report whether the CalculiX solver (ccx) is available."
    )
    ccx_detect.add_argument("--executable", help="Optional explicit CalculiX solver path.")
    ccx_detect.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_GMSH_DETECT_TIMEOUT_SECONDS,
        help="Version check timeout in seconds.",
    )

    ccx_solve = sub.add_parser(
        "calculix-solve", help="Run CalculiX on an .inp deck and check its outputs."
    )
    ccx_solve.add_argument("input_path", help="CalculiX input deck (.inp).")
    ccx_solve.add_argument("--output", help="Directory for the copied deck and solver outputs.")
    ccx_solve.add_argument("--executable", help="Optional explicit CalculiX solver path.")
    ccx_solve.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_SOLVE_TIMEOUT_SECONDS,
        help="Solver timeout in seconds.",
    )

    ccx_smoke = sub.add_parser(
        "calculix-smoke",
        help="Solve the built-in unit-cube CalculiX smoke deck and check displacements.",
    )
    ccx_smoke.add_argument("--output", help="Output directory for the smoke deck and results.")
    ccx_smoke.add_argument("--executable", help="Optional explicit CalculiX solver path.")
    ccx_smoke.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_SOLVE_TIMEOUT_SECONDS,
        help="Solver timeout in seconds.",
    )

    phase3 = sub.add_parser(
        "phase3-smoke",
        help="Detect Gmsh and CalculiX, mesh the calibration cube, and run the CalculiX smoke deck.",
    )
    phase3.add_argument("--output", help="Output directory for Phase 3 smoke artifacts.")

    of_detect = sub.add_parser(
        "openfoam-detect",
        help="Report whether OpenFOAM (blockMesh and icoFoam) is available.",
    )
    of_detect.add_argument("--blockmesh", help="Optional explicit blockMesh path.")
    of_detect.add_argument("--icofoam", help="Optional explicit icoFoam path.")
    of_detect.add_argument("--project-dir", help="Optional explicit WM_PROJECT_DIR path.")
    of_detect.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_OPENFOAM_DETECT_TIMEOUT_SECONDS,
        help="Version check timeout in seconds.",
    )

    of_smoke = sub.add_parser(
        "openfoam-smoke",
        help="Generate and solve the built-in minimal cavity case with blockMesh and icoFoam.",
    )
    of_smoke.add_argument("--output", help="Output directory for the OpenFOAM smoke case.")
    of_smoke.add_argument("--blockmesh", help="Optional explicit blockMesh path.")
    of_smoke.add_argument("--icofoam", help="Optional explicit icoFoam path.")
    of_smoke.add_argument("--project-dir", help="Optional explicit WM_PROJECT_DIR path.")
    of_smoke.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_OPENFOAM_SOLVE_TIMEOUT_SECONDS,
        help="Solver timeout in seconds.",
    )

    pv_detect = sub.add_parser(
        "paraview-detect",
        help="Report whether ParaView headless scripting (pvpython/pvbatch) is available.",
    )
    pv_detect.add_argument("--pvpython", help="Optional explicit pvpython/pvbatch path.")
    pv_detect.add_argument("--paraview", help="Optional explicit paraview GUI binary path.")
    pv_detect.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_PARAVIEW_DETECT_TIMEOUT_SECONDS,
        help="Version check timeout in seconds.",
    )

    pv_inspect = sub.add_parser(
        "paraview-inspect",
        help="Inspect an STL, OpenFOAM (.foam), or VTK dataset headlessly with ParaView.",
    )
    pv_inspect.add_argument("input_path", help="Dataset path (.stl, .foam, .vtk, .vtu, .vtp, or case dir).")
    pv_inspect.add_argument("--pvpython", help="Optional explicit pvpython/pvbatch path.")
    pv_inspect.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_PARAVIEW_INSPECT_TIMEOUT_SECONDS,
        help="Inspection timeout in seconds.",
    )

    pv_smoke = sub.add_parser(
        "paraview-smoke",
        help="Run a headless ParaView pipeline smoke check on a dataset or built-in Box source.",
    )
    pv_smoke.add_argument("--input", dest="input_path", help="Optional dataset path to inspect.")
    pv_smoke.add_argument("--pvpython", help="Optional explicit pvpython/pvbatch path.")
    pv_smoke.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_PARAVIEW_INSPECT_TIMEOUT_SECONDS,
        help="Smoke check timeout in seconds.",
    )

    phase4 = sub.add_parser(
        "phase4-smoke",
        help="Detect OpenFOAM and ParaView, solve the cavity smoke case, and inspect it headlessly.",
    )
    phase4.add_argument("--output", help="Output directory for Phase 4 smoke artifacts.")

    bench_fea = sub.add_parser(
        "benchmark-fea",
        help="Run CalculiX FEA validation benchmarks (uniaxial tension bar and cantilever beam).",
    )
    bench_fea.add_argument("--output", help="Output directory for FEA benchmark artifacts.")
    bench_fea.add_argument("--executable", help="Optional explicit ccx executable path.")
    bench_fea.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_SOLVE_TIMEOUT_SECONDS,
        help="Solver timeout in seconds.",
    )

    bench_cfd = sub.add_parser(
        "benchmark-cfd",
        help="Run OpenFOAM + ParaView CFD validation benchmark (2D planar Poiseuille flow).",
    )
    bench_cfd.add_argument("--output", help="Output directory for CFD benchmark artifacts.")
    bench_cfd.add_argument("--blockmesh", help="Optional explicit blockMesh path.")
    bench_cfd.add_argument("--icofoam", help="Optional explicit icoFoam path.")
    bench_cfd.add_argument("--project-dir", help="Optional explicit WM_PROJECT_DIR path.")
    bench_cfd.add_argument("--pvpython", help="Optional explicit pvpython/pvbatch path.")
    bench_cfd.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_OPENFOAM_SOLVE_TIMEOUT_SECONDS,
        help="Solver timeout in seconds.",
    )

    phase5 = sub.add_parser(
        "phase5-benchmarks",
        help="Run all Phase 5 FEA and CFD simulation validation benchmarks.",
    )
    phase5.add_argument("--output", help="Output directory for Phase 5 benchmark artifacts.")
    phase5.add_argument("--calculix", help="Optional explicit ccx executable path.")
    phase5.add_argument("--blockmesh", help="Optional explicit blockMesh path.")
    phase5.add_argument("--icofoam", help="Optional explicit icoFoam path.")
    phase5.add_argument("--project-dir", help="Optional explicit WM_PROJECT_DIR path.")
    phase5.add_argument("--pvpython", help="Optional explicit pvpython/pvbatch path.")
    phase5.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_OPENFOAM_SOLVE_TIMEOUT_SECONDS,
        help="Solver timeout in seconds.",
    )
    phase5.add_argument(
        "--evidence-json",
        help="Optional path to write the Phase 5.1 provenance and evidence JSON bundle.",
    )
    phase5.add_argument(
        "--report-md",
        help="Optional path to write the Phase 5.1 public Markdown benchmark report.",
    )
    phase5.add_argument(
        "--repo-root",
        help="Optional git repository root for provenance collection.",
    )

    phase5_report = sub.add_parser(
        "phase5-report",
        help="Audit an existing Phase 5.1 evidence JSON bundle and render its Markdown report.",
    )
    phase5_report.add_argument(
        "--evidence-json",
        required=True,
        help="Path to a Phase 5.1 evidence JSON bundle.",
    )
    phase5_report.add_argument(
        "--report-md",
        help="Optional path to write the rendered Markdown report.",
    )
    phase5_report.add_argument(
        "--verify-dir",
        help="Optional directory to verify artifact SHA-256 checksums against.",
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
    if args.command == "gmsh-detect":
        return _print(detect_gmsh(args.executable, timeout_seconds=args.timeout))
    if args.command == "gmsh-mesh":
        return _print(
            generate_mesh_safe(
                args.input_path,
                args.output_path,
                dimension=args.dim,
                mesh_size_max=args.clmax,
                executable=args.executable,
                timeout_seconds=args.timeout,
            )
        )
    if args.command == "calculix-detect":
        return _print(detect_calculix(args.executable, timeout_seconds=args.timeout))
    if args.command == "calculix-solve":
        return _print(
            run_calculix_safe(
                args.input_path,
                output_dir=args.output,
                executable=args.executable,
                timeout_seconds=args.timeout,
            )
        )
    if args.command == "calculix-smoke":
        return _print(
            run_calculix_smoke_safe(
                args.output,
                executable=args.executable,
                timeout_seconds=args.timeout,
            )
        )
    if args.command == "phase3-smoke":
        return _print(run_phase3_smoke_safe(args.output))
    if args.command == "openfoam-detect":
        return _print(
            detect_openfoam(
                args.blockmesh,
                args.icofoam,
                project_dir=args.project_dir,
                timeout_seconds=args.timeout,
            )
        )
    if args.command == "openfoam-smoke":
        return _print(
            run_openfoam_smoke_safe(
                args.output,
                blockmesh_executable=args.blockmesh,
                icofoam_executable=args.icofoam,
                project_dir=args.project_dir,
                timeout_seconds=args.timeout,
            )
        )
    if args.command == "paraview-detect":
        return _print(
            detect_paraview(
                args.pvpython,
                args.paraview,
                timeout_seconds=args.timeout,
            )
        )
    if args.command == "paraview-inspect":
        return _print(
            inspect_with_paraview_safe(
                args.input_path,
                pvpython_executable=args.pvpython,
                timeout_seconds=args.timeout,
            )
        )
    if args.command == "paraview-smoke":
        return _print(
            run_paraview_smoke_safe(
                args.input_path,
                pvpython_executable=args.pvpython,
                timeout_seconds=args.timeout,
            )
        )
    if args.command == "phase4-smoke":
        return _print(run_phase4_smoke_safe(args.output))
    if args.command == "benchmark-fea":
        return _print(
            run_fea_benchmarks_safe(
                args.output,
                executable=args.executable,
                timeout_seconds=args.timeout,
            )
        )
    if args.command == "benchmark-cfd":
        return _print(
            run_cfd_benchmarks_safe(
                args.output,
                blockmesh_executable=args.blockmesh,
                icofoam_executable=args.icofoam,
                project_dir=args.project_dir,
                pvpython_executable=args.pvpython,
                timeout_seconds=args.timeout,
            )
        )
    if args.command == "phase5-benchmarks":
        payload = run_phase5_benchmarks_safe(
            args.output,
            calculix_executable=args.calculix,
            blockmesh_executable=args.blockmesh,
            icofoam_executable=args.icofoam,
            project_dir=args.project_dir,
            pvpython_executable=args.pvpython,
            timeout_seconds=args.timeout,
        )
        if args.evidence_json or args.report_md:
            bundle = build_phase5_evidence_bundle(
                payload,
                output_dir=args.output or payload.get("output_dir"),
                repo_root=args.repo_root,
            )
            written = write_phase5_evidence_outputs(
                bundle,
                evidence_json_path=args.evidence_json,
                report_md_path=args.report_md,
            )
            payload = {
                **payload,
                "evidence_outputs": written,
                "evidence_audit": bundle["evidence_audit"],
                "artifact_count": len(bundle["artifacts"]),
            }
        return _print(payload)
    if args.command == "phase5-report":
        evidence_path = Path(args.evidence_json)
        if not evidence_path.is_file():
            return _print(
                CadError(
                    "EVIDENCE_FILE_NOT_FOUND",
                    f"Evidence JSON file not found: {evidence_path}",
                    {"path": str(evidence_path)},
                ).to_dict()
            )
        try:
            bundle = json.loads(evidence_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return _print(
                CadError(
                    "EVIDENCE_JSON_INVALID",
                    f"Failed to parse evidence JSON: {exc}",
                    {"path": str(evidence_path)},
                ).to_dict()
            )
        audit = audit_phase5_evidence(bundle)
        written = write_phase5_evidence_outputs(
            bundle,
            report_md_path=args.report_md,
        )
        verification = None
        if args.verify_dir:
            verification = verify_artifact_manifest(
                bundle.get("artifacts") or [],
                args.verify_dir,
            )
        overall_ok = bool(bundle.get("ok")) and (
            verification is None or bool(verification.get("ok"))
        )
        return _print(
            {
                "ok": overall_ok,
                "code": "PHASE5_REPORT_OK" if overall_ok else "PHASE5_REPORT_FAILED",
                "evidence_json": str(evidence_path),
                "evidence_outputs": written,
                "evidence_audit": audit,
                "artifact_verification": verification,
            }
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
