# Reproducible engineering environment

This guide is for an independent developer who wants to clone HelloblueGK, build
its engineering environment, rerun the standard checks and Phase 5 benchmarks,
and inspect the published evidence **without installing Gmsh, CalculiX,
OpenFOAM, ParaView, or Python packages on the workstation**.

The environment is the container image `Docker/Dockerfile.engineering`, based on
`ubuntu:24.04`. That is the same Ubuntu release used by
[`.github/workflows/cad-tests.yml`](../../.github/workflows/cad-tests.yml), and
it installs the same system packages and the same pinned `uv` (`0.13.8`).
Python dependencies come from the committed `uv.lock`
(`uv sync --frozen --extra cad`).

## What one run does

`scripts/reproduce-benchmarks.sh` runs, in order:

1. The CAD test suite (`Cad/tests`), failing if any test is skipped.
2. The GK Guardian test suite (`Guardian/tests`), failing if any test is skipped.
3. `phase5-benchmarks`, which writes `phase5-evidence.json`,
   `phase5-benchmark-report.md`, and the raw CalculiX (`.inp`, `.dat`) and
   OpenFOAM case artifacts.
4. `phase5-report --verify-dir`, which recomputes every SHA-256 digest in the
   evidence manifest.
5. `python3 -m gk_guardian verify` on the generated `phase5-evidence.json`.
   The Guardian reports are written to `guardian-audit/`, which is outside the
   `phase5/` artifacts directory.

The script does not modify solver code, the evidence bundle, or tracked files
in the checkout. It refuses an output directory inside the repository, except
the gitignored `repro-output/` and `benchmark-output/` directories.

## Prerequisites

- Git
- Docker (Docker Engine or Docker Desktop) with BuildKit enabled. BuildKit is
  the default in current Docker releases and is required for
  `Docker/Dockerfile.engineering.dockerignore`.

No other toolchain is required on the host.

## Clone, build, run

```bash
git clone https://github.com/HelloblueAI/HelloblueGK.git
cd HelloblueGK

docker build -f Docker/Dockerfile.engineering -t hellobluegk-engineering .

mkdir -p repro-output
docker run --rm -v "$PWD/repro-output:/output" hellobluegk-engineering
```

The image entrypoint is `scripts/reproduce-benchmarks.sh`. Results are written
to the mounted `/output` directory, which is `repro-output/` on the host.

GitHub Actions passes its own run metadata into the container, so a CI run of
this image can record `ci.run_url`. Do not set those variables for an ordinary
local run. A local run is not a CI run, and the evidence bundle leaves
`ci.run_url` null on purpose.

## Inspect the results

```text
repro-output/
  phase5/
    phase5-evidence.json
    phase5-benchmark-report.md
    fea_tension_bar/
    fea_cantilever_beam/
    cfd_poiseuille/
  guardian-audit/
    guardian-report.md
    guardian-report.json
    guardian-verdict.txt
    guardian-missing.txt
  logs/
  reproduction-summary.txt
```

- `phase5/phase5-evidence.json` is the Phase 5.1 bundle: git provenance, CI
  provenance, environment and solver versions, benchmark results, and the
  SHA-256 artifact manifest.
- `phase5/phase5-benchmark-report.md` is the public Markdown summary.
- `reproduction-summary.txt` records the test counts, the SHA-256 result, and
  the Guardian verdict.
- `guardian-audit/guardian-verdict.txt` records the Guardian CLI exit code and
  verdict. `guardian-missing.txt` lists Guardian findings in the failed and
  missing categories.

### Exit codes and the Guardian verdict

The script exits `0` when the test suites, the benchmarks, and the SHA-256
verification succeed and the Guardian report files were written. It exits `1`
if any of those steps fail, or if the output path is unsafe.

The Guardian verdict is separate from that exit code and is never upgraded:

| Guardian CLI exit | Verdict | Meaning |
|-------------------|---------|---------|
| `0` | `VERIFIED` | No failed checks and no missing evidence. |
| `2` | `INCOMPLETE_EVIDENCE` | Checks did not fail, but required provenance or evidence is missing. A local run outside GitHub Actions has a null `ci.run_url`, so exit `2` is expected for that reason. Other missing items are still listed and are not waived. |
| `1` | `FAILED` | Guardian found a failed check or a contradiction. |

On `main` at the time this environment was added, auditing a freshly generated
Phase 5.1 bundle with GK Guardian Phase 1 returns `FAILED` (exit `1`). The
manifest stores artifact paths as `relative_path`, while Guardian Phase 1 reads
`path`, so each manifest entry is reported as `CORRUPTED_ARTIFACT_ENTRY`.
Guardian also reports missing `velocity_profile_l2` fields for
`planar_poiseuille_flow`, and then reports the bundle's `ok: true` as
contradictory. The reproduction script prints those findings and records
`guardian_verdict=FAILED`. It does not rewrite the bundle to satisfy Guardian,
and it does not describe that result as verified.

