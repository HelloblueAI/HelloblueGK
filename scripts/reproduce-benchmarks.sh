#!/usr/bin/env bash
# One-command reproduction of the HelloblueGK engineering checks and evidence.
#
#   1. CAD test suite (fails on any skip)
#   2. GK Guardian test suite (fails on any skip)
#   3. Phase 5 benchmarks + Phase 5.1 evidence bundle (phase5-evidence.json,
#      phase5-benchmark-report.md, raw .inp/.dat/OpenFOAM artifacts)
#   4. SHA-256 manifest verification (phase5-report --verify-dir)
#   5. GK Guardian audit of phase5-evidence.json, written OUTSIDE the
#      artifacts directory
#
# Output directory: first argument, else $HELLOBLUEGK_REPRO_OUTPUT, else
# /tmp/hellobluegk-repro-output.
#
#   <output>/phase5/            benchmark artifacts and Phase 5.1 evidence
#   <output>/guardian-audit/    Guardian Markdown + JSON reports and verdict
#   <output>/logs/              test and command logs
#   <output>/reproduction-summary.txt
#
# Exit codes:
#   0  tests, benchmarks, and SHA-256 verification passed and the Guardian
#      report was written. The Guardian VERDICT is reported separately and is
#      not upgraded: read <output>/guardian-audit/guardian-verdict.txt.
#   1  a test suite, benchmark, SHA-256 verification, or Guardian execution
#      failed, or an output path was unsafe.
#
# The script never writes into the repository checkout and never modifies the
# evidence bundle or artifacts after they are generated.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
OUT_RAW="${1:-${HELLOBLUEGK_REPRO_OUTPUT:-/tmp/hellobluegk-repro-output}}"

fail() {
  echo "REPRO_FAILED: $*" >&2
  exit 1
}

command -v python3 >/dev/null 2>&1 || fail "python3 is required"
command -v realpath >/dev/null 2>&1 || fail "realpath (coreutils) is required"

OUT="$(realpath -m "${OUT_RAW}")"
REPO_REAL="$(realpath "${REPO_ROOT}")"

# Refuse to write results into the source checkout, so a reproduction run can
# never overwrite tracked source, fixtures, or evidence files.
case "${OUT}/" in
  "${REPO_REAL}/"*)
    case "${OUT}/" in
      "${REPO_REAL}/repro-output/"*|"${REPO_REAL}/benchmark-output/"*) ;;
      *)
        fail "output directory ${OUT} is inside the repository ${REPO_REAL}; use a directory outside the checkout, or the gitignored repro-output/ or benchmark-output/ directory"
        ;;
    esac
    ;;
esac
case "${REPO_REAL}/" in
  "${OUT}/"*) fail "output directory ${OUT} contains the repository; refusing to write there" ;;
esac

PHASE5_DIR="${OUT}/phase5"
GUARDIAN_DIR="${OUT}/guardian-audit"
LOG_DIR="${OUT}/logs"
EVIDENCE_JSON="${PHASE5_DIR}/phase5-evidence.json"
REPORT_MD="${PHASE5_DIR}/phase5-benchmark-report.md"
GUARDIAN_MD="${GUARDIAN_DIR}/guardian-report.md"
GUARDIAN_JSON="${GUARDIAN_DIR}/guardian-report.json"

# Guardian reports must not overlap the artifacts directory.
case "${GUARDIAN_DIR}/" in
  "${PHASE5_DIR}/"*) fail "Guardian output ${GUARDIAN_DIR} overlaps artifacts directory ${PHASE5_DIR}" ;;
esac

mkdir -p "${PHASE5_DIR}" "${GUARDIAN_DIR}" "${LOG_DIR}"

if command -v uv >/dev/null 2>&1 && [ -f "${REPO_ROOT}/uv.lock" ]; then
  CAD_PY=(uv run --frozen --extra cad python)
else
  CAD_PY=(python3)
fi

cd "${REPO_ROOT}"
export PYTHONPATH="${REPO_ROOT}/Cad/src:${REPO_ROOT}/Guardian/src${PYTHONPATH:+:${PYTHONPATH}}"
export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-offscreen}"

