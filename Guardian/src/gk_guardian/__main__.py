"""Command-line interface for GK Guardian Phase 1."""

from __future__ import annotations

import argparse
import sys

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
            "GK Guardian Phase 1 — Independent, read-only, offline verification "
            "and evidence auditing for engineering simulation and measurement reports."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    verify_parser = subparsers.add_parser(
        "verify",
        help="Independently verify a benchmark or evidence JSON report.",
    )
    verify_parser.add_argument(
        "report_json",
        help="Path to the JSON report to verify (read-only).",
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
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "verify":
        report = verify_report_file(
            args.report_json,
            artifacts_dir=args.artifacts_dir,
            policy_path=args.policy,
        )
        json_text = render_json_report(report)
        md_text = render_markdown_report(report)

        try:
            if args.json_out:
                check_output_path_safety(
                    args.json_out,
                    input_path=args.report_json,
                    artifacts_dir=args.artifacts_dir,
                    policy_path=args.policy,
                    other_output_path=args.md_out,
                    label="--json-out",
                )
            if args.md_out:
                check_output_path_safety(
                    args.md_out,
                    input_path=args.report_json,
                    artifacts_dir=args.artifacts_dir,
                    policy_path=args.policy,
                    other_output_path=args.json_out,
                    label="--md-out",
                )
            if args.json_out:
                write_report_output(
                    args.json_out,
                    json_text,
                    input_path=args.report_json,
                    artifacts_dir=args.artifacts_dir,
                    policy_path=args.policy,
                    other_output_path=args.md_out,
                    label="--json-out",
                )
            if args.md_out:
                write_report_output(
                    args.md_out,
                    md_text,
                    input_path=args.report_json,
                    artifacts_dir=args.artifacts_dir,
                    policy_path=args.policy,
                    other_output_path=args.json_out,
                    label="--md-out",
                )
        except UnsafeOutputPathError as exc:
            sys.stderr.write(f"gk-guardian: {exc}\n")
            return 1

        if args.format == "json":
            sys.stdout.write(json_text)
        else:
            sys.stdout.write(md_text)

        return _exit_code_for_verdict(report.verdict)

    parser.error(f"Unknown command: {args.command}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
