**UW students:** [UW Student Projects: Start Here](https://github.com/HelloblueAI/.github/blob/main/profile/UW-STUDENT-PROJECTS.md). Claim one listed issue. This repository is not flight-certified software. UW Bothell provides shared NVIDIA GPUs with at least 8 GB of VRAM for these student projects. Scheduling that access is coordinated with UW faculty.

[![CI/CD Pipeline](https://github.com/HelloblueAI/HelloblueGK/actions/workflows/ci.yml/badge.svg)](https://github.com/HelloblueAI/HelloblueGK/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
[![.NET 9.0](https://img.shields.io/badge/.NET-9.0-512BD4?style=flat&logo=.net&logoColor=white)](https://dotnet.microsoft.com/)
[![Line Coverage](https://img.shields.io/badge/line%20coverage-67.6%25-yellow)](https://github.com/HelloblueAI/HelloblueGK/actions/runs/45509735051)
[![Branch Coverage](https://img.shields.io/badge/branch%20coverage-66.9%25-yellow)](https://github.com/HelloblueAI/HelloblueGK/actions/runs/45509735051)
[![Tests](https://img.shields.io/badge/tests-1938%20passing-success)](https://github.com/HelloblueAI/HelloblueGK/actions/runs/45509735051)
[![Verification Scope](https://img.shields.io/badge/verification%20scope-documented-blue)](Docs/VERIFICATION_SCOPE.md)

<div align="center">

### HelloblueGK — Aerospace Engine Simulation Platform

<img src="Assets/Images/HB-NLP-Digital-Twin-Visualization.png" alt="HB-NLP concept visualization, not flight certified. The overlay shows declared values only: 3.5 MN thrust, 280 bar chamber pressure, 2.8 m nozzle length, LOX, CH4, alloy temperature limit 3800 K, nozzle temperature limit 3500 K, and a morphing nozzle." width="900"/>

**HB-NLP-Engine — digital twin visualization**

*Concept visualization, not flight certified.* The overlay shows values the engine declaration
contains: 3.5 MN thrust, 280 bar chamber pressure, 2.8 m nozzle length, LOX and CH4, and material
temperature limits of 3800 K for the chamber alloy and 3500 K for the nozzle composite. It does
not show a chamber temperature. Thrust here is a theoretical ceiling from ideal-rocket theory, not
a fired-engine result. That agreement is gated in [verification scope](Docs/VERIFICATION_SCOPE.md).

For a number this repository does stand behind, the
[nozzle solver](Physics/IdealRocketNozzle.cs) reproduces published specific impulse for Merlin 1D,
Raptor, RS-25, and RL10, including sea level and vacuum where a single public source pairs them.
Ideal theory stays above the published specific impulse and inside a 3% band. The original three
points land within about 1%.

</div>

A .NET 9 platform for rocket engine performance analysis, with a nozzle solver validated against
published flight-engine data and a CI verification gate checking selected DO-178C Level A
objectives within a narrowly declared verification boundary. An optional Python sidecar
([`Cad/`](Cad/README.md)) adds CAD geometry checks, meshing, and CalculiX FEA and OpenFOAM CFD
runs validated against three closed-form analytical benchmarks, with SHA-256 evidence bundles
published from CI. [GK Guardian](Guardian/README.md) (`Guardian/`) is a separate, read-only
module that audits those benchmark reports without trusting their own pass/fail flags.

> **Community Edition** (Apache 2.0) — reference platform for integration, research, and contribution.
> **Not certified flight software.** [OPEN_SOURCE_SCOPE.md](OPEN_SOURCE_SCOPE.md) is authoritative for
> tiers, warranties, and compliance boundaries.

---

## Start here

```bash
git clone https://github.com/HelloblueAI/HelloblueGK.git
cd HelloblueGK
dotnet restore HelloblueGK.sln
dotnet build HelloblueGK.sln
dotnet test Tests/HelloblueGK.Tests.csproj

cd WebAPI && dotnet run
# Open http://localhost:5000/swagger
```

| I want to… | Go to |
|------------|-------|
| **Know what is verified vs simulated** | [Docs/VERIFICATION_SCOPE.md](Docs/VERIFICATION_SCOPE.md) |
| **Understand what's public vs commercial** | [OPEN_SOURCE_SCOPE.md](OPEN_SOURCE_SCOPE.md) |
| **Set up locally** | [DEVELOPERS.md](DEVELOPERS.md) |
| **Understand the codebase** | [ARCHITECTURE.md](ARCHITECTURE.md) |
| **Read the API reference** | [API_DOCUMENTATION.md](API_DOCUMENTATION.md) |
| **Make a first PR** | [CONTRIBUTING.md](CONTRIBUTING.md) — docs and tests are the safe start |
| **Pick a starter task** | [good first issues](https://github.com/HelloblueAI/HelloblueGK/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22) |
| **Report a bug** | [Issue template](https://github.com/HelloblueAI/HelloblueGK/issues/new?template=bug_report.yml) |
| **Run the interactive demo** | [Docs/Project/DEMO.md](Docs/Project/DEMO.md) |
| **Deploy your own instance** | [Docs/Deployment/DEPLOY_TO_RENDER.md](Docs/Deployment/DEPLOY_TO_RENDER.md) |
| **Reproduce CI locally** | [Docs/Technical/TESTING_LOCALLY.md](Docs/Technical/TESTING_LOCALLY.md) |
| **Use the CAD and simulation sidecar** | [Docs/Technical/CAD_INTEGRATION.md](Docs/Technical/CAD_INTEGRATION.md) |
| **Reproduce the engineering benchmarks in a container** | [Docs/Technical/REPRODUCIBILITY.md](Docs/Technical/REPRODUCIBILITY.md) |
| **Audit a benchmark report with Guardian** | [Guardian/README.md](Guardian/README.md) |

---

## What is actually verified

This project draws a hard line between code whose behaviour is verified and code that produces
well-formed output for demonstration. The line is documented in
[VERIFICATION_SCOPE.md](Docs/VERIFICATION_SCOPE.md) and enforced in CI, because the difference is
not visible from a method signature.

### Nozzle performance, validated against flight engines

`IdealRocketNozzle` implements quasi-one-dimensional ideal rocket theory — characteristic
velocity, choked mass flow, the area–Mach relation and its numerical inverse, isentropic exit
conditions, and thrust as the momentum term plus the pressure term. Given published chamber
conditions and area ratios, it reproduces published specific impulse:

| Engine | Computed Isp | Published | Agreement |
|--------|-------------:|----------:|----------:|
| Merlin 1D, sea level | 284.2 s | 282 s | +0.8% |
| Raptor, sea level, 300 bar, area ratio 34 | 332.7 s | 330 s | +0.8% |
| RS-25, vacuum, 109% | 453.0 s | 452.3 s | +0.1% |
| RS-25, sea level, 109% | 373.8 s | 366 s | +2.1% |
| RL10A-4-2, vacuum | 456.4 s | 451 s | +1.2% |
| RL10B-2, vacuum, area ratio 285 | 474.1 s | 466.5 s | +1.6% |

The RS-25 vacuum-to-sea-level thrust ratio on the L3Harris specification sheet is 512,300 / 418,000
= 1.226. The ideal ratio at the same chamber pressure and area ratio is 1.212, 1.1% lower. Throat
area cancels, so this check does not invent a diameter. Each published number is stored with its
source in `Tests/Unit/Physics/PublishedNozzleReference.cs`. The build fails if the solver leaves
the 3% band or underpredicts a published specific impulse.

The tests additionally assert that ideal theory never *under*predicts a published specific impulse:
every loss the ideal model neglects reduces real performance, so underprediction would indicate an
error in the algebra rather than a conservative result. `IdealRocketNozzle.cs`,
`EngineOperatingPoint.cs`, and `NozzleFlowSolver.cs` are at 100% line and 100% branch coverage.

The nozzle relations come from Sutton & Biblarz, *Rocket Propulsion Elements*, 9th ed., ch. 3 and 5,
and NASA SP-8120. Each engine number cites its own source in `PublishedNozzleReference.cs`.

**Not claimed:** this is a one-dimensional equilibrium model, not a flow solver. It says nothing
about combustion stability, boundary layers, flow separation, nozzle heat transfer, or off-design
transients.

### A narrow DO-178C objective gate that can fail the build

[`Tools/CertificationGate`](Tools/CertificationGate) runs in CI against a declared
boundary in [`certification-boundary.json`](Certification/Artifacts/certification-boundary.json).
Passing it does not mean this repository is DO-178C Level A verified.
It verifies statement and decision coverage, MC-DC with recorded independence pairs, and
requirements traceability from requirement through design and code to a passing test — then fails
the build if any objective regresses.

The boundary is deliberately narrow: a small set of files the project genuinely meets, rather than
a claim over the whole repository. What a passing gate does and does not establish is recorded in
the artifact itself.

### Coverage floors enforced per directory

[`coverage-floors.json`](Certification/Artifacts/coverage-floors.json) sets minimum line and branch
coverage per directory, checked in CI from the measured report. Those floors are minimums.
[Main CI run 45509735051](https://github.com/HelloblueAI/HelloblueGK/actions/runs/45509735051)
passed **1,938** tests in `Tests/HelloblueGK.Tests.csproj`, with 67.6% line coverage and 66.9%
branch coverage.

### What is simulation scaffolding

The legacy `AdvancedCFDSolver` and `AdvancedStructuralSolver` read chamber pressure and still
produce schematic fields, not a flow solution or a finite-element analysis. The CFD pressure
field uses the operating point's specific-heat ratio when the model carries one. `AdvancedThermalSolver`
reads chamber temperature and still produces a schematic conduction estimate, not a heat-transfer
solution. Several generative and orchestration methods return constants after
`Task.Delay`. None of it is verified engineering, and no result it produces should be cited as an
analysis of a physical system. Each case is named in
[VERIFICATION_SCOPE.md](Docs/VERIFICATION_SCOPE.md).

### CAD and simulation sidecar (Phases 1–5.1)

[`Cad/`](Cad/README.md) is an optional, isolated Python 3.12+ sidecar. It does not replace the
.NET solvers or the Web API, and it does not model the HB-NLP concept engine. Setup, commands,
and limitations are in [CAD_INTEGRATION.md](Docs/Technical/CAD_INTEGRATION.md).

| Phase | What the sidecar does |
|-------|-----------------------|
| 1 | CadQuery geometry: builds, exports, reimports, and validates a 50 mm calibration cube (STEP and STL) |
| 2 | STL mesh validation — watertightness, manifold edges, consistent winding, signed volume, and bounding box — plus optional headless FreeCAD CLI conversion between STEP, STL, and FCStd |
| 3 | Gmsh meshing to `.msh` or CalculiX `.inp`, and CalculiX (`ccx`) solver checks |
| 4 | OpenFOAM (`blockMesh` + `icoFoam`) CFD smoke checks and headless ParaView (`pvpython`) dataset inspection |
| 5 | Three closed-form analytical FEA/CFD benchmarks (below) |
| 5.1 | Provenance, SHA-256 artifact manifests, and public Markdown reports for those benchmarks |

The [`CAD Tests`](.github/workflows/cad-tests.yml) workflow runs on `ubuntu-24.04`, installs
Gmsh, CalculiX, OpenFOAM, and ParaView from apt, and fails if any CAD test is skipped or none
run. On [`main` at `6ba443d`](https://github.com/HelloblueAI/HelloblueGK/actions/runs/52013039906)
it ran **115** CAD tests with 0 failures and 0 skipped.

### Analytical benchmarks and reproducible evidence (Phases 5 and 5.1)

Phase 5 compares CalculiX and OpenFOAM results with closed-form solutions. The figures below are
from the `phase5-benchmark-evidence` artifact of
[CAD Tests run 52013039906](https://github.com/HelloblueAI/HelloblueGK/actions/runs/52013039906)
on `main` (`6ba443d`). All three benchmarks are simulated results, not physical measurements.

| Benchmark | Solver and mesh | Check | Relative error | Tolerance |
|-----------|-----------------|-------|---------------:|----------:|
| Uniaxial tension bar | CalculiX `C3D8`, 99 nodes / 40 elements | Axial elongation | 0.000005% | <= 1.0% |
| | | Lateral Poisson contraction | 0.00003% | <= 1.0% |
| Slender cantilever beam under tip shear | CalculiX `C3D20R`, 321 nodes / 40 elements | Tip deflection: measured 1.51574 mm vs. Timoshenko analytical 1.52678 mm | 0.723% | <= 5.0% |
| 2D planar Poiseuille channel flow | OpenFOAM `blockMesh` + `icoFoam`, 800 cells, Re = 10; dataset inspected with ParaView `OpenFOAMReader` | Centerline velocity | 0.498% | <= 5.0% |
| | | Pressure gradient | 0.497% | <= 5.0% |
| | | Velocity profile L2 error | 0.232% | <= 5.0% |

Phase 5.1 records how each run was produced. `phase5-benchmarks --evidence-json ... --report-md ...`
writes `phase5-evidence.json` (schema `1.0.0`) with the commit SHA and ref, CI run link, UTC
timestamp, host environment, solver versions, the benchmark results, and a SHA-256 manifest of
the generated `.inp`, `.dat`, and OpenFOAM case files. `phase5-report --verify-dir` re-checks
those hashes against the files on disk. In `CAD Tests`, the Markdown report is appended to
`$GITHUB_STEP_SUMMARY`, and the evidence directory is uploaded as the
`phase5-benchmark-evidence` artifact with 30-day retention. That run's manifest lists 16
artifacts.

### GK Guardian (Phase 1)

[GK Guardian](Guardian/README.md) is an independent, read-only, offline verification module. It
uses only the Python standard library, imports nothing from `hellobluegk_cad`, uses no LLM, and
accepts generic JSON reports, raw Phase 5 benchmark JSON, and Phase 5.1 evidence bundles, so it
is not tied to one simulation provider.

Guardian recomputes each relative error and pass/fail result itself instead of trusting the
report's `ok: true`. It flags missing evidence, inconsistent values, missing units, and source
artifacts that are unavailable (for example, paths left in a CI runner's temporary directory).
It classifies a report as simulated or a physical measurement, and audits provenance: commit
SHA, CI run URL, timestamp, execution environment, and SHA-256 artifact integrity. It writes
JSON and Markdown reports split into what passed, what failed, what is missing, and what needs
human review.

The first demonstration runs Guardian on the raw Phase 5 cantilever beam JSON,
[`Guardian/examples/cantilever_beam_phase5_ci.json`](Guardian/examples/cantilever_beam_phase5_ci.json).
The [generated report](Guardian/examples/cantilever_beam_guardian_report.md) has verdict
`INCOMPLETE_EVIDENCE`: the recomputed tip-deflection error (0.7231%) is within the 5% tolerance
and agrees with `ok: true`, but the raw JSON carries no explicit evidence type, commit SHA, CI
run URL, timestamp, host environment, or artifact hashes, and its `.inp` and `.dat` paths point
to ephemeral CI directories. Guardian reports 4 checks passed, 0 failed, 8 missing, and 2 items
for human review.

The [`Guardian Tests`](.github/workflows/guardian-tests.yml) workflow runs the Guardian suite
and fails on any skipped test; the suite has 27 tests. The same workflow reruns the cantilever
demonstration and requires exit code 2 (`INCOMPLETE_EVIDENCE`) and a report identical to the
checked-in example.

### Validation boundaries

| Verified today | Not verified |
|----------------|--------------|
| Nozzle specific impulse against published flight-engine data, inside a 3% band | Full-engine 3D turbulent or compressible CFD |
| A narrow DO-178C objective gate over a declared set of files | Coupled structural-thermal engine simulations |
| Per-directory line and branch coverage floors | Physical hardware, test-stand, or hot-fire measurements |
| Three closed-form analytical FEA/CFD benchmarks in CI, with SHA-256 evidence bundles | Agreement of those benchmarks with any real engine component |
| Deterministic, offline Guardian checks of reported numbers, units, provenance, and artifact hashes | Automated engineering, safety, or flight certification sign-off |

Guardian checks that a report is internally consistent and traceable. It does not rerun solvers,
judge boundary conditions, material models, or mesh convergence, or confirm remotely that a
recorded commit or CI run exists. A passing benchmark or Guardian verdict still requires review
by a qualified engineer.

---

## Engine reference models

Published parameters for engines used as validation references and design comparisons.

| Engine | Thrust | Isp | Chamber pressure | Propellant | What the row is |
|--------|-------:|----:|-----------------:|------------|-----------------|
| **Raptor** | 2,200 kN | 330 s | 300 bar | Methane/LOX | Reference model. Isp is a validation point; thrust is not, because no throat area is published with it |
| **Merlin 1D** | 845 kN | 282 s | 97 bar | RP-1/LOX | Sea-level reference. Thrust is the published sea-level figure; the nozzle check uses Isp, not thrust |
| **RS-25** | 1,860 kN sea level | 452 s vacuum | 206 bar | Hydrogen/LOX | Two operating points. Do not read this row as one condition |
| **RL10A-4-2** | 22,300 lbf vacuum | 451 s vacuum | 610 psi | Hydrogen/LOX | Vacuum reference. The nozzle check uses Isp, not thrust |
| **RL10B-2** | 24,750 lbf vacuum | 466.5 s vacuum | 644 psia | Hydrogen/LOX | Vacuum reference, area ratio 285. The nozzle check uses Isp, not thrust |
| **HB-NLP-REV-001** | 3,500 kN | 351.5 s | 280 bar | Methane/LOX | Idealized concept. These are theoretical ceilings, not fired-engine performance |

The flight-engine specific impulses above are the validation points. HB-NLP-REV-001 has not been
built or fired. Its thrust and specific impulse are the ideal-rocket ceiling at the declared
chamber pressure and area ratio, and they are not a prediction of a real engine. The schematic
CFD, thermal, and structural solvers are not part of this table and are not a hardware-performance
claim.

---

## Platform capabilities

| Area | What exists | Verification status |
|------|-------------|---------------------|
| **Nozzle performance** | Ideal rocket theory solver, input-driven | Validated against the published points in `PublishedNozzleReference`; the build fails outside the band |
| **Certification workflows** | Requirements traceability, problem reporting, configuration management, test coverage, formal code review — with REST APIs and persistence | 91.5% line coverage; gates fail closed on placeholder or unverified evidence |
| **Reinforcement learning** | Q-learning controller for engine parameter tuning | Bellman backup, reward shaping, and action dynamics pinned by tests |
| **Aerospace readiness** | Mission-level classification and compliance scoring | Decision logic tested; scores derive from fixed inputs, not measurements |
| **Web API** | ASP.NET Core 9, JWT auth, API versioning, rate limiting, Swagger, PostgreSQL | 61.4% line coverage |
| **Multi-physics solvers** | Schematic CFD, structural, and thermal fields | They read an operating point and still are not a flow solution, a finite-element analysis, or a heat-transfer solution. Not a hardware-performance claim |
| **Digital twin / generative design** | Interfaces and orchestration | Simulation scaffolding |
| **CAD and simulation sidecar** | `Cad/`: CadQuery calibration geometry, STL mesh validation, optional FreeCAD CLI, Gmsh, CalculiX, OpenFOAM, ParaView | Installation and smoke checks in `CAD Tests`; three analytical benchmarks validated (see above) |
| **Benchmark evidence** | Phase 5.1 provenance bundle, SHA-256 artifact manifest, CI Markdown report | Records how a run was produced; does not independently recompute results |
| **GK Guardian** | `Guardian/`: read-only, offline evidence audit | Deterministic checks tested on correct, incomplete, corrupted, and contradictory reports; no engineering sign-off |

---

## Certification workflow APIs

Reference tooling that **supports** aerospace software lifecycle practices. This is not certified
flight software and does not replace a qualification program.

```
/api/v1/certification/requirements     requirements → design → code → test traceability
/api/v1/certification/problem-reports  formal problem report tracking
/api/v1/certification/configuration    baseline and change management
/api/v1/certification/test-coverage    coverage and MC-DC tracking
/api/v1/certification/code-reviews     formal review workflow
```

These systems fail closed. A baseline cannot be approved by the person who created it, evidence
naming a placeholder such as `n/a` or `TBD` does not satisfy a gate, and a requirement cannot be
marked verified against a test that has not passed.

Details: [Certification/README.md](Certification/README.md) ·
[API Quick Start](Certification/API_QUICK_START.md) ·
[Progress](Certification/CERTIFICATION_PROGRESS.md)

**Design targets**, achieved only through your organization's own qualification program:
DO-178C-oriented and NASA NPR 7150.2-oriented workflows. Export-controlled programs require
separate legal review.

---

## Architecture

```
WebAPI (ASP.NET Core 9)      auth, versioning, rate limiting, Swagger
      │
      ├── Certification/     RTM, problem reports, config management, coverage, reviews
      ├── Physics/           nozzle solver (validated), CFD/structural/thermal (scaffolding)
      ├── Aerospace/         engine models, compliance and readiness assessment
      ├── AI/                reinforcement learning, generative design scaffolding
      ├── Core/              telemetry, health, configuration, performance services
      └── Models/            shared domain types

Tools/CertificationGate      DO-178C Level A gate, runs in CI

Cad/                         optional Python sidecar: CadQuery, mesh validation, Gmsh,
                             CalculiX FEA, OpenFOAM CFD, ParaView, Phase 5/5.1 benchmarks
Guardian/                    independent read-only evidence verifier (Python stdlib, no LLM)
```

Full description, including the optional geometry-integration boundary:
[ARCHITECTURE.md](ARCHITECTURE.md).

---

## Hosted reference

**Base URL:** [hellobluegk.onrender.com](https://hellobluegk.onrender.com)

| Endpoint | Auth | Purpose |
|----------|------|---------|
| `/Health` | none | liveness |
| `/Health/detailed` | bearer token | component detail |
| `/Health/engine` | bearer token | engine subsystem status |
| `/metrics` | bearer token | Prometheus exposition |
| `/swagger` | authenticated | interactive API browser |

Swagger requires authentication rather than being publicly readable. To configure that in your own
deployment, including optional OpenID Connect, see
[SWAGGER_ACCESS.md](Docs/Deployment/SWAGGER_ACCESS.md). `/Health` is the only unauthenticated
endpoint.

This is a reference deployment, not an open sandbox — registration is disabled. Clone and run your
own instance if you need one you control.

```bash
curl https://hellobluegk.onrender.com/Health

# Authenticated calls use a bearer token from /api/v1/Auth/login
curl https://hellobluegk.onrender.com/api/v1/engines \
  -H "Authorization: Bearer YOUR_TOKEN"
```

Full endpoint reference: [API_DOCUMENTATION.md](API_DOCUMENTATION.md).

---

## Testing

```bash
dotnet test Tests/HelloblueGK.Tests.csproj                        # full project: 1,938 tests on main CI run 45509735051
dotnet test --filter Category=Integration                         # 7 tests, a subset of that run
dotnet test --filter Category=Performance                         # 10 tests, a subset of that run
dotnet test --filter 'FullyQualifiedName~IdealRocketNozzleTests'  # nozzle validation
```

The 1,938 count is the unfiltered `Tests/HelloblueGK.Tests.csproj` run in
[main CI run 45509735051](https://github.com/HelloblueAI/HelloblueGK/actions/runs/45509735051):
1,938 passed, 0 failed. The integration and performance commands rerun subsets of that same
project. `Integration` and `Performance` are the only category traits defined, so other
`Category=` filters match nothing and pass while running zero tests.

The Python sidecar and Guardian have their own workflows:

```bash
PYTHONPATH=Cad/src .venv/bin/python -m unittest discover -s Cad/tests -v   # 115 tests in CAD Tests on main 6ba443d
PYTHONPATH=Guardian/src python3 -m unittest discover -s Guardian/tests -v  # 27 tests
```

The CAD suite needs the `cad` extra and, for the solver checks, the system tools installed by
[`cad-tests.yml`](.github/workflows/cad-tests.yml); calibration cases skip when CadQuery is
absent locally, but CI fails on any skip. Guardian needs only Python 3.12 or newer.

Coverage and the certification gate run in the **Build and Test** job, which is a required check on
`main` — the gate and the floors can fail a merge. To reproduce the full pipeline locally, see
[TESTING_LOCALLY.md](Docs/Technical/TESTING_LOCALLY.md).

---

## Deployment

```bash
docker build -t hellobluegk:latest -f Docker/Dockerfile .
docker run -p 8080:8080 -e Jwt__Key="a-secret-of-at-least-32-characters" hellobluegk:latest
# http://localhost:8080/swagger
```

Set `DATABASE_URL` and `Jwt__Key` from the environment; never commit secrets. Render is the supported
path and is described in [DEPLOY_TO_RENDER.md](Docs/Deployment/DEPLOY_TO_RENDER.md), with database
setup in [RENDER_POSTGRESQL_SETUP.md](Docs/Deployment/RENDER_POSTGRESQL_SETUP.md). The deployed
service builds `Docker/Dockerfile.render`; the plain `Docker/Dockerfile` above is the local
equivalent. A generic Kubernetes manifest (`k8s-deployment.yaml`) is included as an illustrative
example with placeholder hostnames and minimal resources; it is not exercised by CI.

---

## Security

Bearer-token authentication with issuer and audience validation, request rate limiting and body-size
guards, input validation, security headers, and CORS restricted by configuration.

CodeQL analyses C#, Python, and the workflows themselves, and GitGuardian scans every pull request
for committed secrets. A required **Security Scan** job fails the build on a known-vulnerable NuGet
package, and a scheduled daily audit repeats that check and reports deprecated packages.

`main` requires passing **Build and Test**, **Integration Tests**, **Code Quality Checks**, and
**Security Scan**, plus code-owner review, linear history, and resolved conversations.

Report vulnerabilities per [SECURITY.md](SECURITY.md) — please do not open a public issue.
Industry-standard patterns are used throughout; the Community Edition makes no FIPS or formal
accreditation claim.

---

## Project identity

**HelloblueGK** is an independent open-source project maintained by [Helloblue](https://helloblue.ai).
It is **not** a fork of, affiliated with, or endorsed by [LEAP 71's PicoGK](https://github.com/leap71/PicoGK)
geometry kernel, and it does not vendor PicoGK source.

| Question | Answer |
|----------|--------|
| Is this PicoGK? | No — different product and maintainer. |
| Is this a fork of `leap71/PicoGK`? | No — separate repository and codebase. |
| Clone folder name | Use `HelloblueGK`. See [DEVELOPERS.md](DEVELOPERS.md). |
| Future geometry integration | Optional; may reference PicoGK as an external library later. See [ARCHITECTURE.md](ARCHITECTURE.md#optional-geometry-integration-picogk). |

### Product tiers

| Tier | Available | Notes |
|------|-----------|-------|
| **Community Edition** | This repository | Apache 2.0 — APIs, reference code, tests, docs |
| **Hosted Platform** | [hellobluegk.onrender.com](https://hellobluegk.onrender.com) | Reference deployment; auth required, no open signup |
| **Enterprise / Certification** | Commercial | Formal compliance packages, SLAs, production support — **not in this repository** |

Production certification evidence and export-controlled data are not published here.

---

## Contributing

New contributors are welcome, and a first PR does not need to touch certification or security
gates. [CONTRIBUTING.md](CONTRIBUTING.md) describes the first-hour path and how review works.

- [Good first issues](https://github.com/HelloblueAI/HelloblueGK/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22)
- [Discussions](https://github.com/HelloblueAI/HelloblueGK/discussions) — questions before you write code
- [Issues](https://github.com/HelloblueAI/HelloblueGK/issues) — bugs and features
- [Code of Conduct](CODE_OF_CONDUCT.md)

---

## Further documentation

| Document | Contents |
|----------|----------|
| [Docs/VERIFICATION_SCOPE.md](Docs/VERIFICATION_SCOPE.md) | Verified engineering versus simulation scaffolding |
| [Docs/Technical/TECHNICAL_LIMITATIONS_AND_ROADMAP.md](Docs/Technical/TECHNICAL_LIMITATIONS_AND_ROADMAP.md) | Known limitations and development roadmap |
| [Docs/Technical/VALIDATION_AND_BENCHMARKS.md](Docs/Technical/VALIDATION_AND_BENCHMARKS.md) | Validation results and benchmark data |
| [Docs/Technical/CAD_INTEGRATION.md](Docs/Technical/CAD_INTEGRATION.md) | CAD sidecar setup, phases 1–5.1, benchmarks, and evidence bundles |
| [Docs/Technical/REPRODUCIBILITY.md](Docs/Technical/REPRODUCIBILITY.md) | Container build, one-command benchmark reproduction, and light-clone policy |
| [Cad/README.md](Cad/README.md) | Scope of the optional CAD sidecar |
| [Guardian/README.md](Guardian/README.md) | GK Guardian checks, CLI exit codes, and limitations |
| [Guardian/examples/cantilever_beam_guardian_report.md](Guardian/examples/cantilever_beam_guardian_report.md) | Guardian report for the Phase 5 cantilever beam JSON |
| [Docs/Design/AdvancedCFDSolver.md](Docs/Design/AdvancedCFDSolver.md) | Design description for a unit inside the certification boundary |
| [Docs/README.md](Docs/README.md) | Index of all documentation |
| [.github/CONFIGURATION.md](.github/CONFIGURATION.md) | CI workflows, templates, and what CI enforces on a PR |

---

## License

Apache License 2.0 — see [LICENSE](LICENSE). You may use, modify, and distribute this software,
including commercially, provided you retain the copyright and license notices and state significant
changes. It is provided "as is", without warranties or conditions of any kind.

Nothing in this repository constitutes a certification, airworthiness approval, or regulatory
finding. Users are responsible for their own qualification programs and for compliance with
ITAR, EAR, and other applicable regulations.

---

## Acknowledgments

- **SpaceX** for published Raptor and Merlin engine specifications
- **NASA** for published RS-25 performance data and the NPR 7150.2 software engineering requirements
- **RTCA** for DO-178C, the basis of the objectives checked inside the declared verification boundary
- **Sutton & Biblarz** for *Rocket Propulsion Elements*, the source of the nozzle relations
- **The .NET and open-source communities** for the tooling this platform is built on

<div align="center">

**[Helloblue, Inc.](https://helloblue.ai) · HB-NLP Research Lab**

</div>
