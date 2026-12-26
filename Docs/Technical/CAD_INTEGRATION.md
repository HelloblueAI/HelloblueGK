# Optional CAD integration

HelloblueGK remains a .NET 9 simulation and Web API platform. CadQuery is an
optional local sidecar for neutral geometry checks. It does not compute thrust,
specific impulse, or any other engine performance figure. The validated nozzle
path is still [`Physics/IdealRocketNozzle.cs`](../../Physics/IdealRocketNozzle.cs).

Phase 1 uses a 50 mm calibration cube. It does not export the concept engine.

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
| `python -m hellobluegk_cad calibrate --output DIR` | Build, export, reimport, and measure the 50 mm cube |
| `python -m hellobluegk_cad convert --kind length --value 50 --source mm --target m` | Convert units |

Successful calibration writes `calibration_cube_50mm.step` and
`calibration_cube_50mm.stl` under the chosen output directory. Those files are
generated artifacts and are gitignored.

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
When a FreeCAD MCP session is used:

1. Keep the MCP server in restricted mode.
2. Confirm RPC health with the status tool before any document operation.
3. Do not enable unrestricted Python execution.
4. Do not change MCP security permissions from this repository.

Phase 1 does not open, modify, or save FreeCAD documents. Restricted mode may
refuse files outside configured project roots. That permission set is left as
the operator configured it.

## Known limitations

- CadQuery is optional. CI can pass without it; the cube pipeline then does not run.
- The calibration cube is a unit and export check. It is not engine geometry.
- STEP reimport tolerances are 0.05 mm on each bounding-box edge and 1 mm³ on volume.
- STL export is checked as a non-empty file. STL is a mesh, not a solid reimport.
- `Docs/Designs/HB-NLP-REV-001/design_script.py` still calls Plasticity-style helpers that this sidecar does not provide.
- Injector and turbopump sizes are undeclared on the concept engine, so a full engine solid is out of scope.
- OpenFOAM is a separate optional adapter and is not part of this CAD sidecar.
- FreeCAD application version is not reported by the MCP status payload used here.
