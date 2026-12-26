#!/usr/bin/env bash
# Tests for aerospace audit helper scripts (positive, negative, failure paths).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
FIXTURES="${SCRIPT_DIR}/fixtures"
TMP="$(mktemp -d)"
passed=0
failed=0

pass() { echo "PASS: $1"; passed=$((passed + 1)); }
fail() { echo "FAIL: $1" >&2; failed=$((failed + 1)); }

assert_rc() {
  local name="$1" expected="$2"
  shift 2
  set +e
  local out
  out="$("$@" 2>&1)"
  local rc=$?
  set -e
  if [[ "$rc" -eq "$expected" ]]; then
    pass "$name (exit $rc)"
  else
    fail "$name expected $expected got $rc: $out"
  fi
  LAST_OUT="$out"
}

cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT

echo "=== pip-audit: no-manifest repo (transparent pass) ==="
NO_MANIFEST_DIR="$TMP/no-manifest"
mkdir -p "$NO_MANIFEST_DIR/Scripts"
printf 'print("ok")\n' >"$NO_MANIFEST_DIR/Scripts/demo.py"
out="$TMP/pip-no-manifest.json"
assert_rc "pip-audit no manifest" 0 \
  python3 "$SCRIPT_DIR/pip_audit_scan.py" --repo "$NO_MANIFEST_DIR" --output "$out"
if grep -q 'no_python_dependency_manifest' "$out"; then
  pass "pip-audit no manifest report shape"
else
  fail "pip-audit no manifest report shape"
fi

echo "=== pip-audit: discovers ephemeral requirements manifest ==="
manifest_dir="$TMP/with-manifest"
mkdir -p "$manifest_dir"
printf '%s\n' 'urllib3==1.26.2' >"$manifest_dir/requirements-ci.txt"
discovered="$(python3 "$SCRIPT_DIR/pip_audit_scan.py" --repo "$manifest_dir" --output "$out" --dry-run-discover)"
if [[ "$discovered" == *"requirements-ci.txt"* ]]; then
  pass "pip-audit discovers requirements"
else
  fail "pip-audit discovers requirements ($discovered)"
fi

if command -v pip-audit >/dev/null 2>&1; then
  assert_rc "pip-audit vulnerable requirements fails" 1 \
    env TMPDIR=/tmp python3 "$SCRIPT_DIR/pip_audit_scan.py" --repo "$manifest_dir" --output "$out"
  if grep -q 'findings' "$out" && grep -q 'id' "$out"; then
    pass "pip-audit vulnerable findings emitted"
  else
    fail "pip-audit vulnerable findings emitted"
  fi
  : >"$manifest_dir/requirements-ci.txt"
  assert_rc "pip-audit clean requirements pass" 0 \
    env TMPDIR=/tmp python3 "$SCRIPT_DIR/pip_audit_scan.py" --repo "$manifest_dir" --output "$out"
else
  echo "SKIP pip-audit integration (pip-audit not installed)"
fi

echo "=== pip-audit: pyproject is not a requirements file ==="
pyproject_dir="$TMP/with-pyproject"
mkdir -p "$pyproject_dir"
printf '%s\n' '[project]' 'name = "demo"' 'version = "0.1.0"' >"$pyproject_dir/pyproject.toml"
assert_rc "pip-audit pyproject without lock fails closed" 1 \
  python3 "$SCRIPT_DIR/pip_audit_scan.py" --repo "$pyproject_dir" --output "$out"

echo "=== pip-audit: workflow output path must not steal scanner JSON ==="
if command -v pip-audit >/dev/null 2>&1; then
  stolen="$TMP/stolen-pip-audit.json"
  printf '%s\n' 'urllib3==1.26.2' >"$manifest_dir/requirements-ci.txt"
  assert_rc "pip-audit still parses JSON when PIP_AUDIT_OUTPUT is set" 1 \
    env TMPDIR=/tmp PIP_AUDIT_OUTPUT="$stolen" \
    python3 "$SCRIPT_DIR/pip_audit_scan.py" --repo "$manifest_dir" --output "$out"
  if grep -q 'findings' "$out" && grep -q 'id' "$out"; then
    pass "pip-audit report survives PIP_AUDIT_OUTPUT collision"
  else
    fail "pip-audit report survives PIP_AUDIT_OUTPUT collision"
  fi
else
  echo "SKIP pip-audit output collision (pip-audit not installed)"
fi

