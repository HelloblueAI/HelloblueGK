# GK Guardian External Interoperability

GK Guardian audits engineering reports exported by existing software. It runs
offline, uses only the Python 3.12+ standard library, and never modifies the
input reports or evidence files. It does not connect to, embed, or require any
simulation provider.

## Running an audit

```bash
PYTHONPATH=Guardian/src python3 -m gk_guardian verify report.csv \
  --metadata metadata.json \
  --artifacts-dir evidence/ \
  --policy policy.json \
  --json-out audit/guardian.json \
  --md-out audit/guardian.md
```

A file ending in `.csv` (case-insensitive) is read as CSV. Every other input is
read as JSON, preserving existing JSON usage. Write audit outputs outside the
artifacts directory. Guardian refuses to overwrite the input report, metadata,
policy, or referenced evidence.

The equivalent Python API is:

```python
from gk_guardian import verify_report_file

report = verify_report_file(
    "report.csv",
    metadata_path="metadata.json",
    artifacts_dir="evidence",
    policy_path="policy.json",
)
print(report.verdict, report.assessment)
```

## JSON format, version 1.0.0

The canonical JSON format is the existing format accepted by
`gk_guardian.adapters.normalize_input`. Guardian also continues to accept the
legacy single-benchmark and list-of-benchmarks JSON formats.

```json
{
  "schema_version": "1.0.0",
  "evidence_type": "simulated",
  "generated_at_utc": "2026-01-15T10:30:00Z",
  "git": {"commit_sha": "<40-character commit SHA>"},
  "ci": {"run_url": "https://ci.example.com/runs/123"},
  "environment": {"os": "Linux", "machine": "x86_64", "python_version": "3.12.3"},
  "benchmarks": {
    "simply_supported_steel_beam": {
      "solver": "my-structural-tool",
      "solver_version": "4.2",
      "ok": true,
      "measured": {"midspan_deflection_mm": 1.601},
      "analytical": {"midspan_deflection_mm": 1.600},
      "relative_error": {"midspan_deflection_mm": 0.000625},
      "tolerance": {"midspan_deflection_mm": 0.005},
      "units": {"midspan_deflection_mm": "mm"},
      "details": {"source_artifacts": ["input.txt"]}
    }
  },
  "artifacts": [
    {
      "benchmark": "simply_supported_steel_beam",
      "role": "input_specification",
      "path": "input.txt",
      "size_bytes": 123,
      "sha256": "<64-character SHA-256>"
    }
  ]
}
```

