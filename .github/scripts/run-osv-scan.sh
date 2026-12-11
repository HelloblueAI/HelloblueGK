#!/usr/bin/env bash
# OSV-Scanner for NuGet (project.assets.json via directory scan) and Python manifests.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUTPUT="${OSV_OUTPUT:-$REPO_ROOT/audit-results/osv-scanner.json}"
mkdir -p "$(dirname "$OUTPUT")"

if ! command -v osv-scanner >/dev/null 2>&1; then
  echo "ERROR: osv-scanner not installed" >&2
  python3 -c "import json,pathlib; pathlib.Path('$OUTPUT').write_text(json.dumps({'check':'osv-scanner','status':'fail','error':'osv-scanner missing'}, indent=2)+'\n')"
  exit 1
fi

json_tmp="$(mktemp)"
trap 'rm -f "$json_tmp"' EXIT

set +e
osv-scanner scan source -r "$REPO_ROOT" --format json --output "$json_tmp" >/dev/null 2>&1
OSV_RC=$?
set -e

python3 - "$OSV_RC" "$OUTPUT" "$json_tmp" <<'PY'
import json, pathlib, sys
rc = int(sys.argv[1])
out = pathlib.Path(sys.argv[2])
raw_path = pathlib.Path(sys.argv[3])
raw = raw_path.read_text(encoding="utf-8", errors="replace") if raw_path.exists() else ""
report_error = None
try:
    data = json.loads(raw) if raw.strip().startswith("{") else {"raw": raw[:4000]}
except json.JSONDecodeError:
    data = {"raw": raw[:4000]}
results = data.get("results", []) or []
vulns = []
for r in results:
    for pkg in r.get("packages", []) or []:
        for v in pkg.get("vulnerabilities", []) or []:
            vulns.append({
                "package": pkg.get("package", {}).get("name"),
                "ecosystem": pkg.get("package", {}).get("ecosystem"),
                "id": v.get("id"),
            })
if rc not in (0, 1) and not raw_path.exists():
    status = "fail"
    report_error = "osv-scanner execution failed (not found or not runnable)"
elif rc == 127:
    status = "fail"
    report_error = "osv-scanner exited 127"
elif vulns:
    status = "fail"
    report_error = None
else:
    status = "pass"
    report_error = None
report = {
    "check": "osv-scanner",
    "status": status,
    "exitCode": rc,
    "vulnerabilityCount": len(vulns),
    "findings": vulns,
    "scopes": ["NuGet project.assets via scan source", "Python requirements/pyproject when present"],
}
if report_error:
    report["error"] = report_error
out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
print(json.dumps(report, indent=2))
sys.exit(0 if status == "pass" else 1)
PY