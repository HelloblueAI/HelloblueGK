#!/usr/bin/env bash
# Parse Cobertura coverage and enforce overall floors for the security audit gate.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COVERAGE_FILE="${1:-}"
OUTPUT="${COVERAGE_OUTPUT:-$REPO_ROOT/audit-results/coverage-gate.json}"
FLOORS_FILE="${COVERAGE_FLOORS:-$REPO_ROOT/Certification/Artifacts/coverage-floors.json}"

if [[ -z "$COVERAGE_FILE" || ! -f "$COVERAGE_FILE" ]]; then
  echo "ERROR: coverage file required" >&2
  exit 1
fi

python3 - "$COVERAGE_FILE" "$FLOORS_FILE" "$OUTPUT" <<'PY'
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

cov_path, floors_path, out_path = map(Path, sys.argv[1:4])
floors = json.loads(floors_path.read_text(encoding="utf-8"))
overall = floors["overall"]
min_line = float(overall["minLineCoverage"])
min_branch = float(overall["minBranchCoverage"])
TOLERANCE = 0.005

CONDITION_COVERAGE_RE = re.compile(r"\((\d+)/(\d+)\)")


def parse_condition_coverage(value: str | None) -> tuple[int, int]:
    if not value or not value.strip():
        return (0, 0)
    match = CONDITION_COVERAGE_RE.search(value)
    if not match:
        return (0, 0)
    return int(match.group(1)), int(match.group(2))


def read_cobertura(path: Path) -> tuple[int, int, int, int]:
    """Return (total_lines, covered_lines, total_outcomes, covered_outcomes)."""
    lines_by_file: dict[str, dict[int, tuple[int, int, int]]] = {}

    root = ET.parse(path).getroot()
    for cls in root.iter("class"):
        file_name = (cls.get("filename") or "").replace("\\", "/")
        if not file_name.strip():
            continue
        by_number = lines_by_file.setdefault(file_name, {})
        for line in cls.iter("line"):
            num_s = line.get("number")
            if num_s is None:
                continue
            number = int(num_s)
            hits = int(line.get("hits") or 0)
            covered, total = parse_condition_coverage(line.get("condition-coverage"))
            if number in by_number:
                eh, ec, et = by_number[number]
                by_number[number] = (
                    max(eh, hits),
                    max(ec, covered),
                    max(et, total),
                )
            else:
                by_number[number] = (hits, covered, total)

    total_lines = covered_lines = total_outcomes = covered_outcomes = 0
    for by_number in lines_by_file.values():
        total_lines += len(by_number)
        covered_lines += sum(1 for hits, _, _ in by_number.values() if hits > 0)
        for _, covered, total in by_number.values():
            if total > 0:
                total_outcomes += total
                covered_outcomes += covered

    return total_lines, covered_lines, total_outcomes, covered_outcomes


total_lines, covered_lines, total_outcomes, covered_outcomes = read_cobertura(cov_path)
line_rate = 0.0 if total_lines == 0 else covered_lines / total_lines * 100.0
branch_rate = (
    None
    if total_outcomes == 0
    else covered_outcomes / total_outcomes * 100.0
)

status = "pass"
findings = []
if line_rate + TOLERANCE < min_line:
    status = "fail"
    findings.append(f"Line coverage {line_rate:.2f}% below floor {min_line:.2f}%")
if branch_rate is not None and branch_rate + TOLERANCE < min_branch:
    status = "fail"
    findings.append(f"Branch coverage {branch_rate:.2f}% below floor {min_branch:.2f}%")

report = {
    "check": "coverage-minimum",
    "status": status,
    "lineCoveragePercent": round(line_rate, 4),
    "branchCoveragePercent": round(branch_rate, 4) if branch_rate is not None else None,
    "minLineCoveragePercent": min_line,
    "minBranchCoveragePercent": min_branch,
    "coverageFile": str(cov_path),
    "deduplication": "CertificationGate ReadCobertura by line number per file",
    "findings": findings,
}
out_path.parent.mkdir(parents=True, exist_ok=True)
out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
print(json.dumps(report, indent=2))
sys.exit(1 if status == "fail" else 0)
PY