"""Command-line interface for GK Guardian."""

from __future__ import annotations

import argparse
import sys

from .explanation_cli import (
    add_explanation_arguments,
    explanation_requested,
    validate_explanation_arguments,
    write_explanation_outputs,
)
from .models import VERDICT_FAILED, VERDICT_INCOMPLETE, VERDICT_VERIFIED
from .report import (
    UnsafeOutputPathError,
    check_output_path_safety,
    render_json_report,
    render_markdown_report,
    write_report_output,
)
from .verifier import verify_report_file


def _exit_code_for_verdict(verdict: str) -> int:
    if verdict == VERDICT_VERIFIED:
        return 0
    if verdict == VERDICT_INCOMPLETE:
        return 2
    if verdict == VERDICT_FAILED:
        return 1
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gk-guardian",
        description=(
            "GK Guardian — Independent, read-only, offline verification "
            "and evidence auditing for engineering simulation and measurement reports."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    verify_parser = subparsers.add_parser(
        "verify",
        help="Independently verify a benchmark or evidence JSON or CSV report.",
    )
    verify_parser.add_argument(
        "report_json",
        help="Path to the JSON report or .csv report to verify (read-only).",
    )
    verify_parser.add_argument(
        "--artifacts-dir",
        default=None,
        help="Optional local directory containing artifacts referenced in the manifest for SHA-256 verification.",
    )
    verify_parser.add_argument(
        "--policy",
        default=None,
        help="Optional path to a provider-neutral required-evidence policy JSON file (read-only).",
    )
    verify_parser.add_argument(
        "--metadata",
        default=None,
        help="Optional companion metadata/manifest JSON file for a CSV report (read-only).",
    )
    verify_parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Output format printed to stdout (default: markdown).",
    )
    verify_parser.add_argument(
        "--json-out",
        default=None,
        help="Optional output path to write the structured JSON verification report.",
    )
    verify_parser.add_argument(
        "--md-out",
        default=None,
        help="Optional output path to write the Markdown verification report.",
    )
    add_explanation_arguments(verify_parser)
    return parser


def _write_outputs(args: argparse.Namespace, json_text: str, md_text: str) -> None:
    outputs = [
        (args.json_out, json_text, args.md_out, "--json-out"),
        (args.md_out, md_text, args.json_out, "--md-out"),
    ]
    for output, _, other, label in outputs:
        if output:
            check_output_path_safety(
                output,
                input_path=args.report_json,
                artifacts_dir=args.artifacts_dir,
                policy_path=args.policy,
                other_output_path=other,
                label=label,
                metadata_path=args.metadata,
            )
    for output, text, other, label in outputs:
        if output:
            write_report_output(
                output,
                text,
                input_path=args.report_json,
                artifacts_dir=args.artifacts_dir,
                policy_path=args.policy,
                other_output_path=other,
                label=label,
                metadata_path=args.metadata,
            )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "verify":
        validate_explanation_arguments(parser, args)
        report = verify_report_file(
            args.report_json,
            artifacts_dir=args.artifacts_dir,
            policy_path=args.policy,
            metadata_path=args.metadata,
        )
        json_text = render_json_report(report)
        md_text = render_markdown_report(report)

        extra_stdout = ""
        grounded = True
        try:
            if explanation_requested(args):
                extra_stdout, grounded = write_explanation_outputs(args, report, json_text, md_text)
            else:
                _write_outputs(args, json_text, md_text)
        except UnsafeOutputPathError as exc:
            sys.stderr.write(f"gk-guardian: {exc}\n")
            return 1

        if args.format == "json":
            sys.stdout.write(json_text)
        else:
            sys.stdout.write(md_text)

        if extra_stdout:
            sys.stdout.write(extra_stdout)

        exit_code = _exit_code_for_verdict(report.verdict)
        if not grounded and exit_code == 0:
            return 1
        return exit_code

    parser.error(f"Unknown command: {args.command}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