echo "=== pip-audit: scanner error is not a clean report ==="
fake_pip_dir="$TMP/fake-pip-audit"
mkdir -p "$fake_pip_dir"
printf '%s\n' '#!/usr/bin/env bash' 'echo "resolution failed" >&2' 'exit 1' >"$fake_pip_dir/pip-audit"
chmod +x "$fake_pip_dir/pip-audit"
assert_rc "pip-audit exit 1 without JSON fails" 1 \
  env PATH="$fake_pip_dir:$PATH" python3 "$SCRIPT_DIR/pip_audit_scan.py" --repo "$manifest_dir" --output "$out"

echo "=== pip-audit: uv.lock skips non-registry packages ==="
python3 - <<'PY' "$SCRIPT_DIR/pip_audit_scan.py" "$TMP"
import importlib.util
import sys
from pathlib import Path

script = Path(sys.argv[1])
lock = Path(sys.argv[2]) / "uv.lock"
lock.write_text(
    '[[package]]\nname = "local-app"\nversion = "0.1.0"\nsource = { editable = "." }\n\n'
    '[[package]]\nname = "cadquery"\nversion = "2.8.0"\nsource = { registry = "https://pypi.org/simple" }\n',
    encoding="utf-8",
)
spec = importlib.util.spec_from_file_location("pip_audit_scan", script)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
reqs = mod.requirements_from_uv_lock(lock).read_text(encoding="utf-8")
assert "cadquery==2.8.0" in reqs
assert "local-app" not in reqs
print("uv.lock filter ok")
PY
pass "uv.lock skips editable local packages"


echo "=== pip-audit: uv.lock keeps git pins as direct references ==="
python3 - <<'PY' "$SCRIPT_DIR/pip_audit_scan.py" "$TMP"
import importlib.util
import sys
from pathlib import Path

script = Path(sys.argv[1])
lock = Path(sys.argv[2]) / "uv-git.lock"
lock.write_text(
    '[[package]]\nname = "local-app"\nversion = "0.1.0"\nsource = { editable = "." }\n\n'
    '[[package]]\nname = "matplotlib"\nversion = "3.11.2"\nsource = { registry = "https://pypi.org/simple" }\n\n'
    '[[package]]\nname = "pillow"\nversion = "13.1.0.dev0"\n'
    'source = { git = "https://github.com/python-pillow/Pillow.git?rev=f1d7ae17507a9131ee5f7599dd045a6ef4d40e08#f1d7ae17507a9131ee5f7599dd045a6ef4d40e08" }\n',
    encoding="utf-8",
)
spec = importlib.util.spec_from_file_location("pip_audit_scan", script)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
reqs = mod.requirements_from_uv_lock(lock).read_text(encoding="utf-8")
assert "matplotlib==3.11.2" in reqs
assert "local-app" not in reqs
assert "pillow @ git+https://github.com/python-pillow/Pillow.git@f1d7ae17507a9131ee5f7599dd045a6ef4d40e08" in reqs
assert "pillow==13.1.0.dev0" not in reqs
assert mod._git_requirement("pillow", 'source = { editable = "." }') is None
print("uv.lock git pin ok")
PY
pass "uv.lock keeps git pins so pip-audit does not re-resolve PyPI"

echo "=== banned-api audit fixtures ==="
assert_rc "banned-api clean temp repo" 0 \
  python3 "$SCRIPT_DIR/banned-api-audit.py" --repo "$NO_MANIFEST_DIR" --output "$TMP/banned.json"
bad_dir="$TMP/bad-repo/Scripts"
mkdir -p "$bad_dir"
printf 'eval("1")\n' >"$bad_dir/evil.py"
assert_rc "banned-api detects eval" 1 \
  python3 "$SCRIPT_DIR/banned-api-audit.py" --repo "$TMP/bad-repo" --output "$TMP/banned-bad.json"

echo "=== cyclomatic complexity smoke ==="
assert_rc "cyclomatic audit runs" 0 \
  python3 "$SCRIPT_DIR/cyclomatic-audit.py" --repo "$REPO_ROOT" \
  --advisory-threshold 999 --fail-threshold 9999 --output "$TMP/cyclo.json"

