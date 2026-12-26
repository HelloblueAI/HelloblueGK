"""Optional CalculiX (ccx) solver detection and smoke-test execution."""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import CadError
from .paths import prepare_output_dir

CALCULIX_CMD_ENV = "HELLOBLUEGK_CCX_CMD"
CALCULIX_CANDIDATES: tuple[str, ...] = (
    "ccx",
    "ccx_2.23",
    "ccx_2.22",
    "ccx_2.21",
    "ccx_2.20",
)
DEFAULT_DETECT_TIMEOUT_SECONDS = 15.0
DEFAULT_SOLVE_TIMEOUT_SECONDS = 120.0
SMOKE_JOB_NAME = "calculix_smoke_cube"

_VERSION_PATTERN = re.compile(r"Version\s+([0-9][0-9A-Za-z.\-]*)")

# Minimal linear-static deck: one C3D8 unit cube (side 1), E = 210000, nu = 0.3.
# The x = 0 face is fully fixed and the x = 1 face carries 25.0 per node (100.0 total) in +x.
# This only checks that the solver runs and writes results. It is not a benchmark (Phase 5).
SMOKE_DECK = """*HEADING
HelloblueGK Phase 3 CalculiX smoke test: single C3D8 unit cube, linear static
*NODE
1, 0.0, 0.0, 0.0
2, 1.0, 0.0, 0.0
3, 1.0, 1.0, 0.0
4, 0.0, 1.0, 0.0
5, 0.0, 0.0, 1.0
6, 1.0, 0.0, 1.0
7, 1.0, 1.0, 1.0
8, 0.0, 1.0, 1.0
*ELEMENT, TYPE=C3D8, ELSET=EALL
1, 1, 2, 3, 4, 5, 6, 7, 8
*NSET, NSET=FIXED
1, 4, 5, 8
*NSET, NSET=LOADED
2, 3, 6, 7
*MATERIAL, NAME=STEEL
*ELASTIC
210000.0, 0.3
*SOLID SECTION, ELSET=EALL, MATERIAL=STEEL
*BOUNDARY
FIXED, 1, 3
*STEP
*STATIC
*CLOAD
LOADED, 1, 25.0
*NODE PRINT, NSET=LOADED
U
*EL PRINT, ELSET=EALL
S
*NODE FILE
U
*EL FILE
S
*END STEP
"""


@dataclass(frozen=True)
class CalculixRunResult:
    """Structured result for a CalculiX solver run."""

    input_path: str
    job_name: str
    output_dir: str
    executable: str
    returncode: int
    job_finished: bool
    dat_path: str | None
    frd_path: str | None
    dat_bytes: int
    frd_bytes: int
    frd_version: str | None
    displacement_count: int
    max_displacement_magnitude: float | None
    output_files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "code": "CALCULIX_RUN_OK",
            "input_path": self.input_path,
            "job_name": self.job_name,
            "output_dir": self.output_dir,
            "executable": self.executable,
            "returncode": self.returncode,
            "job_finished": self.job_finished,
            "dat_path": self.dat_path,
            "frd_path": self.frd_path,
            "dat_bytes": self.dat_bytes,
            "frd_bytes": self.frd_bytes,
            "frd_version": self.frd_version,
            "displacement_count": self.displacement_count,
            "max_displacement_magnitude": self.max_displacement_magnitude,
            "output_files": self.output_files,
            "note": "Solver execution check only. This is not a validated benchmark or a performance result.",
        }


def find_calculix_executable(executable: str | None = None) -> str | None:
    """Locate the CalculiX solver via explicit path, HELLOBLUEGK_CCX_CMD, or PATH."""
    explicit = executable or os.environ.get(CALCULIX_CMD_ENV)
    if explicit:
        candidate = Path(explicit).expanduser()
        if candidate.is_file():
            return str(candidate.resolve())
        return shutil.which(explicit)

    for name in CALCULIX_CANDIDATES:
        resolved = shutil.which(name)
        if resolved:
            return resolved
    return None


def _invalid_timeout(timeout_seconds: float) -> bool:
    return not (timeout_seconds > 0) or math.isnan(timeout_seconds)


def _extract_version(text: str) -> str | None:
    match = _VERSION_PATTERN.search(text or "")
    return match.group(1) if match else None


