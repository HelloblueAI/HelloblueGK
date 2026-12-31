# Optional CAD integration

HelloblueGK remains a .NET 9 simulation and Web API platform. CadQuery is an
optional local sidecar for neutral geometry checks. It does not compute thrust,
specific impulse, or any other engine performance figure. The validated nozzle
path is still [`Physics/IdealRocketNozzle.cs`](../../Physics/IdealRocketNozzle.cs).

Phase 1 uses a 50 mm calibration cube. Phase 2 adds STL mesh geometry/topology
validation and optional headless FreeCAD CLI interoperability. Phase 3 adds
optional Gmsh mesh generation and CalculiX solver installation checks. No phase
exports the concept engine.

## What this is not

- Not manufacturing CAD for HB-NLP-REV-001
- Not a replacement for the Blender visualization in [`Visualization/Blender/`](../../Visualization/Blender/README.md)
- Not CFD, FEA, or a heat-transfer analysis
- Not a reason to enable unrestricted FreeCAD Python execution

## CadQuery environment

Python 3.12 or newer is required. Do not install CadQuery system-wide. Use a
repository virtual environment.

### Linux

```bash
# From the repository root
uv venv .venv
uv sync --extra cad
.venv/bin/python -m hellobluegk_cad detect
.venv/bin/python -m hellobluegk_cad calibrate --output Cad/output
```

If `uv` is not installed, create the environment with Python 3.12:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e ".[cad]"
```

### Windows

```powershell
uv venv .venv
uv sync --extra cad
.\.venv\Scripts\python.exe -m hellobluegk_cad detect
.\.venv\Scripts\python.exe -m hellobluegk_cad calibrate --output Cad\output
```

Without `uv`:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[cad]"
```

The interpreter can also be named explicitly:

```bash
export HELLOBLUEGK_CAD_PYTHON="$PWD/.venv/bin/python"
export HELLOBLUEGK_CAD_OUTPUT="$PWD/Cad/output"
```

Do not put a personal absolute path into source files.

## Commands

| Command | Purpose |
|---------|---------|
| `python -m hellobluegk_cad detect` | Report whether CadQuery and OCP import |
| `python -m hellobluegk_cad calibrate --output DIR` | Build, export, reimport, and validate the 50 mm cube (STEP + STL mesh) |
| `python -m hellobluegk_cad validate-mesh FILE.stl [--expected-bbox X Y Z] [--expected-volume V]` | Validate a binary or ASCII STL mesh for watertightness, manifoldness, normals, and tolerances |
| `python -m hellobluegk_cad freecad-detect` | Report whether a headless FreeCAD CLI binary is available |
| `python -m hellobluegk_cad freecad-convert IN OUT` | Convert between STEP (`.step`/`.stp`), STL (`.stl`), and FCStd (`.fcstd`) via headless FreeCAD CLI |
| `python -m hellobluegk_cad convert --kind length --value 50 --source mm --target m` | Convert units |
| `python -m hellobluegk_cad gmsh-detect` | Report whether the Gmsh CLI is available and its version |
| `python -m hellobluegk_cad gmsh-mesh IN OUT [--dim 2\|3] [--clmax SIZE]` | Mesh STEP, BREP, or STL into `.msh` (Gmsh 2.2) or CalculiX `.inp` |
| `python -m hellobluegk_cad calculix-detect` | Report whether the CalculiX solver (`ccx`) is available and its version |
| `python -m hellobluegk_cad calculix-solve FILE.inp [--output DIR]` | Run CalculiX on a deck and check the log, `.dat`, and `.frd` outputs |
| `python -m hellobluegk_cad calculix-smoke --output DIR` | Solve a built-in single-element unit-cube deck and check displacements |
| `python -m hellobluegk_cad phase3-smoke --output DIR` | Detect Gmsh and CalculiX, mesh the calibration cube, and run the CalculiX smoke deck |

Successful calibration writes `calibration_cube_50mm.step` and
`calibration_cube_50mm.stl` under the chosen output directory and validates
the exported STL mesh as watertight, manifold, and outward-oriented. Those
files are generated artifacts and are gitignored.

## Tests

```bash
# Python sidecar tests. Calibration cases skip if CadQuery is absent.
PYTHONPATH=Cad/src .venv/bin/python -m unittest discover -s Cad/tests -v

# Existing .NET suite, including the CAD sidecar checks
dotnet test Tests/HelloblueGK.Tests.csproj --filter "FullyQualifiedName~CadQueryCalibrationTests"
```