echo "== HelloblueGK reproducible engineering run =="
echo "repository: ${REPO_ROOT}"
echo "output:     ${OUT}"

run_suite() {
  local label="$1" start_dir="$2" log="$3"
  echo
  echo "== ${label} (fail on skip) =="
  set +e
  "${CAD_PY[@]}" - "${start_dir}" <<'PY' 2>&1 | tee "${log}"
import sys
import unittest

suite = unittest.defaultTestLoader.discover(sys.argv[1])
result = unittest.TextTestRunner(verbosity=2).run(suite)
print(
    f"ran={result.testsRun} failures={len(result.failures)} "
    f"errors={len(result.errors)} skipped={len(result.skipped)}"
)
if result.skipped:
    for test, reason in result.skipped:
        print(f"skipped: {test}: {reason}")
    sys.exit(f"{sys.argv[1]}: tests were skipped; the engineering environment is incomplete.")
if result.testsRun == 0 or not result.wasSuccessful():
    sys.exit(1)
PY
  local rc=${PIPESTATUS[0]}
  set -e
  [ "${rc}" -eq 0 ] || fail "${label} failed (exit ${rc}); see ${log}"
}

run_suite "CAD test suite" "Cad/tests" "${LOG_DIR}/cad-tests.log"
CAD_SUMMARY="$(grep -E '^ran=' "${LOG_DIR}/cad-tests.log" | tail -n 1)"

run_suite "GK Guardian test suite" "Guardian/tests" "${LOG_DIR}/guardian-tests.log"
GUARDIAN_SUMMARY="$(grep -E '^ran=' "${LOG_DIR}/guardian-tests.log" | tail -n 1)"

echo
echo "== Phase 5 benchmarks and Phase 5.1 evidence bundle =="
set +e
"${CAD_PY[@]}" -m hellobluegk_cad phase5-benchmarks \
  --output "${PHASE5_DIR}" \
  --evidence-json "${EVIDENCE_JSON}" \
  --report-md "${REPORT_MD}" \
  --repo-root "${REPO_ROOT}" > "${LOG_DIR}/phase5-benchmarks.json" 2> "${LOG_DIR}/phase5-benchmarks.stderr"
BENCH_RC=$?
set -e
[ "${BENCH_RC}" -eq 0 ] || { cat "${LOG_DIR}/phase5-benchmarks.stderr" >&2; fail "phase5-benchmarks exited ${BENCH_RC}"; }
[ -f "${EVIDENCE_JSON}" ] || fail "phase5-evidence.json was not written"
[ -f "${REPORT_MD}" ] || fail "phase5-benchmark-report.md was not written"
python3 - "${EVIDENCE_JSON}" <<'PY'
import json, sys
bundle = json.load(open(sys.argv[1], encoding="utf-8"))
audit = bundle.get("evidence_audit") or {}
print(f"benchmarks ok={bundle.get('ok')} code={bundle.get('code')}")
print(f"evidence_audit complete={audit.get('complete')} missing_evidence={audit.get('missing_evidence')}")
print(f"artifact manifest entries={len(bundle.get('artifacts') or [])}")
PY

echo
echo "== SHA-256 manifest verification =="
set +e
"${CAD_PY[@]}" -m hellobluegk_cad phase5-report \
  --evidence-json "${EVIDENCE_JSON}" \
  --verify-dir "${PHASE5_DIR}" > "${LOG_DIR}/phase5-report-verify.json"
VERIFY_RC=$?
set -e
SHA_SUMMARY="$(python3 - "${LOG_DIR}/phase5-report-verify.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
v = data.get("artifact_verification") or {}
print(
    f"ok={data.get('ok')} checked={v.get('checked_count')} verified={v.get('verified_count')} "
    f"missing={len(v.get('missing_files') or [])} mismatched={len(v.get('mismatched_files') or [])}"
)
PY
)"
echo "SHA-256 verification: ${SHA_SUMMARY}"
if [ "${VERIFY_RC}" -ne 0 ]; then
  cat "${LOG_DIR}/phase5-report-verify.json" >&2
  fail "SHA-256 verification failed (phase5-report exit ${VERIFY_RC})"
