#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
OUTPUT="${PIP_AUDIT_OUTPUT:-${REPO_ROOT}/audit-results/pip-audit.json}"
exec python3 "${SCRIPT_DIR}/pip_audit_scan.py" --repo "${REPO_ROOT}" --output "${OUTPUT}"