SHA-256 verification by `phase5-report --verify-dir` is independent of that
Guardian verdict.

## Fetch and verify published CI evidence

Each `CAD Tests` run on GitHub Actions uploads the `phase5-benchmark-evidence`
artifact (retention 30 days). It contains the same Phase 5.1 JSON, Markdown
report, and raw solver artifacts.

With the GitHub CLI, from a clone:

```bash
# List recent CAD Tests runs and pick a run id.
gh run list --repo HelloblueAI/HelloblueGK --workflow "CAD Tests" --limit 5

# Download that run's evidence artifact into a directory outside the checkout.
mkdir -p /tmp/hellobluegk-published-evidence
gh run download <run-id> --repo HelloblueAI/HelloblueGK \
  --name phase5-benchmark-evidence \
  --dir /tmp/hellobluegk-published-evidence
```

Verify the SHA-256 manifest and audit the bundle. These commands are read-only
with respect to the downloaded files, as long as the Guardian report paths are
outside the artifact directory:

```bash
uv run --frozen --extra cad python -m hellobluegk_cad phase5-report \
  --evidence-json /tmp/hellobluegk-published-evidence/phase5-evidence.json \
  --verify-dir /tmp/hellobluegk-published-evidence

mkdir -p /tmp/hellobluegk-published-guardian
PYTHONPATH=Guardian/src python3 -m gk_guardian verify \
  /tmp/hellobluegk-published-evidence/phase5-evidence.json \
  --artifacts-dir /tmp/hellobluegk-published-evidence \
  --md-out /tmp/hellobluegk-published-guardian/guardian-report.md \
  --json-out /tmp/hellobluegk-published-guardian/guardian-report.json
```

`phase5-report` requires `--verify-dir`. It exits `0` only when the bundle
reports success and every manifest digest matches a regular file under that
directory. A missing `--verify-dir`, a hash mismatch, or a symlink artifact
fails the command. Guardian exit codes are the table above.

If a release later publishes the same bundle as a release asset, download that
asset and check it against the SHA-256 manifest published with it before
running the same two commands:

```bash
gh release download <tag> --repo HelloblueAI/HelloblueGK \
  --pattern 'phase5-benchmark-evidence*' \
  --dir /tmp/hellobluegk-published-evidence
sha256sum -c SHA256SUMS
```

No release asset is required for the container workflow above. The container
regenerates the evidence from source.

## Light clone and large-artifact policy

- Small text fixtures stay in git. For example,
  `Guardian/examples/cantilever_beam_phase5_ci.json` is a few kilobytes.
- Generated meshes, CalculiX results, CFD fields, and ParaView exports are not
  committed. `.gitignore` excludes `repro-output/`, `benchmark-output/`,
  `hellobluegk-repro-output/`, `Cad/output/`, and `*.msh`, `*.frd`, `*.vtu`,
  `*.vtp`, `*.foam`, `*.step`, `*.stp`, and `*.stl`.
- Published benchmark evidence is distributed as the GitHub Actions artifact
  `phase5-benchmark-evidence`, and may later be attached to a GitHub Release.
  It is not stored in git history.
- Git LFS is **not** enabled. No tracked file is a large simulation binary, and
  turning on LFS filters would change checkout behavior for ordinary clones and
  for `actions/checkout`. `.gitattributes` marks simulation binary extensions
  as `binary` only, so they are not treated as text if they are ever added.
  If a future large binary mesh must live in the repository, enable LFS only
  after checking `git ls-files` so existing tracked files are not rewritten.

A normal `git clone` therefore stays limited to source, documentation, and
small fixtures.

## What this reproduces, and what it does not

This environment reproduces:

- The CAD and GK Guardian unit tests, with skips treated as failures.
- The three Phase 5 analytical benchmarks: uniaxial tension bar, Timoshenko
  cantilever beam, and 2D planar Poiseuille flow.
- The Phase 5.1 evidence JSON, Markdown report, and SHA-256 manifest check.

It does not reproduce or certify:

- Full-engine 3D turbulent or compressible CFD.
- Coupled structural-thermal engine simulations.
- Physical hardware or test-stand measurements. The benchmarks are simulated
  analytical checks.
- A Guardian `VERIFIED` verdict, unless Guardian itself returns exit code `0`.
- Human engineering sign-off on boundary conditions, materials, or mesh
  adequacy.

Solver versions come from the Ubuntu 24.04 packages installed when the image is
built. They are recorded in the evidence bundle, and they can differ from a
later CI run if the distribution packages change.
