#!/usr/bin/env bash
# Run Gitleaks without the licensed gitleaks-action (SWE-157 secret hygiene).
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUTPUT="${GITLEAKS_OUTPUT:-$REPO_ROOT/audit-results/gitleaks.json}"
GITLEAKS_VERSION="${GITLEAKS_VERSION:-8.24.2}"
mkdir -p "$(dirname "$OUTPUT")"

if ! command -v gitleaks >/dev/null 2>&1; then
  tmp="$(mktemp -d)"
  curl -sSfL "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz" \
    | tar -xz -C "$tmp"
  sudo mv "$tmp/gitleaks" /usr/local/bin/gitleaks
  chmod +x /usr/local/bin/gitleaks
fi

cd "$REPO_ROOT"
report_tmp="$(mktemp)"
set +e
if [ -n "${GITLEAKS_LOG_OPTS:-}" ]; then
  gitleaks detect --source . --redact --no-banner --log-opts="$GITLEAKS_LOG_OPTS" \
    --report-format json --report-path "$report_tmp"
else
  gitleaks detect --source . --redact --no-banner \
    --report-format json --report-path "$report_tmp"
fi
rc=$?
set -e

python3 - "$rc" "$OUTPUT" "$report_tmp" <<'PY'
import json, pathlib, sys
rc = int(sys.argv[1])
out = pathlib.Path(sys.argv[2])
report_path = pathlib.Path(sys.argv[3])
findings = []
if report_path.exists() and report_path.stat().st_size:
    try:
        data = json.loads(report_path.read_text(encoding="utf-8"))
        findings = data if isinstance(data, list) else data.get("findings", [])
    except json.JSONDecodeError:
        findings = []
status = "fail" if findings or rc not in (0, 1) else "pass"
if rc == 1 and not findings:
    status = "fail"
report = {
    "check": "gitleaks",
    "status": status,
    "exitCode": rc,
    "findingCount": len(findings),
    "scanMode": "log-opts" if __import__("os").environ.get("GITLEAKS_LOG_OPTS") else "full-history",
    "findings": findings[:50],
}
out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
print(json.dumps(report, indent=2))
sys.exit(0 if status == "pass" else 1)
PY