fi

echo
echo "== GK Guardian audit of phase5-evidence.json =="
set +e
python3 -m gk_guardian verify "${EVIDENCE_JSON}" \
  --artifacts-dir "${PHASE5_DIR}" \
  --json-out "${GUARDIAN_JSON}" \
  --md-out "${GUARDIAN_MD}" > "${LOG_DIR}/guardian-stdout.md" 2> "${LOG_DIR}/guardian-stderr.log"
GUARDIAN_RC=$?
set -e
if [ ! -s "${GUARDIAN_MD}" ] || [ ! -s "${GUARDIAN_JSON}" ]; then
  cat "${LOG_DIR}/guardian-stderr.log" >&2
  fail "GK Guardian did not write its report (exit ${GUARDIAN_RC})"
fi

GUARDIAN_VERDICT="$(python3 - "${GUARDIAN_JSON}" "${GUARDIAN_DIR}/guardian-missing.txt" <<'PY'
import json, sys
report = json.load(open(sys.argv[1], encoding="utf-8"))
lines = []
for key in ("failed", "missing"):
    for item in report.get(key) or []:
        lines.append(f"{key}: {item.get('code')} [{item.get('subject')}] {item.get('message')}")
open(sys.argv[2], "w", encoding="utf-8").write("\n".join(lines) + ("\n" if lines else ""))
print(report.get("verdict"))
PY
)"

{
  echo "guardian_cli_exit_code=${GUARDIAN_RC}"
  echo "guardian_verdict=${GUARDIAN_VERDICT}"
} > "${GUARDIAN_DIR}/guardian-verdict.txt"

echo "Guardian CLI exit code: ${GUARDIAN_RC}"
echo "Guardian verdict: ${GUARDIAN_VERDICT}"
if [ -s "${GUARDIAN_DIR}/guardian-missing.txt" ]; then
  echo "Guardian findings (failed / missing), reported as-is:"
  sed 's/^/  /' "${GUARDIAN_DIR}/guardian-missing.txt"
fi

case "${GUARDIAN_RC}" in
  0)
    echo "Guardian verdict VERIFIED: no failed checks and no missing evidence were found."
    ;;
  2)
    echo "Guardian verdict INCOMPLETE_EVIDENCE (exit 2). This is not a verified verdict."
    if [ "${GITHUB_ACTIONS:-}" = "true" ]; then
      echo "This run is inside GitHub Actions, so missing CI provenance is not expected by default."
    else
      echo "Outside GitHub Actions, ci.run_url and ci.run_id are null, so a local run is not a CI run."
    fi
    echo "Other missing items, if listed above, are real gaps and are not waived by this script."
    ;;
  1)
    echo "Guardian verdict FAILED (exit 1). The evidence bundle was NOT accepted by Guardian."
    echo "The reproduction steps above still report their own results; this verdict is not hidden or changed."
    ;;
  *)
    fail "GK Guardian exited with unexpected code ${GUARDIAN_RC}"
    ;;
esac

{
  echo "HelloblueGK reproduction summary"
  echo "generated_at_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "git_commit=$(git -C "${REPO_ROOT}" rev-parse HEAD 2>/dev/null || echo unavailable)"
  echo "cad_tests: ${CAD_SUMMARY}"
  echo "guardian_tests: ${GUARDIAN_SUMMARY}"
  echo "sha256_verification: ${SHA_SUMMARY}"
  echo "guardian_cli_exit_code=${GUARDIAN_RC}"
  echo "guardian_verdict=${GUARDIAN_VERDICT}"
  echo "evidence_json=${EVIDENCE_JSON}"
  echo "benchmark_report=${REPORT_MD}"
  echo "guardian_report_md=${GUARDIAN_MD}"
  echo "guardian_report_json=${GUARDIAN_JSON}"
} | tee "${OUT}/reproduction-summary.txt"

echo
echo "REPRO_STEPS_COMPLETED"
echo "Guardian verdict remains ${GUARDIAN_VERDICT}; see ${GUARDIAN_DIR}/guardian-verdict.txt"
exit 0
