#!/usr/bin/env bash
# OSV-Scanner for NuGet (deps.json from restored assets) and Python manifests.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUTPUT="${OSV_OUTPUT:-$REPO_ROOT/audit-results/osv-scanner.json}"
mkdir -p "$(dirname "$OUTPUT")"

if ! command -v osv-scanner >/dev/null 2>&1; then
  echo "ERROR: osv-scanner not installed" >&2
  OSV_OUTPUT="$OUTPUT" python3 - <<'PY'
import json, os, pathlib
out = pathlib.Path(os.environ["OSV_OUTPUT"])
out.write_text(
    json.dumps(
        {"check": "osv-scanner", "status": "fail", "error": "osv-scanner missing"},
        indent=2,
    )
    + "\n",
    encoding="utf-8",
)
PY
  exit 1
fi

dotnet_build_artifacts() {
  # Tests pull a large ASP.NET host graph that OSV flags separately from `dotnet list package --vulnerable`.
  local projects=(
    HelloblueGK.csproj
    WebAPI/HelloblueGK.WebAPI.csproj
    Tools/CertificationGate/CertificationGate.csproj
    PlasticityDemo/PlasticityDemo.csproj
  )
  for project in "${projects[@]}"; do
    if [[ -f "$REPO_ROOT/$project" ]]; then
      dotnet build "$REPO_ROOT/$project" --no-restore -c Release -v minimal --nologo
    fi
  done
}

json_tmp="$(mktemp)"
trap 'rm -f "$json_tmp"' EXIT

if ! dotnet_build_artifacts; then
  OSV_OUTPUT="$OUTPUT" python3 - <<'PY'
import json, os, pathlib
out = pathlib.Path(os.environ["OSV_OUTPUT"])
out.write_text(
    json.dumps(
        {
            "check": "osv-scanner",
            "status": "fail",
            "error": "dotnet build failed before OSV scan",
        },
        indent=2,
    )
    + "\n",
    encoding="utf-8",
)
PY
  exit 1
fi

lockfile_count="$(find "$REPO_ROOT" -path "*/obj/project.assets.json" 2>/dev/null | wc -l | tr -d " ")"

set +e
osv-scanner scan source -r "$REPO_ROOT" \
  --no-ignore \
  --format json \
  --output "$json_tmp" >/dev/null 2>&1
OSV_RC=$?
set -e

python3 - "$OSV_RC" "$OUTPUT" "$json_tmp" "$lockfile_count" <<'PY'
import json, pathlib, sys
rc = int(sys.argv[1])
out = pathlib.Path(sys.argv[2])
raw_path = pathlib.Path(sys.argv[3])
lockfile_count = int(sys.argv[4])
raw = raw_path.read_text(encoding="utf-8", errors="replace") if raw_path.exists() else ""
report_error = None

vulns: list = []
status = "fail"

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

final_status = "fail" if report_error else status
report = {
    "check": "osv-scanner",
    "status": final_status,
    "exitCode": rc,
    "vulnerabilityCount": len(vulns) if not report_error else 0,
    "findings": vulns if not report_error else [],
    "nugetAssetsFilesRestored": lockfile_count,
    "scopes": [
        "NuGet deps.json produced from restored obj/project.assets.json (Release build)",
        "Python requirements/pyproject when present (-r, --no-ignore)",
    ],
}
if report_error:
    report["error"] = report_error
out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
print(json.dumps(report, indent=2))
sys.exit(0 if final_status == "pass" else 1)
PY