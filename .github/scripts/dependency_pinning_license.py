#!/usr/bin/env python3
"""NuGet/GitHub Actions pinning and NuGet SPDX license assurance gate."""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

PACKAGE_REF_RE = re.compile(
    r'<PackageReference\s+Include="([^"]+)"\s+Version="([^"]*)"',
    re.IGNORECASE,
)
ACTION_USES_RE = re.compile(r"^\s*-?\s*uses:\s+(\S+)", re.MULTILINE)
SHA_PIN_RE = re.compile(r"@[0-9a-f]{40}$")
TAG_PIN_RE = re.compile(r"@[vV]?[0-9]+(?:\.[0-9]+)*$")
BRANCH_PIN_RE = re.compile(r"@(main|master|develop|HEAD)$", re.IGNORECASE)


def strip_outer_parens(expr: str) -> str:
    expr = expr.strip()
    while expr.startswith("(") and expr.endswith(")"):
        depth = 0
        balanced_wrap = True
        for index, char in enumerate(expr):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0 and index != len(expr) - 1:
                    balanced_wrap = False
                    break
        if not balanced_wrap or depth != 0:
            break
        expr = expr[1:-1].strip()
    return expr


def spdx_compliance(license_id: str, allowed: set[str], copyleft: set[str]) -> str:
    """
    Classify a SPDX license expression.
    Returns 'allow', 'copyleft' (report-only), or 'deny'.
    """
    expr = strip_outer_parens(license_id)
    if re.search(r"\s+OR\s+", expr, flags=re.IGNORECASE):
        outcomes = [
            spdx_compliance(part.strip(), allowed, copyleft)
            for part in re.split(r"\s+OR\s+", expr, flags=re.IGNORECASE)
        ]
        if "allow" in outcomes:
            return "allow"
        if outcomes and all(o == "copyleft" for o in outcomes):
            return "copyleft"
        return "deny"
    if re.search(r"\s+AND\s+", expr, flags=re.IGNORECASE):
        outcomes = [
            spdx_compliance(part.strip(), allowed, copyleft)
            for part in re.split(r"\s+AND\s+", expr, flags=re.IGNORECASE)
        ]
        if "deny" in outcomes:
            return "deny"
        if "copyleft" in outcomes:
            return "copyleft"
        return "allow"
    token = strip_outer_parens(expr)
    if token in allowed:
        return "allow"
    if token in copyleft:
        return "copyleft"
    return "deny"


