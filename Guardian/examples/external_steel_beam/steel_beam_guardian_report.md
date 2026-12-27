# GK Guardian Verification Report

## Executive Summary

- **Guardian Verdict:** `VERIFIED_REQUIRES_HUMAN_REVIEW`
- **Input Format:** `external_csv_v1`
- **Source Path:** `Guardian/examples/external_steel_beam/steel_beam_results.csv`
- **Original Claimed `ok`:** `None`
- **Independent Numerical Verification:** `PASS`
- **Findings Summary:** 26 passed, 0 failed, 0 missing, 3 human review item(s)
- **Policy Version:** `1.2.0`
- **Policy SHA-256:** `a7b79a4828a51e499439338b30e054853468eb52b6016d9667f1b2c5e174d4cc`
- **Acceptance Criteria Source:** Auditor policy acceptance criteria (authoritative).

## Assessment Summary

| Dimension | Status | Assessment |
| --- | --- | --- |
| `evidence_integrity` | **PASSED** | All 2 artifact audit entries passed local integrity verification. Matching hashes do not establish that the evidence set is complete. |
| `numerical_consistency` | **PASSED** | Independently recomputed 3 metric(s); values, units, tolerances, and claims are consistent. |
| `evidence_completeness` | **COMPLETE** | All requirements of the supplied policy, provenance checks, and referenced directory coverage are satisfied. |

## Evidence Classification (Simulated vs Physical Measurement)

- **Classification:** `simulated`
- **Declared `evidence_type`:** `simulated`
- **Inferred from Signals:** `simulated`
- **Is Physical Hardware Measurement:** `False`
- **Assessment:** Simulated numerical result (NOT a physical hardware measurement). Must not be presented as empirical test-stand or flight-hardware data.

## Verification and Validation Activities

- **V&V activity:** `code_verification`

| Benchmark | Evidence Type | V&V Activity |
| --- | --- | --- |
| `simply_supported_steel_beam` | `simulated` | `code_verification` |

### Specification Traceability

| Scope | Case ID | Revision | Load Case ID | Specification | SHA-256 | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `traceability` | `steel-beam-demo` | `1` | `midspan-point-load-20000N` | `steel_beam_spec.txt` | `91a403827c8d...` | verified |

## Independent Metric Verification

| Benchmark | Metric | Unit | Measured | Analytical | Reported Error | Recomputed Error | Tolerance | Independent Check |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `simply_supported_steel_beam` | `max_bending_stress_mpa` | MPa | 23.999999999999687 | 23.999999999999993 | 1.2730557349035132e-12% | 1.2730557349035132e-12% | 0.5% | **PASS** |
| `simply_supported_steel_beam` | `midspan_deflection_mm` | mm | 1.5999999999999828 | 1.5999999999999994 | 1.0408340855860846e-12% | 1.0408340855860846e-12% | 0.5% | **PASS** |
| `simply_supported_steel_beam` | `support_reaction_kn` | kN | 9.99999999999965 | 10 | 3.499422973618493e-12% | 3.499422973618493e-12% | 0.5% | **PASS** |

## Provenance Audit

| Field | Status | Value | Notes |
| --- | --- | --- | --- |
| `git.commit_sha` | **PASS** | `910b12672903aabd9dd58ee7fcf6f1f0d06d7571` | Valid 40-character git commit SHA (910b12672903). |
| `ci.run_url` | **MISSING** | _missing_ | Missing CI run URL; execution cannot be traced to an auditable CI job. Declared optional by the supplied policy. |
| `timestamp` | **PASS** | `2026-12-27T00:06:15Z` | Valid timezone-aware timestamp recorded: 2026-12-27T00:06:15Z. |
| `environment.host` | **PASS** | `Linux (x86_64), Python 3.13.5` | Host execution environment recorded: Linux (x86_64), Python 3.13.5. |
| `environment.solver` | **PASS** | `fea-structural-py 910b12672903` | Solver and version recorded: fea-structural-py 910b12672903. |

## Source Artifacts & Integrity

| Benchmark | Role | Path | Status | SHA-256 | Notes |
| --- | --- | --- | --- | --- | --- |
| `simply_supported_steel_beam` | `results_table` | `steel_beam_results.csv` | **PASS** | `bf13fe95c631...` | SHA-256 verified (bf13fe95c631...). |
| `simply_supported_steel_beam` | `input_specification` | `steel_beam_spec.txt` | **PASS** | `91a403827c8d...` | SHA-256 verified (91a403827c8d...). |

## What Passed

