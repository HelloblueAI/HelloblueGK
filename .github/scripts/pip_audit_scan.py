#!/usr/bin/env python3
"""pip-audit wrapper with explicit no-manifest handling for HelloblueGK."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

FIXTURE_EXCLUDE = ".github/scripts/fixtures"

# Test-only manifests live under fixtures and must not affect production audits.


def discover_manifests(root: Path) -> list[Path]:
    manifests: list[Path] = []
    for pattern in ("requirements*.txt", "pyproject.toml"):
        for path in root.rglob(pattern):
            if FIXTURE_EXCLUDE in path.as_posix():
                continue
            if "node_modules" in path.parts:
                continue
            manifests.append(path)
    return sorted(set(manifests), key=lambda p: p.as_posix())


def discover_standalone_scripts(root: Path) -> list[str]:
    scripts: list[str] = []
    for path in sorted(root.rglob("*.py")):
        if "Tests" in path.parts:
            continue
        if path.is_relative_to(root / ".github" / "scripts"):
            continue
        if "__pycache__" in path.parts:
            continue
        scripts.append(path.relative_to(root).as_posix())
    return scripts


def _extract_json_blob(stdout: str, stderr: str) -> str:
    for blob in (stdout, stderr):
        text = (blob or "").strip()
        if not text:
            continue
        if text.startswith("{"):
            return text
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("{"):
                return line
    return ""


def run_pip_audit(manifest: Path) -> tuple[str, list[dict]]:
    cmd = ["pip-audit", "-r", str(manifest), "--format", "json"]
    env = os.environ.copy()
    env.setdefault("TMPDIR", "/tmp")
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if proc.returncode not in (0, 1):
        raise RuntimeError(
            f"pip-audit error on {manifest}: {proc.stderr or proc.stdout}"
        )
    raw = _extract_json_blob(proc.stdout, proc.stderr)
    try:
        data = json.loads(raw or "[]")
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"pip-audit JSON parse failed for {manifest}: {exc}; output={raw[:500]!r}"
        ) from exc
    deps = data if isinstance(data, list) else (data.get("dependencies", []) or [])
    findings: list[dict] = []
    for dep in deps:
        for vuln in dep.get("vulns", []) or []:
            findings.append(
                {
                    "manifest": manifest.as_posix(),
                    "package": dep.get("name"),
                    "version": dep.get("version"),
                    "id": vuln.get("id"),
                    "fixVersions": vuln.get("fix_versions", []),
                }
            )
    if findings:
        return "vulnerable", findings
    return "clean", []


def build_report(root: Path) -> dict:
    manifests = discover_manifests(root)
    scripts = discover_standalone_scripts(root)
    if not manifests:
        return {
            "check": "pip-audit",
            "status": "pass",
            "result": "no_python_dependency_manifest",
            "message": (
                "No requirements*.txt or pyproject.toml found; pip-audit skipped. "
                "Standalone Python scripts are inventory-listed for transparency."
            ),
            "manifests": [],
            "findings": [],
            "standalonePythonScripts": scripts,
        }

    all_findings: list[dict] = []
    for manifest in manifests:
        _, findings = run_pip_audit(manifest)
        all_findings.extend(findings)

    return {
        "check": "pip-audit",
        "status": "fail" if all_findings else "pass",
        "manifests": [m.relative_to(root).as_posix() for m in manifests],
        "findings": all_findings,
        "standalonePythonScripts": scripts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--dry-run-discover",
        action="store_true",
        help="Only print discovered manifests (for unit tests)",
    )
    args = parser.parse_args(argv)
    root = args.repo.resolve()

    if args.dry_run_discover:
        print(json.dumps([str(p) for p in discover_manifests(root)]))
        return 0

    try:
        report = build_report(root)
    except RuntimeError as exc:
        report = {
            "check": "pip-audit",
            "status": "fail",
            "error": str(exc),
            "manifests": [],
            "findings": [],
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(str(exc), file=sys.stderr)
        return 1

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if report.get("result") == "no_python_dependency_manifest":
        print(report["message"])
        return 0
    if report["status"] == "fail":
        print(f"pip-audit: {len(report.get('findings', []))} vulnerability finding(s).", file=sys.stderr)
        return 1
    print("pip-audit: no vulnerabilities in Python manifests.")
    return 0


if __name__ == "__main__":
    sys.exit(main())