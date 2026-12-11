#!/usr/bin/env bash
# OSV-Scanner for NuGet (restored project.assets.json) and Python manifests.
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

scan_args=()
while IFS= read -r -d '' assets; do
  scan_args+=(-L "$assets")
done < <(find "$REPO_ROOT" -path '*/obj/project.assets.json' -print0 2>/dev/null || true)

set +e
if ((${#scan_args[@]} > 0)); then
  osv-scanner scan source "${scan_args[@]}" -r "$REPO_ROOT" \
    --no-ignore \
    --format json \
    --output "$json_tmp" >/dev/null 2>&1
else
  osv-scanner scan source -r "$REPO_ROOT" \
    --no-ignore \
    --format json \
    --output "$json_tmp" >/dev/null 2>&1
fi
OSV_RC=$?
set -e

python3 - "$OSV_RC" "$OUTPUT" "$json_tmp" "${#scan_args[@]}" <<'PY'
import json, pathlib, sys
rc = int(sys.argv[1])
out = pathlib.Path(sys.argv[2])
raw_path = pathlib.Path(sys.argv[3])
lockfile_args = int(sys.argv[4])
raw = raw_path.read_text(encoding="utf-8", errors="replace") if raw_path.exists() else ""
report_error = None

vulns: list = []
status = "fail"
report_error = None

if not raw.strip():
    report_error = f"osv-scanner produced empty output (exit {rc})"
elif not raw.lstrip().startswith("{"):
    report_error = f"osv-scanner output is not JSON (exit {rc})"
else:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        report_error = f"osv-scanner JSON parse failed (exit {rc})"
    else:
        results = data.get("results", []) or []
        for r in results:
            for pkg in r.get("packages", []) or []:
                for v in pkg.get("vulnerabilities", []) or []:
                    vulns.append({
                        "package": pkg.get("package", {}).get("name"),
                        "ecosystem": pkg.get("package", {}).get("ecosystem"),
                        "id": v.get("id"),
                    })
        if rc not in (0, 1):
            report_error = f"osv-scanner exited {rc}"
        elif vulns:
            status = "fail"
        else:
            status = "pass"

report = {
    "check": "osv-scanner",
    "status": "fail" if report_error else status,
    "exitCode": rc,
    "vulnerabilityCount": len(vulns) if not report_error else 0,
    "findings": vulns if not report_error else [],
    "nugetLockfilesScanned": lockfile_args,
    "scopes": [
        "NuGet via obj/project.assets.json (-L, --no-ignore)",
        "Python requirements/pyproject when present (-r, --no-ignore)",
    ],
}
if report_error:
    report["error"] = report_error
out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
print(json.dumps(report, indent=2))
sys.exit(0 if status == "pass" else 1)
PY