The xUnit checks look for `HELLOBLUEGK_CAD_PYTHON`, then `.venv`, then
`python3` or `python`. If CadQuery is missing, detection must report
`CADQUERY_MISSING`. The cube pipeline runs only when CadQuery imports.

## Blender connectivity

The existing Blender scene is a concept visualization, not CAD. Leave
`Visualization/Blender/HelloblueGK3D.blend` unchanged.

A live MCP session can be checked with the Blender MCP status and scene
inspection tools. That inspection is read-only: do not run the generator
script, because it clears the current file.

Blender 5.2.2 or newer is required to open the saved visualization. The
`blender` command does not need to be on `PATH` for the .NET build.

## FreeCAD connectivity

FreeCAD is optional and is not required to build or test the .NET solution.
Headless CLI interoperability (`freecad-detect` and `freecad-convert`) looks
for `HELLOBLUEGK_FREECAD_CMD` or `freecadcmd` / `FreeCADCmd` / `freecad` on
`PATH` and fails cleanly with `FREECAD_NOT_FOUND` when absent.

When a FreeCAD MCP session is used:

1. Keep the MCP server in restricted mode.
2. Confirm RPC health with the status tool before any document operation.
3. Do not enable unrestricted Python execution.
4. Do not change MCP security permissions from this repository.

## Gmsh and CalculiX (Phase 3)

Gmsh and CalculiX are optional system tools. They are not Python packages and
are not installed by `uv sync`. The `CAD Tests` workflow installs both from apt
on `ubuntu-latest` (`gmsh` and `calculix-ccx`) and runs the Phase 3 smoke check.

### Linux

```bash
sudo apt-get update
sudo apt-get install -y --no-install-recommends gmsh calculix-ccx
```

Debian 13 (trixie) does not ship the `calculix-ccx` binary package. Install
CalculiX from another source there, or point the sidecar at the solver with
`HELLOBLUEGK_CCX_CMD`.

The binaries can be named explicitly:

```bash
export HELLOBLUEGK_GMSH_CMD="/usr/bin/gmsh"
export HELLOBLUEGK_CCX_CMD="/usr/bin/ccx"
```

### Verification

```bash
python -m hellobluegk_cad gmsh-detect
python -m hellobluegk_cad calculix-detect
python -m hellobluegk_cad calibrate --output Cad/output
python -m hellobluegk_cad gmsh-mesh Cad/output/calibration_cube_50mm.step Cad/output/calibration_cube_50mm.msh
python -m hellobluegk_cad gmsh-mesh Cad/output/calibration_cube_50mm.step Cad/output/calibration_cube_50mm.inp
python -m hellobluegk_cad calculix-smoke --output Cad/output/calculix
python -m hellobluegk_cad phase3-smoke --output Cad/output/phase3
```

`gmsh-mesh` defaults to a 3D volume mesh for STEP and BREP and a 2D surface
mesh for STL, because an STL file has no solid to tetrahedralize. A requested
3D mesh with no volume elements fails with `GMSH_VOLUME_MESH_MISSING`. The
result reports node and element counts, element types, and the Gmsh quality
histogram when Gmsh prints one.

CalculiX can exit with status 0 after printing `*ERROR`, so `calculix-solve`
accepts a run only when the log contains `Job finished`, contains no `*ERROR`,
and non-empty `.dat` and `.frd` files were written. `calculix-detect` reads the
version text from `ccx -v`, which exits non-zero even when the install is fine.

The CalculiX smoke deck is one C3D8 unit cube. It checks that the solver runs
and writes displacements. It is not a benchmark; benchmark validation is Phase 5.
Gmsh `.inp` output also contains line (`T3D2`) and surface (`CPS3`) elements, so
it is reported as a mesh and is not fed straight into the solver.

## OpenFOAM and ParaView (Phase 4)

OpenFOAM (CFD meshing and solver) and ParaView (headless dataset inspection and
visualization) are optional system tools. They are not Python packages and are
not installed by `uv sync`. The `CAD Tests` workflow runs on `ubuntu-24.04`, installs them from apt
(`openfoam`, `paraview`, and `python3-paraview`), and runs the Phase 4 smoke
check.

### Linux

```bash
sudo apt-get update
sudo apt-get install -y --no-install-recommends openfoam paraview python3-paraview
```

Debian and Ubuntu package OpenFOAM dictionaries under `/usr/share/openfoam/etc`.
The sidecar automatically discovers `WM_PROJECT_DIR` from `HELLOBLUEGK_OPENFOAM_DIR`,
`WM_PROJECT_DIR`, `/usr/share/openfoam`, `/usr/lib/openfoam/openfoam*`, or
`/opt/openfoam*`. Executables can also be overridden explicitly:

