"""Opt-in command-line support for Guardian explanations."""

from __future__ import annotations

import argparse
import sys
from typing import Any

from .explainer import (
    explain_verification_report,
    render_explanation_json,
    render_explanation_markdown,
    render_prompt_bundle_json,
)
from .models import GuardianReport
from .report import UnsafeOutputPathError, check_output_path_safety, write_report_output

_NEW_OUTPUTS = (
    ("explain_json", "--explain-json"),
    ("explain_markdown", "--explain-markdown"),
    ("prompt_bundle", "--prompt-bundle"),
)
_ALL_OUTPUTS = (
    ("json_out", "--json-out"),
    ("md_out", "--md-out"),
) + _NEW_OUTPUTS


def add_explanation_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--explain",
        action="store_true",
        help="Generate an optional evidence-grounded explanation using the offline deterministic explainer.",
    )
    parser.add_argument(
        "--explain-markdown",
        default=None,
        metavar="PATH",
        help="Optional output path for a Markdown evidence-grounded explanation.",
    )
    parser.add_argument(
        "--explain-json",
        default=None,
        metavar="PATH",
        help="Optional output path for a JSON evidence-grounded explanation.",
    )
    parser.add_argument(
        "--prompt-bundle",
        default=None,
        metavar="PATH",
        help="Optional output path for a provider-neutral JSON prompt bundle (no network calls).",
    )
    parser.add_argument(
        "--allow-external-ai",
        action="store_true",
        help=(
            "Explicitly authorize external AI transmission of the exported prompt bundle. "
            "Requires --prompt-bundle. Guardian itself makes no network calls."
        ),
    )
    parser.add_argument(
        "--redact-prompt-bundle",
        action="store_true",
        help="Remove engineering details from the exported prompt bundle. Requires --prompt-bundle.",
    )


def validate_explanation_arguments(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.prompt_bundle is None:
        for attr, flag in (
            ("allow_external_ai", "--allow-external-ai"),
            ("redact_prompt_bundle", "--redact-prompt-bundle"),
        ):
            if getattr(args, attr, False):
                parser.error(f"{flag} requires --prompt-bundle.")


def explanation_requested(args: argparse.Namespace) -> bool:
    return bool(args.explain) or any(
        getattr(args, attr) is not None for attr, _ in _NEW_OUTPUTS
    )


def _guard_kwargs(args: argparse.Namespace, label: str, other: str | None = None) -> dict[str, Any]:
    return {
        "input_path": args.report_json,
        "artifacts_dir": args.artifacts_dir,
        "policy_path": args.policy,
        "other_output_path": other,
        "label": label,
        "metadata_path": args.metadata,
    }


def _preflight(args: argparse.Namespace) -> None:
    outputs: list[tuple[str, str]] = []
    for attr, label in _ALL_OUTPUTS:
        path = getattr(args, attr)
        if path is None:
            continue
        if path == "":
            raise UnsafeOutputPathError(f"Refusing to write {label}: output path is empty.")
        outputs.append((path, label))
    for index, (path, label) in enumerate(outputs):
        check_output_path_safety(path, **_guard_kwargs(args, label))
        for other, _ in outputs[index + 1:]:
            try:
                check_output_path_safety(path, **_guard_kwargs(args, label, other))
            except UnsafeOutputPathError as exc:
                raise UnsafeOutputPathError(
                    f"Refusing to write {label} '{path}': output paths must be distinct."
                ) from exc


def write_explanation_outputs(
    args: argparse.Namespace,
    report: GuardianReport,
    json_text: str,
    md_text: str,
) -> tuple[str, bool]:
    """Preflight and write all outputs; return additional stdout text and grounding status."""
    _preflight(args)
    rendered: dict[str, str] = {"json_out": json_text, "md_out": md_text}
    grounded = True
    extra_stdout = ""
    needs_explanation = (
        args.explain
        or args.explain_json is not None
        or args.explain_markdown is not None
    )
    if needs_explanation:
        result = explain_verification_report(report)
        grounded = result.status == "GROUNDED"
        rendered["explain_json"] = render_explanation_json(result)
        rendered["explain_markdown"] = render_explanation_markdown(result)
        if args.explain and args.explain_json is None and args.explain_markdown is None:
            if args.format == "json":
                sys.stderr.write(rendered["explain_json"])
            else:
                extra_stdout = "\n" + rendered["explain_markdown"]
    if args.prompt_bundle is not None:
        rendered["prompt_bundle"] = render_prompt_bundle_json(
            report,
            allow_external_ai=getattr(args, "allow_external_ai", False),
            redact=getattr(args, "redact_prompt_bundle", False),
        )

    for attr, label in _ALL_OUTPUTS:
        path = getattr(args, attr)
        if path is not None:
            write_report_output(path, rendered[attr], **_guard_kwargs(args, label))
    return extra_stdout, grounded
