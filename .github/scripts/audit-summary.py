#!/usr/bin/env python3
"""Consolidate per-job aerospace audit JSON into Markdown + summary JSON."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


CHECK_ORDER = [
    "nuget-vulnerability",
    "pip-audit",
    "osv-scanner",
    "dependency-pinning-license",
    "gitleaks",
    "semgrep",
    "cyclomatic-complexity",
    "banned-api",
    "coverage-minimum",
]


def load_reports(results_dir: Path) -> list[dict]:
    reports: list[dict] = []
    if not results_dir.exists():
        return reports
    for path in sorted(results_dir.glob("*.json")):
        if path.name == "semgrep-full.json":
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {"check": path.stem, "status": "fail", "error": "invalid JSON"}
        if not isinstance(data, dict) or "check" not in data or "status" not in data:
            continue
        reports.append(data)
    reports.sort(key=lambda r: CHECK_ORDER.index(r["check"]) if r["check"] in CHECK_ORDER else 999)
    return reports


def status_icon(status: str) -> str:
    return {"pass": "PASS", "fail": "FAIL", "skip": "SKIP"}.get(status, status.upper())


def render_markdown(reports: list[dict], job_results: dict[str, str]) -> str:
    lines = [
        "# Aerospace Security & Software Assurance Audit",
        "",
        "Standards: NPR 7150.2D, NASA-STD-8739.8B, JPL Power of Ten (adapted), SpaceX continuous verification.",
        "",
        "## Workflow job outcomes",
        "",
        "| Job | GitHub result |",
        "| --- | --- |",
    ]
    for job, result in sorted(job_results.items()):
        lines.append(f"| {job} | {result} |")

    lines.extend(["", "## Objective gate summary", ""])
    overall_fail = any(r.get("status") == "fail" for r in reports)
    for result in job_results.values():
        if result not in ("success", "skipped"):
            overall_fail = True
    for report in reports:
        st = report.get("status", "unknown")
        lines.append(f"### {report.get('check', 'unknown')} — **{status_icon(st)}**")
        if report.get("message"):
            lines.append(report["message"])
        if report.get("result") == "no_python_dependency_manifest":
            scripts = report.get("standalonePythonScripts") or []
            lines.append(
                f"_No Python dependency manifest; {len(scripts)} standalone `.py` script(s) inventoried._"
            )
            for script in scripts:
                lines.append(f"- `{script}`")
        for key in (
            "lineCoveragePercent",
            "branchCoveragePercent",
            "advisoryCount",
            "failCount",
            "matchCount",
            "communityAdvisoryCount",
            "customRuleFailCount",
        ):
            if key in report:
                lines.append(f"- `{key}`: {report[key]}")
        hard = report.get("hardFailFindings") or []
        advisory = report.get("advisoryFindings") or []
        findings = report.get("findings") or report.get("matches") or hard or advisory or []
        if hard or advisory:
            findings = hard + advisory
        if isinstance(findings, list) and findings:
            lines.append("")
            max_items = 40
            for item in findings[:max_items]:
                if isinstance(item, dict):
                    lines.append(f"- {json.dumps(item, sort_keys=True)}")
                else:
                    lines.append(f"- {item}")
            if len(findings) > max_items:
                lines.append(f"- … {len(findings) - max_items} more")
        lines.append("")

    lines.append(
        f"## Overall audit result: **{'FAIL' if overall_fail else 'PASS'}**"
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-dir", type=Path, required=True)
    parser.add_argument("--markdown-out", type=Path, required=True)
    parser.add_argument("--json-out", type=Path, required=True)
    parser.add_argument("--job-results-json", type=Path, default=None)
    parser.add_argument("--github-step-summary", type=Path, default=None)
    args = parser.parse_args(argv)

    job_results = {}
    if args.job_results_json and args.job_results_json.exists():
        job_results = json.loads(args.job_results_json.read_text(encoding="utf-8"))

    reports = load_reports(args.results_dir)
    any_fail = any(r.get("status") == "fail" for r in reports)
    for result in job_results.values():
        if result not in ("success", "skipped"):
            any_fail = True

    consolidated = {
        "overallStatus": "fail" if any_fail else "pass",
        "reports": reports,
        "jobResults": job_results,
    }

    md = render_markdown(reports, job_results)
    args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
    args.markdown_out.write_text(md, encoding="utf-8")
    args.json_out.write_text(json.dumps(consolidated, indent=2) + "\n", encoding="utf-8")

    if args.github_step_summary:
        args.github_step_summary.write_text(md, encoding="utf-8")

    print(md)
    return 1 if any_fail else 0


if __name__ == "__main__":
    sys.exit(main())