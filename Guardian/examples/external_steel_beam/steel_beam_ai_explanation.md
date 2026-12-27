# GK Guardian Evidence-Grounded Explanation

> **Disclaimer:** The deterministic Guardian verification report is authoritative. This explanation is optional, read-only commentary and cannot change the verdict, the assessment axes, or the recorded evidence.

- **Explanation Status:** GROUNDED
- **Provider:** guardian-offline-deterministic

## Executive Summary

- Guardian's overall verdict is VERIFIED\_REQUIRES\_HUMAN\_REVIEW. Guardian found no blocking failures or missing evidence, but an engineer must still review the result. (Evidence: verdict)

## Assessment Breakdown

- Evidence integrity is PASSED. All 2 artifact audit entries passed local integrity verification. Matching hashes do not establish that the evidence set is complete. (Evidence: assessment:evidence\_integrity)
- Numerical consistency is PASSED. Independently recomputed 3 metric(s); values, units, tolerances, and claims are consistent. (Evidence: assessment:numerical\_consistency)
- Evidence completeness is COMPLETE. All requirements of the supplied policy, provenance checks, and referenced directory coverage are satisfied. (Evidence: assessment:evidence\_completeness)

## Recorded Evidence

- Provenance checks: git.commit\_sha=pass; ci.run\_url=missing; timestamp=pass; environment.host=pass; environment.solver=pass. (Evidence: provenance)
- Provenance field 'git.commit\_sha' has status pass. Valid 40-character git commit SHA (910b12672903). (Evidence: provenance:0)
- Provenance field 'ci.run\_url' has status missing. Missing CI run URL; execution cannot be traced to an auditable CI job. Declared optional by the supplied policy. (Evidence: provenance:1)
- Provenance field 'timestamp' has status pass. Valid timezone-aware timestamp recorded: 2026-12-27T00:06:15Z. (Evidence: provenance:2)
- Provenance field 'environment.host' has status pass. Host execution environment recorded: Linux (x86\_64), Python 3.13.5. (Evidence: provenance:3)
- Provenance field 'environment.solver' has status pass. Solver and version recorded: fea-structural-py 910b12672903. (Evidence: provenance:4)
- Benchmark 'simply\_supported\_steel\_beam' passed independent verification. (Evidence: benchmark:0)
- For benchmark 'simply\_supported\_steel\_beam', metric 'max\_bending\_stress\_mpa' (unit: 'MPa'), measured=24, analytical=24, recomputed\_error=0.0000%, tolerance=0.5000%; the independent check passed. (Evidence: metric:0:0)
- For benchmark 'simply\_supported\_steel\_beam', metric 'midspan\_deflection\_mm' (unit: 'mm'), measured=1.6, analytical=1.6, recomputed\_error=0.0000%, tolerance=0.5000%; the independent check passed. (Evidence: metric:0:1)
- For benchmark 'simply\_supported\_steel\_beam', metric 'support\_reaction\_kn' (unit: 'kN'), measured=10, analytical=10, recomputed\_error=0.0000%, tolerance=0.5000%; the independent check passed. (Evidence: metric:0:2)
- Artifact 'steel\_beam\_results.csv' (role 'results\_table') has status pass; expected SHA-256=bf13fe95c631fb155696aa08b6807ea1ea516d9b44a62d28db404463ac5ffd13; actual SHA-256=bf13fe95c631fb155696aa08b6807ea1ea516d9b44a62d28db404463ac5ffd13. (Evidence: artifact:0)
- Artifact 'steel\_beam\_spec.txt' (role 'input\_specification') has status pass; expected SHA-256=91a403827c8db5650285dbc07339e2489fe232dd6511c935e710f6a062cb2a21; actual SHA-256=91a403827c8db5650285dbc07339e2489fe232dd6511c935e710f6a062cb2a21. (Evidence: artifact:1)

## Caveats

- The recorded data origin is simulated. Simulated numerical result (NOT a physical hardware measurement). Must not be presented as empirical test-stand or flight-hardware data. (Evidence: data\_origin)
- The evidence is simulated only and does not constitute physical or experimental validation. (Evidence: data\_origin)

## Human Review Actions

- human\_review finding SIMULATION\_NOT\_PHYSICAL for 'evidence\_classification': Simulated numerical result (NOT a physical hardware measurement). Must not be presented as empirical test-stand or flight-hardware data. (Evidence: finding:human\_review:0; Findings: finding:human\_review:0 = SIMULATION\_NOT\_PHYSICAL)
- human\_review finding OPTIONAL\_PROVENANCE\_NOT\_SUPPLIED for 'provenance.ci.run\_url': Provenance field 'ci.run\_url' was not supplied; the explicit required-evidence policy declares this field optional. (Evidence: finding:human\_review:1; Findings: finding:human\_review:1 = OPTIONAL\_PROVENANCE\_NOT\_SUPPLIED)
- human\_review finding ENGINEERING\_DOMAIN\_REVIEW for 'engineering\_review': Human engineering review is required to validate boundary conditions, material properties, mesh adequacy, and fitness for intended use. (Evidence: finding:human\_review:2; Findings: finding:human\_review:2 = ENGINEERING\_DOMAIN\_REVIEW)
- Qualified human engineering review is required; this explanation is not an approval or sign-off. (Evidence: verdict)
- Guardian does not approve engineering decisions; qualified human engineering review is required. (Evidence: verdict)

## Missing Documentation and Evidence

- Optional documentation gap: human\_review finding OPTIONAL\_PROVENANCE\_NOT\_SUPPLIED for 'provenance.ci.run\_url': Provenance field 'ci.run\_url' was not supplied; the explicit required-evidence policy declares this field optional. Next evidence-audit step: Optionally supply this provenance field to improve traceability; the policy declares it optional. (Evidence: finding:human\_review:1; Findings: finding:human\_review:1 = OPTIONAL\_PROVENANCE\_NOT\_SUPPLIED)

## Contradictions

- None recorded by the deterministic verifier. (Evidence: verdict)

## Items Requiring Human Engineering Review

- human\_review finding SIMULATION\_NOT\_PHYSICAL for 'evidence\_classification': Simulated numerical result (NOT a physical hardware measurement). Must not be presented as empirical test-stand or flight-hardware data. Next evidence-audit step: Route this item to a qualified human engineer for review. (Evidence: finding:human\_review:0; Findings: finding:human\_review:0 = SIMULATION\_NOT\_PHYSICAL)
- human\_review finding OPTIONAL\_PROVENANCE\_NOT\_SUPPLIED for 'provenance.ci.run\_url': Provenance field 'ci.run\_url' was not supplied; the explicit required-evidence policy declares this field optional. Next evidence-audit step: Route this item to a qualified human engineer for review. (Evidence: finding:human\_review:1; Findings: finding:human\_review:1 = OPTIONAL\_PROVENANCE\_NOT\_SUPPLIED)
- human\_review finding ENGINEERING\_DOMAIN\_REVIEW for 'engineering\_review': Human engineering review is required to validate boundary conditions, material properties, mesh adequacy, and fitness for intended use. Next evidence-audit step: Route this item to a qualified human engineer for review. (Evidence: finding:human\_review:2; Findings: finding:human\_review:2 = ENGINEERING\_DOMAIN\_REVIEW)
- Guardian does not approve engineering decisions; qualified human engineering review is required. Next evidence-audit step: Route this item to a qualified human engineer for review. (Evidence: verdict)