def load_allowlist(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def find_csproj_files(repo: Path) -> list[Path]:
    return sorted(repo.rglob("*.csproj"), key=lambda p: p.as_posix())


def check_nuget_pinning(repo: Path) -> list[dict]:
    findings: list[dict] = []
    for csproj in find_csproj_files(repo):
        text = csproj.read_text(encoding="utf-8")
        for pkg, version in PACKAGE_REF_RE.findall(text):
            if not version or "*" in version:
                findings.append(
                    {
                        "severity": "fail",
                        "kind": "nuget-unpinned",
                        "file": csproj.relative_to(repo).as_posix(),
                        "package": pkg,
                        "version": version,
                        "message": "Floating or missing NuGet version",
                    }
                )
            elif version.startswith("[") and ",)" in version:
                findings.append(
                    {
                        "severity": "advisory",
                        "kind": "nuget-open-range",
                        "file": csproj.relative_to(repo).as_posix(),
                        "package": pkg,
                        "version": version,
                        "message": "Open upper-bound floating range",
                    }
                )
    return findings


def fetch_nuget_license(package: str, version: str) -> tuple[str, str | None]:
    """Return (kind, value).

    kind is ``spdx``, ``file``, or ``unavailable``. A failed download is
    unavailable, not a reviewed file license.
    """
    url = (
        f"https://api.nuget.org/v3-flatcontainer/{package.lower()}/"
        f"{version.lower()}/{package.lower()}.nuspec"
    )
    try:
        with urllib.request.urlopen(url, timeout=20) as resp:
            xml_bytes = resp.read()
    except urllib.error.URLError:
        return "unavailable", None
    root = ET.fromstring(xml_bytes)
    license_expression = None
    license_text = None
    license_type = None
    for elem in root.iter():
        tag = elem.tag.rsplit("}", 1)[-1]
        if tag == "licenseExpression" and elem.text:
            license_expression = elem.text.strip()
        elif tag == "license" and elem.text:
            license_text = elem.text.strip()
            license_type = (elem.attrib.get("type") or "").strip().lower()
    if license_expression:
        return "spdx", license_expression
    # A file license names a bundled file. The filename is not an SPDX identifier.
    if license_type == "file":
        return "file", None
    if license_text:
        return "spdx", license_text
    return "unavailable", None


def check_nuget_licenses(repo: Path, allowlist: dict) -> list[dict]:
    allowed = set(allowlist.get("allowedSpdx", []))
    copyleft = set(allowlist.get("copyleftReportOnly", []))
    findings: list[dict] = []
    seen: set[tuple[str, str]] = set()

    for csproj in find_csproj_files(repo):
        text = csproj.read_text(encoding="utf-8")
        for pkg, version in PACKAGE_REF_RE.findall(text):
            if not version or version == "*":
                continue
            # Strip floating range to lower bound for nuspec lookup
            ver = version.split(",")[0].strip("[]() ")
            key = (pkg.lower(), ver.lower())
            if key in seen:
                continue
            seen.add(key)
            reviewed = allowlist.get("reviewedFileLicenses", {}) or {}
            license_kind, license_id = fetch_nuget_license(pkg, ver)
            if license_kind == "file" and pkg in reviewed:
                findings.append(
                    {
                        "severity": "advisory",
                        "kind": "nuget-license-file-reviewed",
                        "package": pkg,
                        "version": ver,
                        "license": reviewed[pkg],
                        "message": "NuGet license is a bundled file, not an SPDX identifier",
                    }
                )
                continue
            if license_kind != "spdx" or not license_id:
                findings.append(
                    {
                        "severity": "fail" if allowlist.get("unknownLicenseFailsGate") else "advisory",
                        "kind": "nuget-license-unknown",
                        "package": pkg,
                        "version": ver,
                        "message": "License metadata unavailable from NuGet.org",
                    }
                )
                continue
            outcome = spdx_compliance(license_id, allowed, copyleft)
            if outcome == "allow":
                continue
            if outcome == "copyleft":
                findings.append(
                    {
                        "severity": "advisory",
                        "kind": "nuget-license-copyleft",
                        "package": pkg,
                        "version": ver,
                        "license": license_id,
                        "message": "Copyleft SPDX license requires legal review",
                    }
                )
                continue
            findings.append(
                {
                    "severity": "fail" if allowlist.get("unknownLicenseFailsGate") else "advisory",
                    "kind": "nuget-license-not-allowlisted",
                    "package": pkg,
                    "version": ver,
                    "license": license_id,
                    "message": "SPDX license not in allowlist",
                }
            )
    return findings


def check_actions_pinning(repo: Path) -> list[dict]:
    findings: list[dict] = []
    wf_dir = repo / ".github" / "workflows"
    if not wf_dir.exists():
        return findings
    for workflow in sorted(wf_dir.glob("*.yml")) + sorted(wf_dir.glob("*.yaml")):
        text = workflow.read_text(encoding="utf-8")
        for match in ACTION_USES_RE.finditer(text):
            uses = match.group(1).strip("'\"")
            if uses.startswith("./"):
                continue
            if SHA_PIN_RE.search(uses):
                continue
            if BRANCH_PIN_RE.search(uses):
                findings.append(
                    {
                        "severity": "fail",
                        "kind": "actions-branch-pin",
                        "file": workflow.relative_to(repo).as_posix(),
                        "uses": uses,
                        "message": "Workflow action pinned to mutable branch",
                    }
                )
            elif TAG_PIN_RE.search(uses):
                findings.append(
                    {
                        "severity": "advisory",
                        "kind": "actions-tag-pin",
                        "file": workflow.relative_to(repo).as_posix(),
                        "uses": uses,
                        "message": "Workflow action uses version tag; full SHA preferred for supply-chain pinning",
                    }
                )
            else:
                findings.append(
                    {
                        "severity": "advisory",
                        "kind": "actions-unpinned",
                        "file": workflow.relative_to(repo).as_posix(),
                        "uses": uses,
                        "message": "Workflow action not pinned to immutable SHA",
                    }
                )
    return findings


def build_report(repo: Path, allowlist_path: Path) -> dict:
    allowlist = load_allowlist(allowlist_path)
    findings = (
        check_nuget_pinning(repo)
        + check_nuget_licenses(repo, allowlist)
        + check_actions_pinning(repo)
    )
    fail_count = sum(1 for f in findings if f["severity"] == "fail")
    return {
        "check": "dependency-pinning-license",
        "status": "fail" if fail_count else "pass",
        "failCount": fail_count,
        "advisoryCount": sum(1 for f in findings if f["severity"] == "advisory"),
        "findings": findings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--allowlist", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--skip-license-fetch", action="store_true")
    args = parser.parse_args(argv)

    repo = args.repo.resolve()
    if args.skip_license_fetch:
        report = {
            "check": "dependency-pinning-license",
            "status": "pass",
            "findings": check_nuget_pinning(repo) + check_actions_pinning(repo),
        }
        report["failCount"] = sum(1 for f in report["findings"] if f["severity"] == "fail")
        report["advisoryCount"] = sum(1 for f in report["findings"] if f["severity"] == "advisory")
        if report["failCount"]:
            report["status"] = "fail"
    else:
        report = build_report(repo, args.allowlist)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 1 if report["status"] == "fail" else 0


if __name__ == "__main__":
    sys.exit(main())