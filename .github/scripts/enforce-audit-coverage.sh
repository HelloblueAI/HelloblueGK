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
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

cov_path, floors_path, out_path = map(Path, sys.argv[1:4])
floors = json.loads(floors_path.read_text(encoding="utf-8"))
overall = floors["overall"]
min_line = float(overall["minLineCoverage"])
min_branch = float(overall["minBranchCoverage"])

root = ET.parse(cov_path).getroot()
line_rate = float(root.attrib.get("line-rate", 0)) * 100.0
branch_rate = float(root.attrib.get("branch-rate", 0)) * 100.0

status = "pass"
findings = []
if line_rate + 1e-9 < min_line:
    status = "fail"
    findings.append(
        f"Line coverage {line_rate:.2f}% below floor {min_line:.2f}%"
    )
if branch_rate + 1e-9 < min_branch:
    status = "fail"
    findings.append(
        f"Branch coverage {branch_rate:.2f}% below floor {min_branch:.2f}%"
    )

report = {
    "check": "coverage-minimum",
    "status": status,
    "lineCoveragePercent": round(line_rate, 4),
    "branchCoveragePercent": round(branch_rate, 4),
    "minLineCoveragePercent": min_line,
    "minBranchCoveragePercent": min_branch,
    "coverageFile": str(cov_path),
    "findings": findings,
}
out_path.parent.mkdir(parents=True, exist_ok=True)
out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
print(json.dumps(report, indent=2))
sys.exit(1 if status == "fail" else 0)
PY