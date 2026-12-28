# GK Guardian

**GK Guardian** is an independent, read-only, offline-capable verification and evidence auditing module for engineering simulation and measurement reports.

Guardian does **not** run simulations, modify simulation engines, invent missing evidence, or blindly trust an upstream report's `ok: true` flag.

## Reusable Components Inspected on `main`

Before implementing Guardian Phase 1, we inspected `main` (`572866c`):

- `Cad/src/hellobluegk_cad/phase5_evidence.py` defines the Phase 5.1 `schema_version: "1.0.0"` evidence bundle format (`git`, `ci`, `environment`, `benchmarks`, `artifacts` with SHA-256 digests, and `evidence_audit`) plus a public Markdown summary renderer.
- `Cad/src/hellobluegk_cad/phase5.py` emits raw single-benchmark JSON records (such as `fea_cantilever_beam`) containing `measured`, `analytical`, `relative_error`, `tolerance`, `ok`, and `details`.
- Because `phase5_evidence.py` lives inside the simulation package and self-reports upstream `ok` flags without independently recomputing errors or checking contradictions, **GK Guardian** is built as a strictly isolated, provider-neutral module under `Guardian/` with **zero imports from `hellobluegk_cad`** and **zero external runtime dependencies** (pure Python 3.12+ standard library).
- Guardian's provider-neutral adapters (`gk_guardian.adapters`) accept generic JSON reports, raw single-benchmark outputs (like the real Phase 5 cantilever beam CI JSON), and Phase 5.1 multi-benchmark evidence bundles.

## What Guardian Phase 1 Checks

1. **Independent Error & Pass/Fail Verification:** Recomputes `|measured - analytical| / |analytical|`, verifies against `tolerance`, checks `details.violations`, validates internal mathematical decompositions when present (e.g., `euler_bernoulli_deflection_mm + shear_deflection_mm == analytical.tip_deflection_mm`), and flags any contradiction against `ok: true` or `ok: false`.
2. **Missing Evidence, Inconsistent Values & Units:** Detects missing `measured` / `analytical` / `tolerance` fields, NaN/Inf/non-numeric corruption, missing or conflicting physical units, and corrupted mesh/runtime metadata.
3. **Simulated vs. Physical Measurement Distinction:** Classifies reports as `simulated`, `physical_measurement`, `hybrid`, or `unknown`, flags missing explicit `evidence_type` declarations, catches contradictions (such as a solver report claiming to be a physical measurement), and reminds reviewers that simulated results are **not** physical hardware measurements.
4. **Evidence Provenance & Artifact Integrity:** Audits 40-character git commit SHA, CI run URL, timezone-aware ISO-8601 timestamp, host execution environment, solver/version metadata, SHA-256 artifact manifests (with local byte-level verification and path-traversal protection when `--artifacts-dir` is supplied), and unavailable ephemeral runner paths (e.g. `/home/runner/work/_temp/...`).
5. **Structured Human-Readable Reporting:** Produces JSON and Markdown reports with dedicated **What Passed**, **What Failed**, **What Is Missing**, **What Requires Human Review**, and **Documented Limitations** sections.

## First Demonstration: Phase 5 Cantilever Beam JSON