| Field | Meaning |
| --- | --- |
| `schema_version` | Use `"1.0.0"`. With an object of benchmarks, this identifies the version 1 evidence bundle. |
| `evidence_type` | `simulated`, `physical_measurement`, or `hybrid`. A benchmark may declare its own value. If absent, Guardian reports it as missing. |
| `benchmarks` | Object mapping benchmark names to benchmark objects, or a list of benchmark objects with `benchmark` or `name`. |
| `benchmarks.<name>.measured` | Object mapping metric names to the values reported by the exporting tool. |
| `benchmarks.<name>.analytical` | Reference values for the same metric names, in the same units. |
| `benchmarks.<name>.tolerance` | Non-negative relative tolerance for each metric, as a fraction (0.005 = 0.5%). `0` requires exact equality. |
| `benchmarks.<name>.relative_error` | Optional reported relative errors. Guardian independently computes `abs(measured - analytical) / abs(analytical)`. |
| `benchmarks.<name>.units` | Explicit unit for each metric. |
| `benchmarks.<name>.ok` | Boolean pass/fail claim made by the exporting tool. |
| `benchmarks.<name>.solver`, `solver_version` | Name and version of the producing tool. |
| `benchmarks.<name>.details` | Optional details, including source references: `source_artifacts`, `inp_path`, `dat_path`, `foam_file`, `case_dir`, `mesh_path`, and `result_path`. A referenced directory must have every file covered by the manifest. |
| `ok` | Optional top-level boolean claim for the whole report. |
| `generated_at_utc` | Timezone-aware ISO-8601 generation timestamp. |
| `git` | Provenance object containing `commit_sha` (40 hexadecimal characters); optional `dirty`. |
| `ci` | Provenance object containing `run_url`, an HTTP(S) URL for the producing run. |
| `environment` | Provenance object containing `os`, `machine`, and `python_version`. |
| `artifacts` | List of manifest entries. Each needs `path` (or `relative_path`) and `sha256`; `role`, `benchmark`, and `size_bytes` are also supported. Paths are relative to `--artifacts-dir` and must be canonical POSIX relative paths; duplicate or aliased targets and hard-linked files are rejected. See [Security and Input Integrity](../README.md#security-and-input-integrity) for input limits. |

Provenance is stored in the top-level `git`, `ci`, `environment`, and
`generated_at_utc` fields. There is no separate nested `provenance` object.
Missing provenance is never filled in by Guardian.

## CSV format, version 1.0.0

Use UTF-8, comma-separated values with one header row and one row per metric.
A UTF-8 byte-order mark, such as one written by a spreadsheet, is accepted.
Surrounding whitespace in cells is ignored. Columns may appear in any order.

| Column | Required | Meaning |
| --- | --- | --- |
| `benchmark` | Yes | Non-empty benchmark name. Rows with the same name form one benchmark. |
| `metric` | Yes | Non-empty metric name, unique within its benchmark. |
| `unit` | Yes | Explicit, non-empty unit shared by `measured` and `analytical`. Use `dimensionless` for a unitless quantity. |
| `measured` | Yes, except direct errors supplied in `error` | Finite decimal value exported by the tool. |
| `analytical` | For equality | Finite decimal reference value. |
| `tolerance` | For equality | Finite non-negative relative tolerance as a fraction. `0` requires exact equality. |
| `relative_error` | No | Non-negative reported relative error. Leave blank to omit it. |
| `claimed_ok` | No | `true` or `false` (case-insensitive) for this metric. Supply it for all rows of a benchmark or for none. |
| `solver` | No | Producing tool name; consistent across rows of the same benchmark. |
| `solver_version` | No | Producing tool version; consistent across rows of the same benchmark. |
| `evidence_type` | No | Evidence classification; consistent across rows of the same benchmark. |
| `measured_unit`, `analytical_unit`, `reference_unit` | No | Separate unit declarations; each must agree with `unit`. |
| `comparison_mode` | No | `equality`, `upper_bound`, `lower_bound`, `margin_of_safety`, or `direct_error`. See [Typed engineering comparisons](#typed-engineering-comparisons). |
| `upper_bound`, `lower_bound`, `allowable`, `safety_factor`, `bound_unit` | No | Optional submitted limits, checked against the auditor's criterion. |
| `margin_of_safety` | No | Reported margin, checked against Guardian's recomputed margin. |
| `error` | No | Direct dimensionless error, or absolute error for an equality comparison. |
| `uncertainty`, `uncertainty_unit`, `uncertainty_type`, `confidence_level` | No | Per-metric measurement uncertainty. See [Measurement uncertainty](#measurement-uncertainty). |
| `instrument_id`, `sensor_id`, `calibration_id`, `calibration_date` | No | Physical instrument and calibration metadata, consistent across rows of the same benchmark. |

Guardian rejects the entire CSV if it is empty or has no data rows; lacks a
required column; has duplicate or unsupported columns; contains a row with too
many or too few cells, a blank row, or broken quoting; repeats a
`(benchmark, metric)` pair; contains a non-numeric, NaN, or infinite number;
contains an invalid `claimed_ok`; omits a unit; or declares conflicting solver
or evidence-type values within a benchmark. Numbers use a decimal point and may
use scientific notation. Guardian does not convert units.

Optional columns may be omitted entirely. Blank optional cells remain missing
and are audited as missing by the existing checks.

### Companion metadata JSON

CSV files can be accompanied by `--metadata <path>`. The sidecar is a JSON
object and may contain:

- `schema_version`: `"1.0.0"`
- `generated_at_utc`, `git`, `ci`, `environment`, and `artifacts`: as defined above
- `evidence_type`: evidence classification for the report; conflicts with CSV declarations are rejected
- `description` and `source`: optional descriptive text
- `vv_activity`, `traceability`, `benchmark_metadata`, and convergence, mesh, material, and physical measurement metadata: see [V&V activities and engineering metadata](#vv-activities-and-engineering-metadata)

Unknown sidecar fields and duplicate JSON keys are rejected. Without a sidecar,
Guardian adds no provenance or artifact hashes. The sidecar applies only to CSV
input.

When a sidecar provides an artifact manifest, include the audited CSV itself.
Guardian checks that the CSV is listed and that its bytes match the declared
hash. Other verified files do not establish the integrity of the CSV.

## Required-evidence policy

A policy is a JSON object supplied by the auditor:

| Field | Meaning |
| --- | --- |
| `policy_version` | Optional non-empty string identifying the policy version; recorded as `unversioned` if omitted. |
| `name`, `description` | Descriptive information; not requirements. |
| `acceptance_criteria` | Auditor-controlled tolerances and expected units per benchmark and metric. See below. |
| `required_evidence_types` | Allowed classifications. |
| `required_provenance_fields` | Required fields from `git.commit_sha`, `ci.run_url`, `generated_at_utc`, `environment.host`, and `environment.solver`. |
| `optional_provenance_fields` | Provenance fields that the auditor explicitly declares unnecessary, for example `ci.run_url` for an offline run. Only absence is waived; supplied but invalid values still fail. A field cannot be both required and optional. |
| `required_benchmarks` | Benchmark names that must be present. |
| `required_metrics` | Optional mapping from benchmark names to non-empty lists of metric names that must have measured values in that benchmark. |
| `required_artifact_roles` | List of roles, or a mapping from benchmark names to roles. |
| `required_artifact_paths` | Relative artifact paths that must be verified. |
| `require_complete_directory_coverage` | Defaults to `true`. Applies to directories referenced by the report. |
| `require_full_artifacts_scan` | Defaults to `false`. When `true`, scans the entire `--artifacts-dir`, including hidden files, even if the report omits `case_dir`. Requires `--artifacts-dir` and cannot be combined with `require_complete_directory_coverage: false` (`INVALID_POLICY`, `FAILED`, completeness `UNVERIFIED`). The enabled flag makes the policy active. Completeness is `COMPLETE` only if all files are listed and SHA-256 verified and all other requirements pass. Unlisted files, symbolic links, unreadable directories, or a missing artifacts directory make completeness `INCOMPLETE` and the verdict `INCOMPLETE_EVIDENCE`, unless another check fails. |

### Required metrics per benchmark

The reviewing team declares which metrics each benchmark must contain:

```json
{
  "required_metrics": {
    "simply_supported_steel_beam": [
      "midspan_deflection_mm",
      "max_bending_stress_mpa",
      "support_reaction_kn"
    ]
  }
}
```

This applies to both CSV and JSON reports. Each declared benchmark must be
present, even if it is not also listed in `required_benchmarks`. Metric names
are matched exactly and case-sensitively against the keys of that benchmark's
`measured` object (the CSV `metric` column). A zero value counts as present;
a null value, or a metric that appears only in reference fields such as
`analytical`, does not. Additional metrics are allowed.

A missing metric produces `MISSING_REQUIRED_METRIC`; a missing benchmark
produces `MISSING_REQUIRED_BENCHMARK`. Either makes `evidence_completeness`
`INCOMPLETE` and the overall verdict `INCOMPLETE_EVIDENCE` (exit code `2`),
unless another failure takes precedence. Updating the SHA-256 hash after
removing a metric does not restore completeness.

The field must be an object with non-empty benchmark names, and each value must
be a non-empty list of non-empty metric-name strings. Surrounding whitespace in
policy names is ignored. Malformed declarations, including duplicate JSON keys anywhere in a policy file, produce `INVALID_POLICY`,
making the overall verdict `FAILED` and completeness `UNVERIFIED`.
A policy containing only `required_metrics` is an active policy. Omitting the
field preserves the behavior of existing policies; an empty object `{}`
declares no metric requirements. If no concrete requirements are declared,
completeness remains `UNVERIFIED`.

By default, Guardian requires all five provenance fields. Only an explicit
auditor policy can make a provenance field optional.

### Auditor-controlled acceptance criteria

The auditor supplies the policy independently of the submitted report.
`VERIFIED_REQUIRES_HUMAN_REVIEW` requires `acceptance_criteria` from this policy for
every submitted metric, for both JSON and CSV reports. Define the authoritative
limits for each benchmark and metric as follows:

```json
{
  "policy_version": "1.1.0",
  "acceptance_criteria": {
    "simply_supported_steel_beam": {
      "midspan_deflection_mm": {
        "max_relative_error": 0.005,
        "expected_unit": "mm"
      },
      "residual_force": {
        "max_absolute_error": 0.001,
        "expected_unit": "N"
      }
    }
  }
}
```

Each criterion requires `expected_unit` and at least one of `max_relative_error`
(a fraction) or `max_absolute_error` (expressed in `expected_unit`). Tolerances must
be finite non-negative numbers; zero requires an exact match. Unknown fields, empty criteria, and units that
contradict the metric name make the policy invalid (`INVALID_POLICY`, overall
verdict `FAILED`, completeness `UNVERIFIED`).

Every submitted metric must have a criterion, and every criterion must match a
submitted metric. There is no fallback
to exporter tolerances for an uncovered metric. The report may omit its own
tolerance in JSON when the auditor supplies a criterion. If the report declares a
relative tolerance looser than the auditor's, Guardian reports
`CONTRADICTORY_TOLERANCE` and still evaluates the metric using the auditor's limits.
A unit that differs from `expected_unit` produces `UNIT_CONFLICT`.

With no policy, an empty policy, or a policy that omits a metric's criterion,
Guardian reports `MISSING_AUDITOR_ACCEPTANCE_CRITERIA` for that metric. The verdict
is `INCOMPLETE_EVIDENCE` (exit code `2`), unless another check produces `FAILED`.
Completeness is `UNVERIFIED` with no policy or an empty policy, and `INCOMPLETE`
when an active policy omits criteria. The affected metric is not marked as passed.
Exporter tolerances are still used for diagnostic numerical comparisons in these
cases. The report records `acceptance_criteria_source` as `exporter` when no auditor
criteria were supplied and as `auditor` when the policy defines criteria. Exporter-supplied relative tolerances must be below
**1.0 (100%)**; for example, 5% is written as `0.05`. Values of 1.0 or greater fail
unless the auditor explicitly defines a relative tolerance at least that large.
This applies to direct error metrics as well.

#### Absolute and relative errors

A metric passes when its absolute error is within the auditor's
`max_absolute_error`, or its relative error is within the applicable relative
tolerance. An absolute tolerance also handles a zero or near-zero reference value.
Without an absolute tolerance, a non-zero measurement against a zero reference
still fails with `ZERO_ANALYTICAL_BASELINE`.

Opposite signs fail with `SIGN_FLIP`, unless the auditor's absolute tolerance
covers the difference. The optional `allow_sign_flip` field accepts only `false`.
Celsius and Fahrenheit temperatures (`C`, `°C`, `degC`, `F`, `°F`, `degF`) require an
auditor-defined `max_absolute_error` and cannot use relative tolerance. Kelvin and
Rankine support either type of tolerance.

#### Typed engineering comparisons

Each auditor criterion may declare `comparison_mode`. When omitted, the mode is
`equality`, which compares `measured` with `analytical` as before. The existing
legacy JSON direct-error representation also remains supported. The auditor's
criterion determines the mode and limits. A report may omit its mode declaration;
if it declares a different mode, Guardian fails with `COMPARISON_MODE_MISMATCH`.

| Mode | Auditor criterion | Report data | Passing condition |
| --- | --- | --- | --- |
| `equality` | `max_relative_error` and/or `max_absolute_error` | `measured`, `analytical` | Within the auditor's relative or absolute tolerance |
| `upper_bound` | `upper_bound` | `measured` | `measured <= upper_bound` |
| `lower_bound` | `lower_bound` | `measured` | `measured >= lower_bound` |
| `margin_of_safety` | `allowable`, `min_margin_of_safety`, optional `safety_factor` (default 1) | `measured` as the applied value; optional reported `margin_of_safety` | `allowable / (applied * safety_factor) - 1 >= min_margin_of_safety` |
| `direct_error` | Exactly one of `max_error`, `max_relative_error`, or `max_absolute_error` | `error`, or `measured` | Non-negative dimensionless error is at most the auditor's limit |

Every criterion still requires `expected_unit`. Example auditor policy:

```json
{
  "acceptance_criteria": {
    "beam": {
      "max_bending_stress_mpa": {
        "comparison_mode": "upper_bound",
        "upper_bound": 250,
        "expected_unit": "MPa"
      },
      "natural_frequency_hz": {
        "comparison_mode": "lower_bound",
        "lower_bound": 20,
        "expected_unit": "Hz"
      },
      "joint_load_kn": {
        "comparison_mode": "margin_of_safety",
        "allowable": 30,
        "safety_factor": 1.5,
        "min_margin_of_safety": 0,
        "expected_unit": "kN"
      },
      "velocity_profile_l2": {
        "comparison_mode": "direct_error",
        "max_error": 0.01,
        "expected_unit": "dimensionless"
      }
    }
  }
}
```

In JSON, a benchmark may declare `comparison_modes`, an object mapping metric
names to modes. In CSV, use the optional `comparison_mode` column. For non-equality
CSV rows, omit or leave blank the `analytical` and `tolerance` cells unless the
field applies. A CSV containing only non-equality rows may omit those columns
entirely. A direct-error CSV may use an `error` column instead of `measured`.

Bounds are inclusive and may be any finite number. Margin-of-safety checks require
positive finite applied and allowable values, a `safety_factor` of at least 1,
and a non-negative `min_margin_of_safety`. They are not supported for Celsius or
Fahrenheit. A reported margin that disagrees with the recomputed margin fails with
`REPORTED_MARGIN_MISMATCH`.

Direct errors, such as normalized L2 or RMS errors, are fractions and must declare
a dimensionless unit. If a direct-error metric supplies more than one of `error`,
`measured`, and `relative_error`, those values must agree.

A report may repeat an auditor limit in JSON objects `upper_bound`, `lower_bound`,
`allowable`, and `safety_factor`, or in CSV columns with the same names. A less
strict submitted limit fails with `CONTRADICTORY_COMPARISON_CRITERION`. Guardian
always evaluates the auditor's limit. Optional JSON `bound_units` or CSV
`bound_unit` declares the unit of a submitted bound or allowable and must match
`expected_unit`. Without an auditor criterion, a typed comparison cannot produce
a verified result.

#### Exact matching and reported-error consistency

A tolerance of `0` means exact matching. This applies to a report's `tolerance`
and to the auditor's `max_relative_error`, `max_absolute_error`, and `max_error`.
Negative tolerances remain invalid. If an equality criterion defines both a zero
tolerance and a positive tolerance, the existing rule still applies: satisfying
either auditor tolerance passes.

Guardian cross-checks reported errors against recomputed errors using a tolerance
scaled to the error itself: 0.000001 of the larger magnitude, or the floating-point
resolution of the input values when that is larger and the acceptance tolerance
permits it. A reported error also fails if it and the recomputed error fall on
opposite sides of the applicable acceptance threshold. For equality comparisons,
the optional `error` field records the absolute difference
`abs(measured - analytical)`.

Reports and findings increase numeric display precision when the default rounding
would hide a difference between compared values or display a non-zero value as zero.

#### Units

`Guardian/src/gk_guardian/units.py` defines the case-sensitive registry of supported
SI and engineering units. Only registered spellings and explicit aliases are
accepted: `N.m` and `N·m` are equivalent to `N*m`, while `mN` and `MN`, `MPa` and
`mpa`, and `mm` and `Mm` are distinct. Placeholders such as `TBD`, `N/A`, and `units`
are rejected. Guardian does not convert values between different units.

Metric-name suffixes preserve case. `_nm` means nanometers (`nm`) only; `_Nm` and
`_N_m` mean Newton-meters (`N*m`) only. Likewise, `_mN` and `_MN`, `_mW` and `_MW`,
and other prefixed units are distinguished by case. The longest recognized compound
suffix is used. Ambiguous or incorrectly cased suffixes, including `_NM`, `_nM`,
`_mn`, `_Mn`, `_Ms`, `_Mm`, `_Km`, `_mw`, and `_mj`, are not inferred and produce
`UNIT_CONFLICT`; rename the metric to use an unambiguous suffix.

The established lowercase metric-name conventions `_pa`, `_kpa`, `_mpa`, `_gpa`,
`_kn`, `_kw`, and `_hz` remain explicit conventions for `Pa`, `kPa`, `MPa`, `GPa`,
`kN`, `kW`, and `Hz`. They do not make declared unit labels case-insensitive.

JSON benchmarks may also declare `measured_units`, `analytical_units`, and
`reference_units` (or the singular forms `measured_unit`, `analytical_unit`, and
`reference_unit`), each mapping metric names to units. CSV supports the optional
columns `measured_unit`, `analytical_unit`, and `reference_unit`. All declarations,
including both fields of a direct error metric, must agree. A metric with a
missing, invalid, or conflicting unit is never marked as passed and does not
produce `METRIC_VERIFIED` or `DIRECT_ERROR_METRIC_VERIFIED`.

#### Policy identity

`policy_version` must be a non-empty string if provided. If it is omitted, Guardian
records `unversioned`. `policy_sha256` is the SHA-256 of the exact policy file bytes.
For an in-memory policy, it is the SHA-256 of UTF-8 JSON with sorted keys and no
insignificant whitespace. Both values appear in the JSON and Markdown reports;
they are `null` when no policy is supplied. The hash identifies the policy but does
not by itself authenticate who selected it. Duplicate keys at any level of a
policy file make the policy invalid.

## V&V activities and engineering metadata

Declare `vv_activity` at report level or on individual benchmarks. A benchmark
declaration takes precedence over the report default. Allowed values are
`code_verification`, `solution_verification`, and `physical_validation`.
Unrecognized values fail with `INVALID_VV_ACTIVITY`. Physical validation must
refer to physical measurements; code and solution verification must refer to
simulations. JSON and Markdown reports show the activity and evidence type of
each benchmark.

The same fields can be placed in the CSV metadata sidecar. Use the sidecar's
`benchmark_metadata` object, keyed by CSV benchmark name, for per-benchmark
metadata, or use the optional CSV column `vv_activity`. JSON benchmarks may also
place these fields in `details`.

Regardless of policy, Guardian fails when the input explicitly records:

- `converged: false` or a non-converged `solver_status`, such as `not converged`,
  `diverged`, or `failed` (`SOLVER_NONCONVERGENCE`);
- a failed, non-converged, non-monotonic, or diverging mesh study, such as
  `mesh_converged: false`, `mesh_convergence: {"converged": false}`, or
  `mesh_study: {"status": "diverged"}` (`MESH_STUDY_FAILED`);
- negative, non-finite, or non-numeric `uncertainty` or `measurement_uncertainty`
  (`INVALID_MEASUREMENT_UNCERTAINTY`);
- a non-positive or invalid elastic, shear, or bulk modulus, including
  `youngs_modulus`, `elastic_modulus`, and unit-suffixed variants such as
  `young_modulus_gpa` (`INVALID_MATERIAL_PROPERTY`).

| Policy field | Requirement when enabled |
| --- | --- |
| `required_vv_activities` | Every benchmark must declare or inherit one of the listed V&V activities. |
| `require_solver_convergence` | Every simulated benchmark needs `converged: true` and a finite non-negative residual (`residual_norm`, `residual`, `final_residual`, or `residuals`). These may be nested in `convergence`. |
| `max_residual` | Optional auditor-defined finite non-negative maximum for every recorded solver residual. Simulated benchmarks must record a residual when this field is set. |
| `require_mesh_metadata` | Every simulated benchmark needs a positive `node_count`, `element_count`, `cell_count`, `mesh_size`, `element_size`, `time_step`, `timestep`, or `dt`, directly or in `mesh` or `discretization`. This checks metadata presence only and does not demonstrate mesh convergence. |
| `require_physical_uncertainty` | Every physical benchmark needs an instrument or sensor identifier, `calibration_id`, ISO-8601 `calibration_date`, and a finite non-negative uncertainty. |
| `require_spec_traceability` | Every benchmark must be linked to a verified specification with matching `case_id`, `revision`, and `load_case_id`, and the results must record a matching `spec_sha256`. |
| `expected_spec_sha256` | The auditor's expected specification hash, as a 64-character hexadecimal SHA-256 string or a mapping of benchmark names to such strings. |

A solver result recorded as converged must have residuals below 1.0 unless the
auditor sets `max_residual`, in which case each residual must be less than or
equal to that limit. Otherwise Guardian reports `SOLVER_RESIDUAL_EXCEEDED`.
Residual lists and mappings are checked component by component.
When the auditor requires solver convergence, the default residual limit also
applies if the convergence declaration is missing; such a report still fails.
A benchmark that records its own residual uses that residual instead of a
report-level default residual. A report-level convergence claim must still agree
with any report-level residual, and an auditor-defined `max_residual` applies to
every recorded residual.

Uncertainty declarations at report, benchmark, and metric levels must agree,
including the aliases `uncertainty` and `measurement_uncertainty`
(`CONFLICTING_MEASUREMENT_UNCERTAINTY`). When physical uncertainty is required
and per-metric uncertainty is declared, every metric must have its own entry;
a scalar declaration does not fill gaps in that mapping.
An instrument, calibration, or environment mapping whose keys name no metric of
the benchmark (for example, sensor channels) does not replace a valid scalar
uncertainty. If such a mapping names benchmark metrics, normal per-metric
coverage applies.

Exact-match and upper- or lower-bound checks compare the original decimal values
from JSON and CSV inputs. Numeric tokens are limited to 1,024 characters,
256 significant digits, and an exponent magnitude of 2,048.

Mesh metadata inspection is bounded to 20,000 traversed containers, 64 nesting
levels, and 200,000 mesh-study inspection steps. Exceeding a limit fails
verification with `MESH_TRAVERSAL_LIMIT_EXCEEDED`; split the report into smaller
packages if a legitimate report exceeds these limits.

These policy fields are optional and disabled by default. Guardian checks the
recorded metadata; it does not independently rerun a solver or establish mesh
convergence.

### Mesh metadata and mesh convergence

`MESH_METADATA_PRESENT` means only that mesh or discretization metadata, such as
`element_count` or `element_type`, was recorded. It does not demonstrate mesh
convergence. `MESH_CONVERGENCE_RECORDED` means the input records a converged mesh
study and Guardian found no recorded failure in it.

Mesh studies can be recorded in `mesh_study`, `mesh_convergence`,
`mesh_refinement`, and corresponding grid-study fields, at report or benchmark
level or in the CSV metadata sidecar. An explicitly recorded failed mesh study fails verification even when
`require_mesh_metadata` is disabled.

Numerical refinement patterns alone do not cause a failure. Guardian emits
`MESH_CONVERGENCE_REVIEW_REQUIRED` as a human-review finding and leaves the
result incomplete when a two-level study changes, when successive changes in
the solution increase or reverse direction, or when recorded errors increase.
Guardian applies no fixed percentage threshold to these patterns.

Remaining limitation: explicitly recorded mesh failures fail verification
(`MESH_STUDY_FAILED`), whereas numerical refinement patterns alone trigger human
review (`MESH_CONVERGENCE_REVIEW_REQUIRED`, incomplete evidence), because auditor
policies do not yet define a mesh-convergence acceptance rule that establishes
numerical failure. This limitation is recorded for future review with qualified
engineering reviewers.

### Consistent evidence types and physical provenance

Every benchmark's declared evidence type and its solver, mesh, instrument, or
sensor signals must agree with the report's `evidence_type`, for both JSON and
CSV. A `hybrid` report must contain both simulated and physical evidence.
Conflicts fail with `CONTRADICTORY_EVIDENCE_TYPE`.

An analytical reference alone does not make a benchmark simulated. A physical
measurement may therefore be compared with an analytical value. Physical
benchmarks can record `instrument_id`, `sensor_id`, `calibration_id`, and
`calibration_date`. Physical-only reports do not require solver provenance by
default, but an explicit `required_provenance_fields` entry for
`environment.solver` or `solver_version` is still enforced.

### Measurement uncertainty

Physical measurement uncertainty can be recorded in JSON or CSV. A benchmark-level
uncertainty is a finite non-negative number or an object:

```json
{
  "uncertainty": {
    "midspan_deflection_mm": {
      "value": 0.02,
      "unit": "mm",
      "uncertainty_type": "expanded",
      "confidence_level": 0.95
    }
  }
}
```

The same object can describe a single uncertainty for the whole benchmark.
`measurement_uncertainty` is also accepted. `uncertainty_type` is `absolute`,
`standard`, or `expanded`. `confidence_level` is a fraction greater than 0 and at
most 1. A declared uncertainty unit must match the measurement unit.

CSV rows can use the `uncertainty`, `uncertainty_unit`, `uncertainty_type`, and
`confidence_level` columns, together with `instrument_id`, `sensor_id`,
`calibration_id`, and `calibration_date`. The CSV sidecar can provide the same
information at report level or under `benchmark_metadata`. Conflicting row and
sidecar uncertainty values are rejected. When `require_physical_uncertainty` is
enabled and uncertainty is recorded per metric, every physical metric needs an
uncertainty value. Guardian records and validates this metadata; it does not
widen acceptance tolerances by the recorded uncertainty.

## Specification traceability and artifact bindings

Required artifacts and all specification artifacts must be non-empty. An empty
one fails with `EMPTY_REQUIRED_ARTIFACT`, even if its recorded hash matches.
Optional empty marker files remain allowed.

If a manifest entry declares `benchmark` or a list `benchmarks`, every named
benchmark must exist in the report; otherwise Guardian reports
`ARTIFACT_BENCHMARK_MISMATCH` and the artifact cannot satisfy a required role.
An artifact with neither field is treated as shared.

Link results to their specification with optional `traceability` metadata on the
report, on a benchmark, or in the CSV sidecar:

```json
{
  "traceability": {
    "case_id": "CASE-1",
    "revision": "2",
    "load_case_id": "LC-1",
    "spec_artifact": "spec.txt",
    "spec_sha256": "<64-character SHA-256 of spec.txt>"
  }
}
```

The specification can contain corresponding plain-text lines:

```text
case_id: CASE-1
revision: 2
load_case_id: LC-1
```

A JSON specification object with the same fields is also supported.
`spec_artifact` is the manifest path of a specification artifact, identified by
a role such as `input_specification` or `specification`. If it is omitted,
Guardian selects the single specification artifact in the manifest.

Whenever traceability records `spec_sha256`, it must match the verified
specification (`SPEC_SHA256_MISMATCH` otherwise). Identifiers recorded in both
the results and the specification must agree (`SPEC_TRACEABILITY_MISMATCH`
otherwise). With `require_spec_traceability: true`, all three identifiers must
be present in both places, the results themselves must record a valid
`spec_sha256`, and every benchmark must be covered by the linked verified
specification. The hash in the artifact manifest does not replace the
result-side hash; omitting the result-side hash produces
`MISSING_SPEC_TRACEABILITY`.

Traceability identifiers may also appear as flat fields or in `specification`
and `spec` objects, on the report or on a benchmark. Repeated values must agree.
Different values for the same identifier fail with
`CONFLICTING_SPEC_TRACEABILITY`, including conflicts within a JSON specification
artifact or its manifest entry.

`SPEC_TRACEABILITY_VERIFIED` is emitted only when `case_id`, `revision`,
`load_case_id`, and `spec_sha256` were all checked and matched. If traceability
is supplied only partially, the link is `unverified` and Guardian emits
`PARTIAL_SPEC_TRACEABILITY`, preventing a complete or verified result. The
finding and the JSON fields `checked_fields` and `unchecked_fields` identify
exactly which fields were checked. Reports that supply no traceability remain
allowed unless the policy requires it.

### Auditor-controlled specification hash

Set `expected_spec_sha256` in the auditor policy to pin the specification
independently of the submitted results:

```json
{"expected_spec_sha256": {"beam": "<64-character SHA-256>"}}
```

A single string applies to every benchmark. Guardian compares the auditor's
hash, ignoring hexadecimal case, with the actual verified specification and
with any result-side `spec_sha256`. A mismatch fails with
`EXPECTED_SPEC_SHA256_MISMATCH`, even if the submitted manifest and result
hashes were both updated. If no verified specification is available, Guardian
reports `MISSING_EXPECTED_SPECIFICATION`. Malformed policy values produce
`INVALID_POLICY`.

## Three separate assessments

JSON output contains `assessment`, and Markdown output contains an
**Assessment Summary** table.

| Dimension | Statuses | Meaning |
| --- | --- | --- |
| `evidence_integrity` | `PASSED`, `FAILED`, `UNVERIFIED` | Whether the input is readable and the evidence files match their SHA-256 hashes without unsafe paths. |
| `numerical_consistency` | `PASSED`, `FAILED`, `UNVERIFIED` | Whether independently recomputed errors, tolerances, units, internal decompositions, and pass/fail claims agree. |
| `evidence_completeness` | `COMPLETE`, `INCOMPLETE`, `UNVERIFIED` | Whether the evidence required by an explicit policy, together with provenance and directory coverage, is present. |

Completeness is `UNVERIFIED` when no policy is supplied
(`NO_REQUIRED_EVIDENCE_POLICY`), when the policy defines no concrete
requirements (`EMPTY_REQUIRED_EVIDENCE_POLICY`), when the policy is invalid, or
when it contains unknown requirements. Missing required evidence makes
completeness `INCOMPLETE`.

For compatibility, the overall verdict and exit codes retain their existing
rules: exit `0` for `VERIFIED_REQUIRES_HUMAN_REVIEW`, `1` for `FAILED`, and
`2` for `INCOMPLETE_EVIDENCE`. A report without a policy exits `2` when no other
check fails, and its completeness axis is `UNVERIFIED`. Numerical consistency is
still reported separately as a diagnostic assessment.

## Demonstration: simply supported steel beam

The files in [`../examples/external_steel_beam/`](../examples/external_steel_beam/)
come from an actual local run of the independent, MIT-licensed
[fea-structural-py](https://github.com/hskhalsa1990/fea-structural-py/tree/910b12672903aabd9dd58ee7fcf6f1f0d06d7571)
beam solver. The case is an ASTM A36 steel beam with a 4.0 m span, a 20 kN
midspan load, E = 200 GPa, and a 125 mm by 200 mm rectangular section
(I = 8.333333... x 10^-5 m^4). The analytical results are 1.6 mm midspan
deflection, 24 MPa maximum bending stress, and 10 kN reaction at each support.
The cubic Euler-Bernoulli beam elements reproduce these nodal results to
floating-point precision.

The run was local and offline, so the metadata contains no CI URL. The example
policy explicitly declares `ci.run_url` optional, and the report retains a
human-review notice about that absence. The results are **simulated**, not
physical test data.

```bash
D=Guardian/examples/external_steel_beam
PYTHONPATH=Guardian/src python3 -m gk_guardian verify "$D/steel_beam_results.csv" \
  --metadata "$D/steel_beam_metadata.json" \
  --artifacts-dir "$D" \
  --policy "$D/steel_beam_policy.json"
```

## Using Guardian in another engineering company

1. **Export results from your existing software.** Use the post-processing or
   scripting facilities you already have in Ansys, Abaqus, COMSOL, MATLAB,
   Nastran, or an internal Python or Excel workflow to write one CSV row per
   result quantity. Map each quantity to a benchmark, metric, explicit unit,
   reference value, and tolerance. Alternatively, write the canonical JSON.
   No plugin or change to the originating software is needed.
2. **Collect provenance and hash the files.** Record the actual source revision,
   generation time, environment, and, if one exists, CI run. Compute SHA-256
   hashes after the exported files are final. Do not record values you do not
   have.
3. **Define your own policy.** The reviewing team, rather than the exporting
   tool, decides which benchmarks, metrics per benchmark, provenance fields, and
   artifact roles are required. Keep the policy under version control.
4. **Run Guardian offline.** Copy the `Guardian/src` directory to the audit
   machine or CI runner. Python 3.12+ is sufficient.
5. **Gate and review.** Block the pipeline on failed or incomplete audits, store
   the audit report separately from the evidence, and have a qualified engineer
   review the result.

Example metadata generation, run after exporting:

```python
import hashlib
import json
from pathlib import Path

bundle = Path("evidence")
artifacts = []
for filename, role in [("results.csv", "results_table"), ("input.txt", "input_specification")]:
    data = (bundle / filename).read_bytes()
    artifacts.append({
        "benchmark": "case_1",
        "role": role,
        "path": filename,
        "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    })

# Add git, ci, environment, and generated_at_utc only from your actual run.
metadata = {"schema_version": "1.0.0", "artifacts": artifacts}
(bundle / "metadata.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
```

Example CI gate for a POSIX shell:

```bash
set -eu
PYTHONPATH=Guardian/src python3 -m gk_guardian verify evidence/results.csv \
  --metadata evidence/metadata.json \
  --artifacts-dir evidence \
  --policy guardian-policy.json \
  --json-out audit/guardian.json

python3 - <<'PY'
import json
import sys

with open("audit/guardian.json", encoding="utf-8") as handle:
    assessment = json.load(handle)["assessment"]

expected = {
    "evidence_integrity": "PASSED",
    "numerical_consistency": "PASSED",
    "evidence_completeness": "COMPLETE",
}
for dimension, status in expected.items():
    if assessment[dimension]["status"] != status:
        sys.exit(f"Guardian gate failed: {dimension}")
PY
```

Guardian checks the consistency and integrity of supplied evidence. It does not
authenticate the origin of a file, rerun a simulation, or replace engineering
approval.