- **[`METRIC_VERIFIED`]** (`simply_supported_steel_beam.max_bending_stress_mpa`): Independently verified 'max_bending_stress_mpa' [MPa\]: measured=23.999999999999687, analytical=23.999999999999993, recomputed error=1.2730557349035132e-12% &lt;= auditor tolerance 0.5%.
- **[`METRIC_VERIFIED`]** (`simply_supported_steel_beam.midspan_deflection_mm`): Independently verified 'midspan_deflection_mm' [mm\]: measured=1.5999999999999828, analytical=1.5999999999999994, recomputed error=1.0408340855860846e-12% &lt;= auditor tolerance 0.5%.
- **[`METRIC_VERIFIED`]** (`simply_supported_steel_beam.support_reaction_kn`): Independently verified 'support_reaction_kn' [kN\]: measured=9.99999999999965, analytical=10, recomputed error=3.499422973618493e-12% &lt;= auditor tolerance 0.5%.
- **[`PASS_FAIL_CONSISTENT`]** (`simply_supported_steel_beam`): Independent numerical verification agrees with claimed ok=true (note: does not waive missing provenance or human review).
- **[`EVIDENCE_TYPE_VERIFIED`]** (`evidence_classification`): Declared evidence_type 'simulated' is consistent with payload signals.
- **[`PROVENANCE_COMMIT_SHA`]** (`provenance.git.commit_sha`): Valid 40-character commit SHA recorded: 910b12672903aabd9dd58ee7fcf6f1f0d06d7571.
- **[`PROVENANCE_TIMESTAMP`]** (`provenance.timestamp`): Valid UTC/timezone-aware timestamp recorded: 2026-12-27T00:06:15Z.
- **[`PROVENANCE_HOST_ENVIRONMENT`]** (`provenance.environment.host`): Host execution environment recorded: Linux (x86_64), Python 3.13.5.
- **[`PROVENANCE_SOLVER_VERSION`]** (`provenance.environment.solver`): Solver and version recorded: fea-structural-py 910b12672903.
- **[`ARTIFACT_SHA256_VERIFIED`]** (`artifacts.simply_supported_steel_beam.results_table`): Verified artifact 'steel_beam_results.csv' SHA-256 (bf13fe95c631...).
- **[`ARTIFACT_SHA256_VERIFIED`]** (`artifacts.simply_supported_steel_beam.input_specification`): Verified artifact 'steel_beam_spec.txt' SHA-256 (91a403827c8d...).
- **[`SPEC_TRACEABILITY_VERIFIED`]** (`traceability`): Verified case_id, revision, load_case_id, and spec_sha256 against the verified specification.
- **[`EXPECTED_SPEC_SHA256_VERIFIED`]** (`simply_supported_steel_beam.expected_spec_sha256`): Specification for benchmark 'simply_supported_steel_beam' matches the auditor policy expected_spec_sha256.
- **[`POLICY_EVIDENCE_TYPE_SATISFIED`]** (`policy.evidence_type`): Evidence classification 'simulated' satisfies policy required_evidence_types (simulated).
- **[`POLICY_PROVENANCE_SATISFIED`]** (`policy.provenance.git.commit_sha`): Required provenance field 'git.commit_sha' is present and verified.
- **[`POLICY_PROVENANCE_SATISFIED`]** (`policy.provenance.timestamp`): Required provenance field 'timestamp' is present and verified.
- **[`POLICY_PROVENANCE_SATISFIED`]** (`policy.provenance.environment.host`): Required provenance field 'environment.host' is present and verified.
- **[`POLICY_PROVENANCE_SATISFIED`]** (`policy.provenance.environment.solver`): Required provenance field 'environment.solver' is present and verified.
- **[`POLICY_BENCHMARK_PRESENT`]** (`policy.benchmark.simply_supported_steel_beam`): Required benchmark 'simply_supported_steel_beam' is present in the report.
- **[`POLICY_METRIC_PRESENT`]** (`policy.metric.simply_supported_steel_beam.midspan_deflection_mm`): Required metric 'midspan_deflection_mm' is present in benchmark 'simply_supported_steel_beam'.
- **[`POLICY_METRIC_PRESENT`]** (`policy.metric.simply_supported_steel_beam.max_bending_stress_mpa`): Required metric 'max_bending_stress_mpa' is present in benchmark 'simply_supported_steel_beam'.
- **[`POLICY_METRIC_PRESENT`]** (`policy.metric.simply_supported_steel_beam.support_reaction_kn`): Required metric 'support_reaction_kn' is present in benchmark 'simply_supported_steel_beam'.
- **[`POLICY_ARTIFACT_ROLE_VERIFIED`]** (`policy.artifact_role.results_table`): Required artifact role 'results_table' is present and SHA-256 verified.
- **[`POLICY_ARTIFACT_ROLE_VERIFIED`]** (`policy.artifact_role.input_specification`): Required artifact role 'input_specification' is present and SHA-256 verified.
- **[`POLICY_ARTIFACT_PATH_VERIFIED`]** (`policy.artifact_path.steel_beam_results.csv`): Required artifact path 'steel_beam_results.csv' is present and SHA-256 verified.
- **[`POLICY_ARTIFACT_PATH_VERIFIED`]** (`policy.artifact_path.steel_beam_spec.txt`): Required artifact path 'steel_beam_spec.txt' is present and SHA-256 verified.

## What Failed

- _None._

## What Is Missing

- _None._

## What Requires Human Review

- **[`SIMULATION_NOT_PHYSICAL`]** (`evidence_classification`): Simulated numerical result (NOT a physical hardware measurement). Must not be presented as empirical test-stand or flight-hardware data.
- **[`OPTIONAL_PROVENANCE_NOT_SUPPLIED`]** (`provenance.ci.run_url`): Provenance field 'ci.run_url' was not supplied; the explicit required-evidence policy declares this field optional.
- **[`ENGINEERING_DOMAIN_REVIEW`]** (`engineering_review`): Human engineering review is required to validate boundary conditions, material properties, mesh adequacy, and fitness for intended use.

## Documented Limitations

- Read-only audit only: Guardian does not re-run solvers (CalculiX, OpenFOAM, etc.) or validate physics assumptions, boundary conditions, or mesh convergence.
- Offline-only checks: Guardian does not query GitHub/CI APIs to confirm that a recorded commit SHA or CI URL exists remotely.
- Unit checking relies on explicit unit metadata or recognized metric-key suffixes; custom unitless keys require human verification.
- Phase 1 has no LLM, no automated sign-off, and no authority to approve hardware, flight, or safety-critical decisions; qualified human engineering review is always required.