The checked-in demonstration fixture `Guardian/examples/cantilever_beam_phase5_ci.json` is the verbatim `fea_cantilever_beam` JSON emitted by `CAD Tests` on `main` (commit `e462b5a`, CI run [`#51993897695`](https://github.com/HelloblueAI/HelloblueGK/actions/runs/51993897695)).

Run Guardian on the demo fixture:

```bash
PYTHONPATH=Guardian/src python3 -m gk_guardian verify \
  Guardian/examples/cantilever_beam_phase5_ci.json
```

See the generated report in [`Guardian/examples/cantilever_beam_guardian_report.md`](examples/cantilever_beam_guardian_report.md):

- **Guardian Verdict:** `INCOMPLETE_EVIDENCE` (CLI exit code `2`)
- **Passed (4):** Independent error recomputation (`0.7231% <= 5.0000%` tolerance), Timoshenko `euler_bernoulli + shear` decomposition consistency, consistency with `ok: true`, and solver version (`calculix 2.21`).
- **Failed (0):** No contradictions or corrupted values.
- **Missing (8):** Explicit `evidence_type`, 40-char git `commit_sha`, `ci.run_url`, ISO-8601 UTC `timestamp`, host environment (`os`, `machine`, `python_version`), artifact SHA-256 manifest, and two unavailable ephemeral CI temp paths (`inp_path`, `dat_path`).
- **Human Review (3):** Simulated result is not a physical hardware measurement; no explicit required-evidence policy supplied; engineering domain sign-off required.

## CLI Usage & Exit Codes

```bash
PYTHONPATH=Guardian/src python3 -m gk_guardian verify <report.json|report.csv> \
  [--metadata <metadata.json>] \
  [--artifacts-dir <dir>] \
  [--policy <policy.json>] \
  [--format markdown|json] \
  [--json-out <path>] \
  [--md-out <path>]
```

| Exit Code | Verdict | Meaning |
| --- | --- | --- |
| `0` | `VERIFIED_REQUIRES_HUMAN_REVIEW` | All independent numerical, provenance, and artifact checks passed; human engineering review is still required. |
| `2` | `INCOMPLETE_EVIDENCE` | Checked math passed with zero failures, but required provenance, units, or source artifacts are missing. |
| `1` | `FAILED` | Corrupted input, math/tolerance failure, hash mismatch, or contradiction against claimed `ok`. |

## Phase 1.1 Hardening

- **Malformed entries are reported:** Non-object or empty entries inside a `benchmarks` object or list, a `benchmarks` value that is neither an object nor a list, and malformed `artifacts` containers or entries produce `FAILED` findings (`MALFORMED_BENCHMARK_ENTRY`, `MALFORMED_BENCHMARKS_CONTAINER`, `MALFORMED_ARTIFACT_ENTRY`, `MALFORMED_ARTIFACTS_CONTAINER`) instead of being silently skipped.
- **Referenced source files are always cross-checked:** When an artifact manifest is present, every source referenced by each benchmark (`details.inp_path`, `dat_path`, `foam_file`, `case_dir`, `mesh_path`, `result_path`, `source_artifacts`) must map to a manifest entry for the same file. Matching uses normalized paths or identical resolved files, never basename similarity. A referenced source that is unaccounted for, ephemeral, missing, or unverified yields `INCOMPLETE_EVIDENCE`; a tampered or traversal reference yields `FAILED`. Other valid artifacts cannot hide it.
- **Outputs never overwrite inputs or evidence:** `--json-out` and `--md-out` are refused (exit code `1`, nothing written) when they resolve to the input report (including through symlinks or relative paths), to the `--policy` file, to a referenced source/evidence file (including specification files named by `traceability.spec_artifact` or related specification fields, even without an artifact manifest or `--artifacts-dir`), to any path inside `--artifacts-dir`, or to the same path as each other. Both outputs are checked before either is written.
- **Explicit, configurable required-evidence policy (`--policy`):** Provider-neutral JSON policies can declare `required_evidence_types`, `required_provenance_fields`, `required_benchmarks`, `required_metrics`, `required_artifact_roles`, `required_artifact_paths`, and `require_complete_directory_coverage`. When required evidence and its reference are both omitted from a report, Guardian detects the omission (`MISSING_REQUIRED_*`). Unrecognized policy keys, custom `requirements` entries, unknown provenance fields, or unknown evidence types are never silently ignored or marked passed (`UNVERIFIED_POLICY_REQUIREMENT`, blocking `VERIFIED_REQUIRES_HUMAN_REVIEW`). When no policy is supplied, Guardian emits a `NO_REQUIRED_EVIDENCE_POLICY` human-review notice.
- **Strict whole-directory completeness:** A single verified file inside a referenced directory never establishes that the entire directory is complete. When `--artifacts-dir` is supplied, Guardian walks the referenced directory and requires it to be non-empty, free of escaping symlinks, and 100% covered by SHA-256 verified manifest entries (`INCOMPLETE_DIRECTORY_COVERAGE`, `EMPTY_SOURCE_DIRECTORY`). Without `--artifacts-dir`, directory completeness remains unverified (`UNVERIFIED_DIRECTORY_CONTENTS`).

## Security and Input Integrity

Guardian reads only regular input files and rejects FIFOs, directories, sockets, and device files. JSON reports, policies, and CSV metadata must not contain duplicate keys. Malformed input produces a structured failure report.

| Input | Default limit |
| --- | --- |
| JSON or CSV report | 8 MiB |
| Policy file | 2 MiB |
| CSV metadata file | 2 MiB |
| JSON structure | 64 nesting levels; 200,000 values |
| CSV structure | 5,000 data rows; 32 columns; 16,384 characters per field |
| Report contents | 5,000 benchmarks; 5,000 metrics; 5,000 artifact manifest entries |
| Artifacts | 256 MiB per file; 1 GiB total hashed per verification |
| Directory scan | 10,000 files and directories |
| Filesystem paths | 4,096 bytes per path; 255 bytes per filename |
| Explanation safety scanning | 65,536 characters per text; longer text is withheld |

Manifest and policy artifact paths must be canonical POSIX relative paths, such as `case/input.txt`. Backslashes, absolute paths, empty segments, `.`, `..`, and duplicate or aliased targets are rejected. Hard-linked artifacts are rejected without reporting their size or hash. A directory traversal error makes the directory coverage incomplete.

The existing policy field `require_complete_directory_coverage` applies to directories referenced by the report. Set `"require_full_artifacts_scan": true` in the auditor policy to scan the entire `--artifacts-dir`, including hidden files, even when the report declares no `case_dir`. This option defaults to `false` and cannot be combined with `"require_complete_directory_coverage": false` (that combination is `INVALID_POLICY`). The enabled flag is itself an active policy requirement. If every file is listed and SHA-256 verified, and all other requirements pass, `evidence_completeness` is `COMPLETE`. Unlisted files, symbolic links, traversal errors, or a missing `--artifacts-dir` make it `INCOMPLETE` and prevent a verified verdict.

Markdown reports escape untrusted markup, and CLI errors remove terminal control and bidirectional characters. All five output options write UTF-8 files atomically with permissions `0600`. Output destinations that are symbolic links or non-regular files are refused.

## External CSV and JSON Interoperability (Phase 2)

Guardian verifies provider-neutral external CSV and JSON engineering reports.
CSV reports can include a companion metadata/manifest file through `--metadata`.
Every report separately assesses **evidence integrity**, **numerical consistency**,
and **evidence completeness**. Without a non-empty required-evidence policy,
completeness is `UNVERIFIED`.

An optional `required_metrics` policy field maps each benchmark name to a
non-empty list of metric names, for example
`{"required_metrics": {"case_1": ["displacement_mm", "stress_mpa"]}}`.
Every declared benchmark must contain a non-null measured value for each listed
metric. Otherwise, Guardian reports `MISSING_REQUIRED_METRIC` or
`MISSING_REQUIRED_BENCHMARK`, marks completeness `INCOMPLETE`, and returns
`INCOMPLETE_EVIDENCE` unless another check fails, even if the artifact hashes
match. Malformed declarations are invalid policies. Existing policies may omit
this field. The steel-beam example policy declares all three expected metrics.

See [`Guardian/docs/EXTERNAL_INTEROP.md`](docs/EXTERNAL_INTEROP.md) for the format
specification and instructions for using Guardian with exports from existing
engineering software. A simulated civilian steel-beam example is available in
[`examples/external_steel_beam/`](examples/external_steel_beam/steel_beam_guardian_report.md).

## Auditor-Controlled Acceptance Criteria

A `VERIFIED_REQUIRES_HUMAN_REVIEW` verdict requires independent auditor-controlled
`acceptance_criteria` for every metric, supplied through a separate auditor policy.
The auditor defines authoritative tolerances and expected units for each metric. For example,
`{"acceptance_criteria": {"case_1": {"displacement_mm": {"max_relative_error": 0.005, "expected_unit": "mm"}}}}`.
A criterion may specify `max_relative_error`, `max_absolute_error`, or both.
Absolute tolerances support zero and near-zero values and are required for Celsius
and Fahrenheit temperatures. Opposite signs fail unless an auditor-defined absolute
tolerance covers the difference.

Units are checked against the case-sensitive registry in
`src/gk_guardian/units.py`. Missing, unknown, or conflicting units prevent the
affected metric from passing. A metric without an auditor criterion produces
`MISSING_AUDITOR_ACCEPTANCE_CRITERIA` and an overall `INCOMPLETE_EVIDENCE` verdict
(exit code `2`), unless another check fails. Completeness is `UNVERIFIED` with no
policy or an empty policy, and `INCOMPLETE` when an active policy omits a criterion.
Exporter tolerances below 100% remain available only for diagnostic comparisons.

Metric-name suffixes are case-sensitive: `_nm` means nanometers (`nm`), while
`_Nm` and `_N_m` mean Newton-meters (`N*m`). Ambiguous or incorrectly cased suffixes,
such as `_NM`, `_nM`, `_mn`, and `_mw`, produce `UNIT_CONFLICT`.

JSON and Markdown reports record `policy_version` and `policy_sha256`. Duplicate
keys anywhere in a policy file are rejected. See
[External Interoperability](docs/EXTERNAL_INTEROP.md#auditor-controlled-acceptance-criteria)
for details.

## V&V Activities and Specification Traceability

Reports and benchmarks can declare `vv_activity` as `code_verification`,
`solution_verification`, or `physical_validation`. Guardian always fails on
recorded solver nonconvergence, failed or diverging mesh studies, invalid
measurement uncertainty, and non-physical material moduli. Auditor policies can require V&V activities, solver convergence,
mesh metadata, and physical calibration and uncertainty metadata.
`require_mesh_metadata` checks only that mesh or discretization metadata is
present; it does not demonstrate mesh convergence. Recorded mesh studies are
reported separately, and Guardian does not independently rerun them.
An explicitly recorded mesh-study failure fails verification. Numerical
refinement patterns alone request engineering review and leave the result
incomplete, without a fixed numerical failure threshold.

Each benchmark's evidence type must agree with the report, and hybrid reports
must include both simulated and physical evidence. Physical measurements can be
compared with analytical references and use instrument and calibration provenance
instead of default solver provenance.

Required artifacts cannot be empty, and declared artifact bindings must name
existing benchmarks. Optional `traceability` metadata links results to a
specification by `case_id`, `revision`, `load_case_id`, and `spec_sha256`; set
`require_spec_traceability` in the policy to make this linkage mandatory,
including a result-side `spec_sha256`. Conflicting traceability values in
different locations fail. Partial traceability is reported as unverified and
lists only the fields that were actually checked. An auditor can pin the
specification with the policy field `expected_spec_sha256`, either as one
SHA-256 string or as a mapping from benchmark names to SHA-256 strings.
See [External Interoperability](docs/EXTERNAL_INTEROP.md#vv-activities-and-engineering-metadata)
for details.

## Evidence-Grounded Explanations (Phase 3)

Add `--explain` to a verification command to generate an optional, offline,
read-only explanation whose claims cite the deterministic verification report.
Use `--explain-markdown PATH` or `--explain-json PATH` to save separate files,
or `--prompt-bundle PATH` to export input for a model of your choice.
These options are disabled by default and use the existing output overwrite
guards. Ungrounded explanations are rejected without changing the verification
report. See [`Guardian/docs/AI_EXPLANATIONS.md`](docs/AI_EXPLANATIONS.md).

## Evidence-Grounded AI Intelligence (Phase 3.1)

External AI processing is disabled by default. Calling an external explanation
provider requires explicit authorization; without it, Guardian does not pass any
report data to that provider. Prompt bundles fence untrusted report text as data
and can be redacted with `--redact-prompt-bundle`.

Explanations group missing evidence, contradictions, and human-review items with
exact evidence and finding IDs. Suggested actions are limited to verification and
evidence-audit steps. Guardian rejects explanations that approve engineering
decisions or prescribe design changes.

See the committed civilian steel-beam
[Markdown explanation](examples/external_steel_beam/steel_beam_ai_explanation.md),
[JSON explanation](examples/external_steel_beam/steel_beam_ai_explanation.json),
and [explanation documentation and limitations](docs/AI_EXPLANATIONS.md).

## Evidence Grounding Hardening (Phase 3.2)

Every explanation claim must specify an approved `template_id` from the
versioned catalog in `Guardian/src/gk_guardian/explanation_templates.py`.
Guardian renders each template from the cited evidence in the deterministic
report and rejects free-form, altered, or incorrectly bound claims, even when
they cite valid evidence IDs. Providers may select, order, and group approved
claims, or omit `text` so Guardian renders it. Existing provider integrations
must migrate to this structured format.

See [explanation documentation](docs/AI_EXPLANATIONS.md#phase-32--evidence-grounding-hardening)
for the template workflow and its limitations.

## Recorded-Data Safety and Compact Explanation Prompts

Explanations render recorded identifiers as escaped, bounded labels and withhold
only the individual values that contain recognized instructions or unsupported
engineering claims. Finding codes, severity, and numerical details are preserved.
Every failed or missing finding, failed metric, and assessment axis must be
described with a descriptive template. Duplicate claims and explanations that
exceed documented limits are rejected.

Prompt bundles export each piece of evidence once. The fenced user message
includes the report fingerprint, response schema, required caveats, and required
coverage. A bundle larger than 256 KiB is rejected with an explicit error.
See [explanation documentation](docs/AI_EXPLANATIONS.md#recorded-data-safety-coverage-and-compact-prompts).

## Running Tests

```bash
PYTHONPATH=Guardian/src python3 -m unittest discover -s Guardian/tests -v
```

## Typed Engineering Comparisons

Auditor policies can select `equality`, `upper_bound`, `lower_bound`,
`margin_of_safety`, or `direct_error` for each metric in JSON and CSV reports.
A tolerance of zero requires an exact match. CSV reports can also record physical
measurement uncertainty in rows or in sidecar metadata. See
[Typed engineering comparisons](docs/EXTERNAL_INTEROP.md#typed-engineering-comparisons).

## Documented Limitations

- **Mesh-convergence policy:** Explicitly recorded mesh failures fail verification (`MESH_STUDY_FAILED`). Numerical refinement patterns alone trigger human review (`MESH_CONVERGENCE_REVIEW_REQUIRED`, incomplete evidence), because auditor policies do not yet define a mesh-convergence acceptance rule that establishes numerical failure. This remains for future review with qualified engineering reviewers.

- **Read-only audit only:** Guardian does not re-run CalculiX, OpenFOAM, or any external solver, and does not validate physics modeling assumptions, boundary conditions, material models, or mesh convergence.
- **Offline-only provenance checks:** Guardian validates the format and completeness of commit SHAs, CI URLs, and timestamps locally, but does not call GitHub or CI APIs to verify remote existence.
- **Unit inference scope:** Unit checks use explicit `units` metadata or recognized metric-key suffixes; custom unitless keys are flagged as missing units for human review.
- **No bundled LLM and no automated sign-off:** Verification uses deterministic pure-Python rules only; optional explanations are read-only commentary. Guardian never approves hardware, flight, or safety-critical decisions; qualified human engineering review is always required.