```bash
export HELLOBLUEGK_OPENFOAM_DIR="/usr/share/openfoam"
export HELLOBLUEGK_BLOCKMESH_CMD="/usr/bin/blockMesh"
export HELLOBLUEGK_ICOFOAM_CMD="/usr/bin/icoFoam"
export HELLOBLUEGK_PVPYTHON_CMD="/usr/bin/pvpython"
export HELLOBLUEGK_PARAVIEW_CMD="/usr/bin/paraview"
```

### Verification

```bash
python -m hellobluegk_cad openfoam-detect
python -m hellobluegk_cad paraview-detect
python -m hellobluegk_cad openfoam-smoke --output Cad/output/openfoam
python -m hellobluegk_cad paraview-smoke
python -m hellobluegk_cad paraview-inspect Cad/output/openfoam/cavity_smoke/case.foam
python -m hellobluegk_cad phase4-smoke --output Cad/output/phase4
```

`openfoam-smoke` builds a minimal 4x4x1 2D lid-driven cavity with `blockMesh`
and runs 5 time steps of `icoFoam`, verifying clean `End` markers, no
`FOAM FATAL ERROR`, and non-empty `U` and `p` fields in the final time
directory. `paraview-inspect` runs `pvpython` (or `pvbatch`) headlessly with
`QT_QPA_PLATFORM=offscreen` to verify cells, points, bounds, timesteps, and
field names without requiring an X11 display.

This is an installation and execution smoke check only; physics benchmark
validation is Phase 5.

## Simulation Validation Benchmarks (Phase 5)

Phase 5 validates the installed CalculiX, OpenFOAM, and ParaView toolchain
against closed-form analytical elasticity and laminar fluid mechanics solutions.
Every benchmark reports structured JSON with `measured`, `analytical`,
`relative_error`, `tolerance`, solver version, mesh counts, and runtime.

### Benchmarks and Governing Equations

1. **FEA — Uniaxial Tension Bar (CalculiX `C3D8`, 40 elements, 99 nodes)**
   - Bar dimensions: $L = 100\text{ mm}$, $W = 10\text{ mm}$, $H = 10\text{ mm}$ ($A = 100\text{ mm}^2$); steel $E = 210000\text{ MPa}$, $\nu = 0.3$; tensile load $F = 10000\text{ N}$.
   - Analytical elasticity solution:
     - Axial elongation: $\delta_x = \frac{F L}{E A}$
     - Lateral Poisson contraction: $\delta_y = -\nu \frac{F}{E A} W$, $\delta_z = -\nu \frac{F}{E A} H$
   - Default tolerance: $\le 1.0\%$ relative error on all three displacement components.

2. **FEA — Slender Cantilever Beam under Tip Shear (CalculiX `C3D20R`, 40 elements, 321 nodes)**
   - Beam dimensions: $L = 200\text{ mm}$, $b = 10\text{ mm}$, $h = 10\text{ mm}$ ($L/h = 20$, $I = b h^3 / 12$); steel $E = 210000\text{ MPa}$, $\nu = 0.3$, $G = E / [2(1 + \nu)]$; downward tip shear $P = 100\text{ N}$.
   - Analytical Timoshenko beam tip deflection ($\kappa = 5/6$ for rectangular cross-section):
     - $\delta_{\text{tip}} = \frac{P L^3}{3 E I} + \frac{P L}{\kappa G A}$
   - Default tolerance: $\le 5.0\%$ relative error on tip deflection.

3. **CFD — 2D Planar Poiseuille Channel Flow (OpenFOAM `blockMesh` + `icoFoam`, 800 cells, ParaView cross-verified)**
   - Channel dimensions: $L = 0.40\text{ m}$, $H = 0.02\text{ m}$ ($L/H = 20$); kinematic viscosity $\nu = 10^{-3}\text{ m}^2/\text{s}$; mean inlet velocity $U_{\text{mean}} = 0.5\text{ m/s}$ ($\text{Re} = 10.0$, laminar).
   - Analytical fully developed Navier-Stokes solution:
     - Parabolic profile: $u(y) = u_{\max} \left(1 - \left(\frac{y - H/2}{H/2}\right)^2\right)$, with $u_{\max} = \frac{3}{2} U_{\text{mean}}$
     - Kinematic pressure gradient: $\left|\frac{dp}{dx}\right| = \frac{12 \nu U_{\text{mean}}}{H^2}$
   - Default tolerance: $\le 5.0\%$ relative error on centerline velocity, pressure gradient, and $L_2$ velocity profile error, plus headless ParaView `OpenFOAMReader` dataset verification.

