#!/usr/bin/env bash
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUTPUT="${SEMGREP_OUTPUT:-$REPO_ROOT/audit-results/semgrep.json}"
mkdir -p "$(dirname "$OUTPUT")"

cd "$REPO_ROOT"
if ! command -v semgrep >/dev/null 2>&1; then
  python3 -c "import json, pathlib; pathlib.Path('${OUTPUT}').parent.mkdir(parents=True, exist_ok=True); pathlib.Path('${OUTPUT}').write_text(json.dumps({'check':'semgrep','status':'fail','error':'semgrep not on PATH'}, indent=2)+'\n')"
  echo "ERROR: semgrep not on PATH" >&2
  exit 1
fi
set +e
semgrep scan \
  --config p/csharp \
  --config p/python \
  --config .github/semgrep \
  --exclude Tests \
  --exclude __pycache__ \
  --exclude .github/semgrep \
  --json --json-output=semgrep-full.json
rc=$?
set -e

python3 - "$rc" "$OUTPUT" <<'PY'
import json, pathlib, sys
rc = int(sys.argv[1])
out = pathlib.Path(sys.argv[2])
path = pathlib.Path("semgrep-full.json")
findings = []
gate_error = None
if rc not in (0, 1):
    gate_error = f"semgrep exited {rc}"
elif not path.exists():
    gate_error = "semgrep-full.json missing after semgrep run"
else:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        gate_error = f"semgrep-full.json invalid JSON: {exc}"
    else:
        errors = data.get("errors", []) or []
        fatal_errors = []
        for err in errors:
            level = str(err.get("level", "")).lower()
            # Warnings such as PartialParsing stay advisory. Missing level fails closed.
            if level in ("", "error", "fatal"):
                fatal_errors.append(err)
        if fatal_errors:
            gate_error = f"semgrep reported {len(fatal_errors)} analysis error(s)"
        findings = data.get("results", []) or []

def is_custom_rule(check_id: str) -> bool:
    return check_id.startswith("hellobluegk-") or ".github.semgrep." in check_id

hard_fail = [
    f
    for f in findings
    if is_custom_rule(str(f.get("check_id", "")))
    and str(f.get("extra", {}).get("severity", "")).upper() in ("ERROR", "HIGH")
]
community_errors = [
    f
    for f in findings
    if not is_custom_rule(str(f.get("check_id", "")))
    and str(f.get("extra", {}).get("severity", "")).upper() in ("ERROR", "HIGH")
]
if gate_error:
    status = "fail"
elif hard_fail:
    status = "fail"
else:
    status = "pass"
report = {
    "check": "semgrep",
    "status": status,
    "semgrepExitCode": rc,
    "customRuleFailCount": len(hard_fail),
    "communityAdvisoryCount": len(community_errors),
    "totalFindingCount": len(findings),
    "configs": ["p/csharp", "p/python", ".github/semgrep"],
    "hardFailFindings": [
        {
            "rule": f.get("check_id"),
            "path": f.get("path"),
            "line": f.get("start", {}).get("line"),
            "severity": f.get("extra", {}).get("severity"),
            "message": f.get("extra", {}).get("message"),
        }
        for f in hard_fail[:50]
    ],
    "advisoryFindings": [
        {
            "rule": f.get("check_id"),
            "path": f.get("path"),
            "line": f.get("start", {}).get("line"),
            "severity": f.get("extra", {}).get("severity"),
            "message": f.get("extra", {}).get("message"),
        }
        for f in community_errors[:50]
    ],
}
if gate_error:
    report["gateError"] = gate_error
out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
print(json.dumps(report, indent=2))
sys.exit(0 if status == "pass" else 1)
PY