echo "=== coverage gate parser ==="
if [[ -f "$REPO_ROOT/TestResults-audit"/*/coverage.cobertura.xml ]]; then
  cov_file="$(find "$REPO_ROOT/TestResults-audit" -name 'coverage.cobertura.xml' | head -1)"
elif cov_file="$(find "$REPO_ROOT/TestResults" -name 'coverage.cobertura.xml' 2>/dev/null | head -1)"; then
  :
else
  cov_file=""
fi
if [[ -n "${cov_file:-}" ]]; then
  chmod +x "$SCRIPT_DIR/enforce-audit-coverage.sh"
  assert_rc "coverage gate parses cobertura" 0 \
    env COVERAGE_OUTPUT="$TMP/coverage.json" \
    "$SCRIPT_DIR/enforce-audit-coverage.sh" "$cov_file"
else
  echo "SKIP coverage gate (no cobertura report present)"
fi

echo "=== dependency pinning (offline license skip) ==="
assert_rc "dependency pinning script" 0 \
  python3 "$SCRIPT_DIR/dependency_pinning_license.py" \
  --repo "$REPO_ROOT" \
  --allowlist "$REPO_ROOT/.github/audit/nuget-license-allowlist.json" \
  --output "$TMP/deps.json" \
  --skip-license-fetch

echo "=== audit-summary consolidator ==="
mkdir -p "$TMP/results"
cp "$FIXTURES/audit-summary-pass.json" "$TMP/results/pip-audit.json"
python3 "$SCRIPT_DIR/audit-summary.py" \
  --results-dir "$TMP/results" \
  --markdown-out "$TMP/summary.md" \
  --json-out "$TMP/summary.json" \
  --job-results-json "$FIXTURES/job-results-pass.json"
if grep -Fq 'Overall audit result: **PASS**' "$TMP/summary.md"; then
  pass "audit-summary markdown pass"
else
  fail "audit-summary markdown pass"
fi
set +e
python3 "$SCRIPT_DIR/audit-summary.py" \
  --results-dir "$TMP/results" \
  --markdown-out "$TMP/summary-fail.md" \
  --json-out "$TMP/summary-fail.json" \
  --job-results-json "$FIXTURES/job-results-fail.json" >/dev/null
summary_fail_rc=$?
set -e
if [[ "$summary_fail_rc" -ne 1 ]]; then
  fail "audit-summary exits non-zero when a workflow job failed (got $summary_fail_rc)"
fi
if grep -Fq 'Overall audit result: **FAIL**' "$TMP/summary-fail.md"; then
  pass "audit-summary markdown reflects failed job"
else
  fail "audit-summary markdown reflects failed job"
fi

echo "=== SPDX compound license parsing ==="
python3 - <<'PY' "$SCRIPT_DIR"
import importlib.util
import sys
from pathlib import Path

script = Path(sys.argv[1]) / "dependency_pinning_license.py"
spec = importlib.util.spec_from_file_location("dpl", script)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
allowed = {"MIT", "Apache-2.0"}
copyleft = {"GPL-3.0-only"}
assert mod.spdx_compliance("(MIT OR GPL-3.0-only)", allowed, copyleft) == "allow"
assert mod.spdx_compliance("MIT AND Apache-2.0", allowed, copyleft) == "allow"
assert mod.spdx_compliance("GPL-3.0-only", allowed, copyleft) == "copyleft"
print("spdx ok")
PY
pass "SPDX OR/AND/parens"

echo "=== NuGet floating versions and list-item action pins ==="
python3 - <<'PY' "$SCRIPT_DIR"
import importlib.util
import sys
from pathlib import Path

script = Path(sys.argv[1]) / "dependency_pinning_license.py"
spec = importlib.util.spec_from_file_location("dpl", script)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
assert mod.ACTION_USES_RE.search("      - uses: actions/checkout@main")
print("pinning helpers ok")
PY
pass "action pin regex matches list-item uses"

echo "=== C# operator complexity counting ==="
python3 - <<'PY' "$SCRIPT_DIR/cyclomatic-audit.py"
import runpy
import sys
ns = runpy.run_path(sys.argv[1])
body = "if (a && b || c) { return x ? y : z; }"
assert ns["csharp_complexity"](body) >= 4
print("cyclo ok")
PY
pass "csharp_complexity counts && || ?"

echo "=== OSV fail-closed on scanner failure ==="
fake_osv_dir="$TMP/fake-osv"
mkdir -p "$fake_osv_dir"
printf '%s\n' '#!/usr/bin/env bash' 'exit 3' >"$fake_osv_dir/osv-scanner"
chmod +x "$fake_osv_dir/osv-scanner"
chmod +x "$SCRIPT_DIR/run-osv-scan.sh"
assert_rc "osv scanner hard failure" 1 \
  env PATH="$fake_osv_dir:$PATH" OSV_OUTPUT="$TMP/osv-fail.json" REPO_ROOT="$REPO_ROOT" \
  "$SCRIPT_DIR/run-osv-scan.sh"
if grep -q '"status": "fail"' "$TMP/osv-fail.json"; then
  pass "osv report marks fail on scanner error"
else
  fail "osv report marks fail on scanner error"
fi

echo
echo "Results: $passed passed, $failed failed"
if [[ "$failed" -ne 0 ]]; then
  exit 1
fi
echo "All aerospace audit script tests passed."