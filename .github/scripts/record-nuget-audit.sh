#!/usr/bin/env bash
# Run NuGet vulnerability audit and write machine-readable JSON for audit-summary.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
OUTPUT="${NUGET_AUDIT_OUTPUT:-$REPO_ROOT/audit-results/nuget-vulnerability.json}"
mkdir -p "$(dirname "$OUTPUT")"

set +e
SCAN_OUT="$("${SCRIPT_DIR}/fail-on-vulnerable-packages.sh" 2>&1)"
SCAN_RC=$?
set -e

python3 - "$SCAN_RC" "$OUTPUT" <<'PY'
import json, sys
rc = int(sys.argv[1])
out = sys.argv[2]
status = "pass" if rc == 0 else "fail"
report = {
    "check": "nuget-vulnerability",
    "status": status,
    "exitCode": rc,
    "message": "NuGet vulnerable-package gate (any severity fails).",
}
open(out, "w", encoding="utf-8").write(json.dumps(report, indent=2) + "\n")
PY

printf '%s\n' "$SCAN_OUT"
exit "$SCAN_RC"