# GK Guardian Verification Report

## Executive Summary

- **Guardian Verdict:** `INCOMPLETE_EVIDENCE`
- **Input Format:** `single_benchmark_report`
- **Source Path:** `Guardian/examples/cantilever_beam_phase5_ci.json`
- **Original Claimed `ok`:** `True`
- **Independent Numerical Verification:** `PASS`
- **Findings Summary:** 3 passed, 0 failed, 9 missing, 3 human review item(s)
- **Policy Version:** _not supplied_
- **Policy SHA-256:** _not supplied_
- **Acceptance Criteria Source:** Exporter-supplied tolerances; no auditor acceptance criteria were supplied. These limits were not independently selected by an auditor and cannot produce a verified verdict.

## Assessment Summary

| Dimension | Status | Assessment |
| --- | --- | --- |
| `evidence_integrity` | **UNVERIFIED** | Some evidence files have not been verified against SHA-256 hashes. |
| `numerical_consistency` | **PASSED** | Independently recomputed 1 metric(s); values, units, tolerances, and claims are consistent. |
| `evidence_completeness` | **UNVERIFIED** | NO_REQUIRED_EVIDENCE_POLICY: no required-evidence policy was supplied; completeness cannot be established. |

## Evidence Classification (Simulated vs Physical Measurement)

- **Classification:** `simulated`
- **Declared `evidence_type`:** `not declared`
- **Inferred from Signals:** `simulated`
- **Is Physical Hardware Measurement:** `False`
- **Assessment:** Simulated numerical result (NOT a physical hardware measurement). Must not be presented as empirical test-stand or flight-hardware data.

## Verification and Validation Activities

- **V&V activity:** `not declared`

| Benchmark | Evidence Type | V&V Activity |
| --- | --- | --- |
| `fea_cantilever_beam` | `simulated` | `not declared` |

## Independent Metric Verification

| Benchmark | Metric | Unit | Measured | Analytical | Reported Error | Recomputed Error | Tolerance | Independent Check |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `fea_cantilever_beam` | `tip_deflection_mm` | mm | 1.51574 | 1.52678 | 0.7231% | 0.7231% | 5.0000% | **UNVERIFIED** |

## Provenance Audit

| Field | Status | Value | Notes |
| --- | --- | --- | --- |
| `git.commit_sha` | **MISSING** | _missing_ | Missing git commit SHA; result cannot be tied to an exact code revision. |
| `ci.run_url` | **MISSING** | _missing_ | Missing CI run URL; execution cannot be traced to an auditable CI job. |
| `timestamp` | **MISSING** | _missing_ | Missing execution timestamp (ISO-8601 UTC). |
| `environment.host` | **MISSING** | _missing_ | Missing host execution environment fields: os, machine, python_version. |
| `environment.solver` | **PASS** | `calculix 2.21` | Solver and version recorded: calculix 2.21. |

## Source Artifacts & Integrity

| Benchmark | Role | Path | Status | SHA-256 | Notes |
| --- | --- | --- | --- | --- | --- |
| `fea_cantilever_beam` | `inp_path` | `/home/runner/work/_temp/cad-phase5/fea_cantilever_beam/cantilever_beam.inp` | **MISSING** | _none_ | Points to an ephemeral CI/temp path with no SHA-256 hash or persisted artifact. |
| `fea_cantilever_beam` | `dat_path` | `/home/runner/work/_temp/cad-phase5/fea_cantilever_beam/cantilever_beam.dat` | **MISSING** | _none_ | Points to an ephemeral CI/temp path with no SHA-256 hash or persisted artifact. |

## What Passed

- **[`DECOMPOSITION_CONSISTENT`]** (`fea_cantilever_beam`): Analytical decomposition consistent: euler_bernoulli (1.52381 mm) + shear (0.00297143 mm) = 1.52678 mm == analytical tip_deflection_mm (1.52678 mm).
- **[`PASS_FAIL_CONSISTENT`]** (`fea_cantilever_beam`): Independent numerical verification agrees with claimed ok=true (note: does not waive missing provenance or human review).
- **[`PROVENANCE_SOLVER_VERSION`]** (`provenance.environment.solver`): Solver and version recorded: calculix 2.21.

## What Failed

- _None._

## What Is Missing

- **[`MISSING_AUDITOR_ACCEPTANCE_CRITERIA`]** (`fea_cantilever_beam.tip_deflection_mm`): Metric 'fea_cantilever_beam.tip_deflection_mm' has no independent auditor-controlled acceptance criterion. Supply 'acceptance_criteria' for this metric in an auditor policy; exporter tolerances cannot produce a verified verdict.
- **[`MISSING_EVIDENCE_TYPE`]** (`evidence_classification`): Report does not explicitly declare 'evidence_type' (inferred 'simulated' from payload signals).
- **[`MISSING_COMMIT_SHA`]** (`provenance.git.commit_sha`): Missing 40-character git commit SHA.
- **[`MISSING_CI_RUN_URL`]** (`provenance.ci.run_url`): Missing CI run URL / execution link.
- **[`MISSING_TIMESTAMP`]** (`provenance.timestamp`): Missing ISO-8601 UTC execution timestamp.
- **[`MISSING_HOST_ENVIRONMENT`]** (`provenance.environment.host`): Missing host execution environment metadata: os, machine, python_version.
- **[`MISSING_ARTIFACT_MANIFEST`]** (`artifacts`): Report contains no artifact manifest or SHA-256 file integrity hashes.
- **[`EPHEMERAL_SOURCE_ARTIFACT`]** (`fea_cantilever_beam.inp_path`): Source artifact 'inp_path' points to unavailable ephemeral path '/home/runner/work/\_temp/cad-phase5/fea_cantilever_beam/cantilever_beam.inp' with no SHA-256 integrity hash.
- **[`EPHEMERAL_SOURCE_ARTIFACT`]** (`fea_cantilever_beam.dat_path`): Source artifact 'dat_path' points to unavailable ephemeral path '/home/runner/work/\_temp/cad-phase5/fea_cantilever_beam/cantilever_beam.dat' with no SHA-256 integrity hash.

## What Requires Human Review

- **[`SIMULATION_NOT_PHYSICAL`]** (`evidence_classification`): Simulated numerical result (NOT a physical hardware measurement). Must not be presented as empirical test-stand or flight-hardware data.
- **[`NO_REQUIRED_EVIDENCE_POLICY`]** (`policy`): No explicit required-evidence policy was supplied; Guardian audited only what the report declared and cannot prove omitted evidence was not required.
- **[`ENGINEERING_DOMAIN_REVIEW`]** (`engineering_review`): Human engineering review is required to validate boundary conditions, material properties, mesh adequacy, and fitness for intended use.

## Documented Limitations

- Read-only audit only: Guardian does not re-run solvers (CalculiX, OpenFOAM, etc.) or validate physics assumptions, boundary conditions, or mesh convergence.
- Offline-only checks: Guardian does not query GitHub/CI APIs to confirm that a recorded commit SHA or CI URL exists remotely.
- Unit checking relies on explicit unit metadata or recognized metric-key suffixes; custom unitless keys require human verification.
- Phase 1 has no LLM, no automated sign-off, and no authority to approve hardware, flight, or safety-critical decisions; qualified human engineering review is always required.
