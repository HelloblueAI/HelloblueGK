#!/usr/bin/env python3
"""pip-audit wrapper with explicit no-manifest handling for HelloblueGK."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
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



def _git_requirement(name: str, source: str) -> str | None:
    """Turn a uv.lock git source into a PEP 508 direct reference."""
    marker = 'git = "'
    start = source.find(marker)
    if start < 0:
        return None
    start += len(marker)
    end = source.find('"', start)
    if end < 0:
        return None
    spec = source[start:end]
    url, _, fragment = spec.partition("#")
    base, _, query = url.partition("?")
    rev = fragment
    if not rev and query.startswith("rev="):
        rev = query.split("=", 1)[1]
    if not base or not rev:
        return None
    return f"{name} @ git+{base}@{rev}"


def requirements_from_uv_lock(lock_path: Path) -> Path:
    """Write pinned name==version lines from a uv.lock file.

    pip-audit does not accept pyproject.toml as a requirements file, and this
    pip-audit release does not treat uv.lock as a lockfile. The lock is the
    resolved dependency set, so the audit reads those pins.
    """
    packages: list[str] = []
    current: dict[str, str] = {}

    def flush() -> None:
        name = current.get("name")
        version = current.get("version")
        source = current.get("source", "")
        if not name or not version:
            return
        # Local, editable, and virtual projects are not published distributions.
        if "registry" in source:
            packages.append(f"{name}=={version}")
            return
        # A git pin is the resolved source. Omitting it lets pip-audit resolve the
        # same package name from PyPI, which can reintroduce a vulnerable release.
        git_requirement = _git_requirement(name, source)
        if git_requirement:
            packages.append(git_requirement)

    for line in lock_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("[[package]]"):
            flush()
            current = {}
        elif line.startswith("name = ") and "name" not in current:
            current["name"] = line.split("=", 1)[1].strip().strip('"')
        elif line.startswith("version = ") and "version" not in current:
            current["version"] = line.split("=", 1)[1].strip().strip('"')
        elif line.startswith("source = ") and "source" not in current:
            current["source"] = line
    flush()
    if not packages:
        raise RuntimeError(f"uv.lock at {lock_path} contained no auditable packages")
    handle = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
    with handle:
        handle.write("\n".join(packages) + "\n")
    return Path(handle.name)


def audit_target(manifest: Path) -> Path:
    if manifest.name != "pyproject.toml":
        return manifest
    lock_path = manifest.with_name("uv.lock")
    if not lock_path.is_file():
        raise RuntimeError(
            f"{manifest} has no sibling uv.lock; refusing to audit pyproject.toml as a requirements file"
        )
    return requirements_from_uv_lock(lock_path)


def run_pip_audit(manifest: Path) -> tuple[str, list[dict]]:
    target = audit_target(manifest)
    cmd = ["pip-audit", "-r", str(target), "--format", "json", "--progress-spinner", "off"]
    env = os.environ.copy()
    env.setdefault("TMPDIR", "/tmp")
    # The workflow sets PIP_AUDIT_OUTPUT for this wrapper's report path.
    # pip-audit treats the same variable as its own --output destination, which
    # sends the JSON report to that file and leaves stdout empty.
    env["PIP_AUDIT_OUTPUT"] = "stdout"
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if proc.returncode not in (0, 1):
        raise RuntimeError(
            f"pip-audit error on {manifest}: {proc.stderr or proc.stdout}"
        )
    raw = _extract_json_blob(proc.stdout, proc.stderr)
    if not raw:
        raise RuntimeError(
            f"pip-audit produced no JSON for {manifest}: {proc.stderr or proc.stdout}"
        )
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"pip-audit JSON parse failed for {manifest}: {exc}; output={raw[:500]!r}"
        ) from exc
    deps = data if isinstance(data, list) else (data.get("dependencies", []) or [])
    if proc.returncode == 1 and not deps:
        raise RuntimeError(
            f"pip-audit exited 1 without a dependency report for {manifest}: {proc.stderr or proc.stdout}"
        )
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
    if proc.returncode == 1:
        raise RuntimeError(
            f"pip-audit exited 1 without vulnerability findings for {manifest}: {proc.stderr or proc.stdout}"
        )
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