def detect_calculix(
    executable: str | None = None,
    *,
    timeout_seconds: float = DEFAULT_DETECT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Report whether the CalculiX solver (ccx) is available and its version.

    CalculiX prints "This is Version X" for -v but exits with a non-zero status,
    so availability is decided from the version text rather than the exit code.
    """
    if _invalid_timeout(timeout_seconds):
        return CadError(
            "INVALID_TIMEOUT",
            "CalculiX timeout must be positive.",
            {"timeout_seconds": timeout_seconds},
        ).to_dict()

    exe = find_calculix_executable(executable)
    if not exe:
        return {
            "ok": False,
            "code": "CALCULIX_NOT_FOUND",
            "message": "No CalculiX solver executable was found on PATH or via HELLOBLUEGK_CCX_CMD.",
            "calculix_available": False,
            "executable": None,
            "version": None,
        }

    try:
        completed = subprocess.run(
            [exe, "-v"],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "code": "CALCULIX_TIMEOUT",
            "message": "CalculiX version check timed out.",
            "calculix_available": False,
            "executable": exe,
            "version": None,
            "details": {"timeout_seconds": timeout_seconds},
        }
    except OSError as exc:
        return {
            "ok": False,
            "code": "CALCULIX_EXECUTION_FAILED",
            "message": "CalculiX executable could not be launched.",
            "calculix_available": False,
            "executable": exe,
            "version": None,
            "details": {"error": str(exc)},
        }

    version = _extract_version(
        (completed.stdout or "") + "\n" + (completed.stderr or "")
    )
    if version is None:
        return {
            "ok": False,
            "code": "CALCULIX_EXECUTION_FAILED",
            "message": "CalculiX version check did not report a version.",
            "calculix_available": False,
            "executable": exe,
            "version": None,
            "details": {
                "returncode": completed.returncode,
                "stderr": (completed.stderr or "").strip(),
            },
        }

    return {
        "ok": True,
        "code": "CALCULIX_AVAILABLE",
        "message": "CalculiX solver is available.",
        "calculix_available": True,
        "executable": exe,
        "version": version,
    }


def parse_dat_displacements(dat_text: str) -> list[tuple[int, float, float, float]]:
    """Parse nodal displacement rows that follow a 'displacements' header in a .dat file."""
    rows: list[tuple[int, float, float, float]] = []
    in_block = False
    for raw in (dat_text or "").splitlines():
        line = raw.strip()
        if not line:
            if in_block and rows:
                in_block = False
            continue
        lowered = line.lower()
        if "displacements" in lowered and "for set" in lowered:
            in_block = True
            continue
        if not in_block:
            continue
        parts = line.split()
        if len(parts) != 4:
            in_block = False
            continue
        try:
            rows.append(
                (int(parts[0]), float(parts[1]), float(parts[2]), float(parts[3]))
            )
        except ValueError:
            in_block = False
    return rows


def _frd_version(frd_text: str) -> str | None:
    for line in frd_text.splitlines():
        if "VERSION" in line.upper():
            version = _extract_version(line)
            if version:
                return version
    return None


def _error_lines(text: str) -> list[str]:
    return [
        line.strip() for line in (text or "").splitlines() if "*ERROR" in line.upper()
    ]


def run_calculix(
    input_path: str | Path,
    *,
    output_dir: str | Path | None = None,
    executable: str | None = None,
    timeout_seconds: float = DEFAULT_SOLVE_TIMEOUT_SECONDS,
) -> CalculixRunResult:
    """Run CalculiX on an .inp deck inside output_dir and check the results.

    CalculiX can exit with status 0 after printing "*ERROR", so the run is only
    accepted when the log says "Job finished", has no "*ERROR", and non-empty
    .dat and .frd files were written.
    """
    if _invalid_timeout(timeout_seconds):
        raise CadError(
            "INVALID_TIMEOUT",
            "CalculiX timeout must be positive.",
            {"timeout_seconds": timeout_seconds},
        )

    src = Path(input_path).expanduser()
    if not src.exists():
        raise CadError(
            "INPUT_NOT_FOUND",
            "CalculiX input deck does not exist.",
            {"input_path": str(src)},
        )
    if src.is_dir():
        raise CadError(
            "INPUT_IS_DIRECTORY",
            "CalculiX input path is a directory, not a file.",
            {"input_path": str(src)},
        )
    if src.suffix.lower() != ".inp":
        raise CadError(
            "UNSUPPORTED_FORMAT",
            "CalculiX runs require an .inp input deck.",
            {"input_format": src.suffix.lower(), "supported_formats": [".inp"]},
        )
    job_name = src.stem
    if not job_name or not re.fullmatch(r"[A-Za-z0-9_.\-]+", job_name):
        raise CadError(
            "INVALID_JOB_NAME",
            "CalculiX job name (the .inp file stem) may only contain letters, digits, '_', '.', and '-'.",
            {"job_name": job_name},
        )

    exe = find_calculix_executable(executable)
    if not exe:
        raise CadError(
            "CALCULIX_NOT_FOUND",
            "No CalculiX solver executable was found on PATH or via HELLOBLUEGK_CCX_CMD.",
            {"candidates": list(CALCULIX_CANDIDATES)},
        )

    directory = prepare_output_dir(output_dir if output_dir is not None else src.parent)
    deck = directory / f"{job_name}.inp"
    if deck.resolve() != src.resolve():
        try:
            shutil.copyfile(src, deck)
        except OSError as exc:
            raise CadError(
                "OUTPUT_DIR_UNWRITABLE",
                "Could not copy the CalculiX deck into the output directory.",
                {"output_dir": str(directory), "error": str(exc)},
            ) from exc

    for suffix in (".dat", ".frd", ".sta", ".cvg", ".12d"):
        stale = directory / f"{job_name}{suffix}"
        if stale.is_file():
            stale.unlink()

    try:
        completed = subprocess.run(
            [exe, "-i", job_name],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            cwd=str(directory),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CadError(
            "CALCULIX_TIMEOUT",
            "CalculiX solver run timed out.",
            {
                "executable": exe,
                "timeout_seconds": timeout_seconds,
                "job_name": job_name,
            },
        ) from exc
    except OSError as exc:
        raise CadError(
            "CALCULIX_EXECUTION_FAILED",
            "CalculiX process could not be started.",
            {"executable": exe, "error": str(exc)},
        ) from exc

    log_text = (completed.stdout or "") + "\n" + (completed.stderr or "")
    errors = _error_lines(log_text)
    job_finished = "Job finished" in log_text
    if completed.returncode != 0 or errors or not job_finished:
        raise CadError(
            "CALCULIX_EXECUTION_FAILED",
            "CalculiX did not finish the job successfully.",
            {
                "executable": exe,
                "returncode": completed.returncode,
                "job_finished": job_finished,
                "errors": errors[:10],
                "log_tail": log_text.strip()[-2000:],
            },
        )

    dat_path = directory / f"{job_name}.dat"
    frd_path = directory / f"{job_name}.frd"
    dat_bytes = dat_path.stat().st_size if dat_path.is_file() else 0
    frd_bytes = frd_path.stat().st_size if frd_path.is_file() else 0
    if dat_bytes <= 0 or frd_bytes <= 0:
        raise CadError(
            "CALCULIX_OUTPUT_MISSING",
            "CalculiX finished but did not write non-empty .dat and .frd results.",
            {
                "dat_bytes": dat_bytes,
                "frd_bytes": frd_bytes,
                "output_dir": str(directory),
            },
        )

    displacements = parse_dat_displacements(
        dat_path.read_text(encoding="utf-8", errors="replace")
    )
    magnitudes = [math.sqrt(x * x + y * y + z * z) for _, x, y, z in displacements]
    finite = all(math.isfinite(value) for value in magnitudes)
    if not finite:
        raise CadError(
            "CALCULIX_RESULT_INVALID",
            "CalculiX reported a non-finite displacement.",
            {"job_name": job_name},
        )

    output_files = sorted(
        p.name
        for p in directory.iterdir()
        if p.is_file() and p.stem == job_name and p.suffix != ".inp"
    )
    return CalculixRunResult(
        input_path=str(src.resolve()),
        job_name=job_name,
        output_dir=str(directory),
        executable=exe,
        returncode=completed.returncode,
        job_finished=job_finished,
        dat_path=str(dat_path),
        frd_path=str(frd_path),
        dat_bytes=dat_bytes,
        frd_bytes=frd_bytes,
        frd_version=_frd_version(
            frd_path.read_text(encoding="utf-8", errors="replace")
        ),
        displacement_count=len(displacements),
        max_displacement_magnitude=max(magnitudes) if magnitudes else None,
        output_files=output_files,
    )


def run_calculix_safe(
    input_path: str | Path,
    *,
    output_dir: str | Path | None = None,
    executable: str | None = None,
    timeout_seconds: float = DEFAULT_SOLVE_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run run_calculix and return a JSON-serializable dict, catching CadError."""
    try:
        return run_calculix(
            input_path,
            output_dir=output_dir,
            executable=executable,
            timeout_seconds=timeout_seconds,
        ).to_dict()
    except CadError as exc:
        return exc.to_dict()


def run_calculix_smoke(
    output_dir: str | Path | None = None,
    *,
    executable: str | None = None,
    timeout_seconds: float = DEFAULT_SOLVE_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Write the built-in smoke deck, solve it with CalculiX, and check the loaded face moved."""
    directory = prepare_output_dir(output_dir)
    deck = directory / f"{SMOKE_JOB_NAME}.inp"
    deck.write_text(SMOKE_DECK, encoding="utf-8")
    result = run_calculix(
        deck,
        output_dir=directory,
        executable=executable,
        timeout_seconds=timeout_seconds,
    ).to_dict()
    if (
        result["displacement_count"] <= 0
        or not (result["max_displacement_magnitude"] or 0.0) > 0.0
    ):
        raise CadError(
            "CALCULIX_SMOKE_FAILED",
            "CalculiX smoke test did not report a positive displacement on the loaded face.",
            {
                "displacement_count": result["displacement_count"],
                "max_displacement_magnitude": result["max_displacement_magnitude"],
            },
        )
    result["code"] = "CALCULIX_SMOKE_PASSED"
    result["message"] = (
        "CalculiX solved the built-in unit-cube smoke deck and wrote displacement results."
    )
    return result


def run_calculix_smoke_safe(
    output_dir: str | Path | None = None,
    *,
    executable: str | None = None,
    timeout_seconds: float = DEFAULT_SOLVE_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run run_calculix_smoke and return a JSON-serializable dict, catching CadError."""
    try:
        return run_calculix_smoke(
            output_dir, executable=executable, timeout_seconds=timeout_seconds
        )
    except CadError as exc:
        return exc.to_dict()