### Verification

```bash
python -m hellobluegk_cad benchmark-fea --output Cad/output/phase5
python -m hellobluegk_cad benchmark-cfd --output Cad/output/phase5
python -m hellobluegk_cad phase5-benchmarks --output Cad/output/phase5
```

## Automated Evidence Collection, Reproducibility, and Public Reporting (Phase 5.1)

Phase 5.1 wraps the Phase 5 FEA and CFD validation suite in a machine-readable
provenance and evidence bundle (`schema_version: "1.0.0"`) plus a public-facing
Markdown report so every CI run is auditable and reproducible.

### Evidence Bundle Schema

Passing `--evidence-json <path>` and `--report-md <path>` to `phase5-benchmarks`
writes:

1. **Evidence JSON bundle** containing:
   - `schema_version`, `ok`, `code`, and `generated_at_utc` (ISO-8601 UTC timestamp).
   - `git`: `commit_sha`, `ref`, and `dirty` (collected from `GITHUB_SHA`/`GITHUB_REF` or local `git`, left `null` if unavailable).
   - `ci`: `is_ci`, `provider`, `repository`, `workflow`, `run_id`, `run_attempt`, `run_url`, and `job` (populated in GitHub Actions; `null` locally).
   - `environment`: host OS, release, CPU architecture, Python version, and detected solver versions (`calculix`, `openfoam`, `paraview`).
   - `benchmarks`: full Phase 5 benchmark results (`measured`, `analytical`, `relative_error`, `tolerance`, `details`).
   - `artifacts`: deterministic SHA-256 manifest (`benchmark`, `role`, `relative_path`, `size_bytes`, `sha256`) for generated `.inp`, `.dat`, `case.foam`, OpenFOAM dictionaries, solver logs, and final time `U`/`p` fields.
   - `reproducibility`: exact CLI command, `ubuntu-24.04` runner hint, deterministic mesh flag, and benchmark physical parameters.
   - `evidence_audit`: `{ complete, missing_evidence }` explicitly flagging any absent provenance or artifact fields (e.g., `ci.run_url` on local runs or `git.working_tree_dirty`) for downstream quality gates such as GK Guardian.
2. **Public Markdown report** with benchmark summary tables, provenance & CI run link, reproduction command, artifact SHA-256 table, and evidence audit status.

### Verification & CI Artifacts

```bash
uv run --frozen --extra cad python -m hellobluegk_cad phase5-benchmarks \
  --output Cad/output/phase5 \
  --evidence-json Cad/output/phase5/phase5-evidence.json \
  --report-md Cad/output/phase5/phase5-benchmark-report.md

uv run --frozen --extra cad python -m hellobluegk_cad phase5-report \
  --evidence-json Cad/output/phase5/phase5-evidence.json \
  --verify-dir Cad/output/phase5
# --verify-dir is required. The command recomputes every manifest SHA-256.
```

In GitHub Actions (`.github/workflows/cad-tests.yml`), every run:
- Appends `phase5-benchmark-report.md` to `$GITHUB_STEP_SUMMARY` for public visibility on the workflow run page.
- Uploads the full `$RUNNER_TEMP/cad-phase5` directory (JSON evidence bundle, Markdown report, and raw `.inp`/`.dat`/OpenFOAM case files) as the `phase5-benchmark-evidence` artifact (`retention-days: 30`, `if-no-files-found: error`).

## Known limitations

- CadQuery is optional for the .NET build; the dedicated `CAD Tests` GitHub Actions workflow installs `--extra cad` and fails if any CAD test is skipped.
- Gmsh and CalculiX are optional system installs. Missing binaries report `GMSH_NOT_FOUND` or `CALCULIX_NOT_FOUND`; tests cover that path without skipping.
- FreeCAD CLI is optional; headless conversion requires a local FreeCAD installation and is verified with subprocess mocks when FreeCAD is absent.
- The calibration cube is a unit and export check. It is not engine geometry.
- STEP reimport and STL mesh tolerances default to 0.05 mm on each bounding-box edge and 1 mm³ on volume.
- `Docs/Designs/HB-NLP-REV-001/design_script.py` still calls Plasticity-style helpers that this sidecar does not provide.
- Injector and turbopump sizes are undeclared on the concept engine, so a full engine solid is out of scope.
- OpenFOAM and ParaView are optional system installs. Missing binaries report `OPENFOAM_NOT_FOUND` or `PARAVIEW_NOT_FOUND`; tests cover that path without skipping.
- FreeCAD application version is not reported by the MCP status payload used here.
