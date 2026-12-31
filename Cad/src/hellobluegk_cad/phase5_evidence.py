"""Phase 5.1 automated benchmark evidence collection, provenance, and Markdown reporting."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .errors import CadError
from .phase5 import (
    DEFAULT_CANTILEVER_TOLERANCE,
    DEFAULT_POISEUILLE_TOLERANCE,
    DEFAULT_TENSION_TOLERANCE,
)

EVIDENCE_SCHEMA_VERSION = "1.0.0"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_EXPECTED_BENCHMARKS = (
    "uniaxial_tension_bar",
    "cantilever_beam",
    "planar_poiseuille_flow",
)
_EXPECTED_SOLVERS = ("calculix", "openfoam", "paraview")
_OPENFOAM_CASE_ARTIFACTS: tuple[tuple[str, str], ...] = (
    ("system/blockMeshDict", "mesh_definition"),
    ("system/controlDict", "solver_control"),
    ("system/fvSchemes", "solver_schemes"),
    ("system/fvSolution", "solver_solution"),
    ("constant/transportProperties", "physical_properties"),
    ("0/U", "initial_velocity_field"),
    ("0/p", "initial_pressure_field"),
    ("log.blockMesh", "mesh_log"),
    ("log.icoFoam", "solver_log"),
)


def compute_file_sha256(path: str | Path) -> str:
    """Compute the lowercase hex SHA-256 digest of a file."""
    file_path = Path(path)
    if not file_path.is_file():
        raise CadError(
            "EVIDENCE_ARTIFACT_MISSING",
            f"Cannot hash missing artifact file: {file_path}",
            {"path": str(file_path)},
        )
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run_git_command(args: list[str], cwd: Path) -> str | None:
    """Run a read-only git command and return stripped stdout, or None if unavailable."""
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()


def collect_git_provenance(
    repo_root: str | Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Collect git commit SHA, ref, and working-tree dirty state without fabricating values."""
    env_map = os.environ if env is None else env
    cwd = Path(repo_root) if repo_root is not None else Path.cwd()

    commit_sha = (env_map.get("GITHUB_SHA") or "").strip() or None
    ref = (env_map.get("GITHUB_REF") or "").strip() or None
    dirty: bool | None = None

    if cwd.exists():
        if commit_sha is None:
            sha_out = _run_git_command(["rev-parse", "HEAD"], cwd)
            commit_sha = sha_out or None
        if ref is None:
            ref_out = _run_git_command(["symbolic-ref", "--quiet", "HEAD"], cwd)
            if not ref_out:
                ref_out = _run_git_command(["rev-parse", "--abbrev-ref", "HEAD"], cwd)
            ref = ref_out or None
        status_out = _run_git_command(["status", "--porcelain"], cwd)
        if status_out is not None:
            dirty = len(status_out) > 0

    return {
        "commit_sha": commit_sha,
        "ref": ref,
        "dirty": dirty,
    }


def collect_ci_provenance(
    *,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Collect CI execution metadata from standard environment variables."""
    env_map = os.environ if env is None else env
    is_github = (env_map.get("GITHUB_ACTIONS") or "").strip().lower() == "true"
    is_generic_ci = (env_map.get("CI") or "").strip().lower() == "true"
    is_ci = is_github or is_generic_ci

    provider: str | None = None
    if is_github:
        provider = "github_actions"
    elif is_generic_ci:
        provider = "generic_ci"

    repository = (env_map.get("GITHUB_REPOSITORY") or "").strip() or None
    workflow = (env_map.get("GITHUB_WORKFLOW") or "").strip() or None
    run_id = (env_map.get("GITHUB_RUN_ID") or "").strip() or None
    run_attempt = (env_map.get("GITHUB_RUN_ATTEMPT") or "").strip() or None
    job = (env_map.get("GITHUB_JOB") or "").strip() or None
    server_url = (
        env_map.get("GITHUB_SERVER_URL") or "https://github.com"
    ).strip().rstrip("/")

    run_url: str | None = None
    if repository and run_id and server_url:
        run_url = f"{server_url}/{repository}/actions/runs/{run_id}"

    return {
        "is_ci": is_ci,
        "provider": provider,
        "repository": repository,
        "workflow": workflow,
        "run_id": run_id,
        "run_attempt": run_attempt,
        "run_url": run_url,
        "job": job,
    }


def _extract_solver_summary(
    suite_result: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    """Extract compact solver version and availability metadata from suite result."""
    solvers: dict[str, dict[str, Any]] = {}
    for name in _EXPECTED_SOLVERS:
        raw = suite_result.get(name)
        if isinstance(raw, Mapping):
            entry: dict[str, Any] = {
                "ok": bool(raw.get("ok")),
                "code": raw.get("code"),
                "version": raw.get("version"),
            }
            for exe_key in (
                "executable",
                "blockmesh_executable",
                "icofoam_executable",
                "pvpython_executable",
            ):
                if exe_key in raw and raw[exe_key] is not None:
                    entry[exe_key] = raw[exe_key]
            solvers[name] = entry
        else:
            solvers[name] = {
                "ok": False,
                "code": None,
                "version": None,
            }
    return solvers


def collect_environment_provenance(
    suite_result: Mapping[str, Any],
) -> dict[str, Any]:
    """Collect host OS, architecture, Python version, and solver version metadata."""
    return {
        "os": platform.system(),
        "os_release": platform.release(),
        "machine": platform.machine(),
        "python_version": platform.python_version(),
        "solvers": _extract_solver_summary(suite_result),
    }


def _relative_artifact_path(file_path: Path, base_dir: Path | None) -> str:
    """Return a stable POSIX path relative to base_dir when possible."""
    resolved_file = file_path.resolve()
    if base_dir is not None:
        try:
            return resolved_file.relative_to(base_dir.resolve()).as_posix()
        except ValueError:
            pass
    return resolved_file.name


def collect_benchmark_artifacts(
    suite_result: Mapping[str, Any],
    *,
    output_dir: str | Path | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Hash all generated benchmark input/output files and report any missing expected artifacts."""
    base_dir_raw = output_dir if output_dir is not None else suite_result.get("output_dir")
    base_dir = Path(base_dir_raw) if base_dir_raw else None
    benchmarks = suite_result.get("benchmarks")
    if not isinstance(benchmarks, Mapping):
        return [], ["benchmarks"]

    candidates: list[tuple[str, str, Path]] = []
    for bench_name in sorted(benchmarks.keys()):
        bench = benchmarks.get(bench_name)
        if not isinstance(bench, Mapping):
            continue
        details = bench.get("details")
        if not isinstance(details, Mapping):
            continue

        inp_path = details.get("inp_path")
        if isinstance(inp_path, str) and inp_path:
            candidates.append((bench_name, "solver_input", Path(inp_path)))

        dat_path = details.get("dat_path")
        if isinstance(dat_path, str) and dat_path:
            candidates.append((bench_name, "solver_output", Path(dat_path)))

        foam_file = details.get("foam_file")
        if isinstance(foam_file, str) and foam_file:
            candidates.append((bench_name, "paraview_case_marker", Path(foam_file)))

        case_dir_raw = details.get("case_dir")
        if isinstance(case_dir_raw, str) and case_dir_raw:
            case_dir = Path(case_dir_raw)
            for rel, role in _OPENFOAM_CASE_ARTIFACTS:
                candidates.append((bench_name, role, case_dir / rel))
            final_time = details.get("final_time")
            if isinstance(final_time, str) and final_time:
                candidates.append(
                    (bench_name, "final_velocity_field", case_dir / final_time / "U")
                )
                candidates.append(
                    (bench_name, "final_pressure_field", case_dir / final_time / "p")
                )

    artifacts: list[dict[str, Any]] = []
    missing: list[str] = []
    seen_keys: set[tuple[str, str, str]] = set()

    for bench_name, role, file_path in candidates:
        if not file_path.is_file():
            missing.append(f"artifacts.{bench_name}.{role}")
            continue
        rel_path = _relative_artifact_path(file_path, base_dir)
        dedup_key = (bench_name, role, rel_path)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        artifacts.append(
            {
                "benchmark": bench_name,
                "role": role,
                "relative_path": rel_path,
                "size_bytes": file_path.stat().st_size,
                "sha256": compute_file_sha256(file_path),
            }
        )

    artifacts.sort(key=lambda item: (item["benchmark"], item["relative_path"], item["role"]))
    return artifacts, sorted(set(missing))


def _relative_path_has_symlink(root: Path, rel_path: str) -> bool:
    """Return True when any component of rel_path under root is a symlink."""
    current = root
    for part in Path(rel_path).parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def verify_artifact_manifest(
    artifacts: list[Mapping[str, Any]],
    base_dir: str | Path,
) -> dict[str, Any]:
    """Recompute SHA-256 hashes for every manifest entry under base_dir and report mismatches."""
    root = Path(base_dir).resolve()
    verified_count = 0
    missing_files: list[str] = []
    mismatched_files: list[dict[str, Any]] = []

    for entry in artifacts:
        rel_path = str(entry.get("relative_path") or "")
        expected_sha = str(entry.get("sha256") or "")
        unresolved = root / rel_path
        try:
            unresolved.resolve().relative_to(root)
        except ValueError:
            mismatched_files.append(
                {
                    "relative_path": rel_path,
                    "reason": "path_escapes_base_dir",
                }
            )
            continue
        if _relative_path_has_symlink(root, rel_path):
            mismatched_files.append(
                {
                    "relative_path": rel_path,
                    "reason": "symlink_rejected",
                }
            )
            continue
        candidate = unresolved
        if not candidate.is_file():
            missing_files.append(rel_path)
            continue
        actual_sha = compute_file_sha256(candidate)
        if actual_sha != expected_sha:
            mismatched_files.append(
                {
                    "relative_path": rel_path,
                    "expected_sha256": expected_sha,
                    "actual_sha256": actual_sha,
                }
            )
        else:
            verified_count += 1

    ok = len(missing_files) == 0 and len(mismatched_files) == 0 and verified_count == len(artifacts)
    return {
        "ok": ok,
        "checked_count": len(artifacts),
        "verified_count": verified_count,
        "missing_files": missing_files,
        "mismatched_files": mismatched_files,
    }


def build_reproducibility_metadata(
    *,
    command: str | None = None,
) -> dict[str, Any]:
    """Describe deterministic benchmark parameters and exact reproduction command."""
    default_cmd = (
        "uv run --frozen --extra cad python -m hellobluegk_cad phase5-benchmarks "
        "--output Cad/output/phase5 "
        "--evidence-json Cad/output/phase5/phase5-evidence.json "
        "--report-md Cad/output/phase5/phase5-benchmark-report.md"
    )
    return {
        "command": command or default_cmd,
        "runner_os_hint": "ubuntu-24.04",
        "deterministic_mesh": True,
        "benchmark_parameters": {
            "uniaxial_tension_bar": {
                "force_n": 10000.0,
                "length_mm": 100.0,
                "width_mm": 10.0,
                "height_mm": 10.0,
                "youngs_modulus_mpa": 210000.0,
                "poisson_ratio": 0.3,
                "element_type": "C3D8",
                "tolerance": DEFAULT_TENSION_TOLERANCE,
            },
            "cantilever_beam": {
                "force_n": 100.0,
                "length_mm": 200.0,
                "width_mm": 10.0,
                "height_mm": 10.0,
                "youngs_modulus_mpa": 210000.0,
                "poisson_ratio": 0.3,
                "shear_factor": 5.0 / 6.0,
                "element_type": "C3D20R",
                "tolerance": DEFAULT_CANTILEVER_TOLERANCE,
            },
            "planar_poiseuille_flow": {
                "length_m": 0.40,
                "height_m": 0.02,
                "mean_velocity_m_s": 0.5,
                "kinematic_viscosity_m2_s": 1.0e-3,
                "reynolds_number": 10.0,
                "tolerance": DEFAULT_POISEUILLE_TOLERANCE,
            },
        },
    }


def audit_phase5_evidence(
    bundle: Mapping[str, Any],
    *,
    missing_artifacts: list[str] | None = None,
) -> dict[str, Any]:
    """Audit a Phase 5.1 evidence bundle and explicitly list any missing provenance or artifacts."""
    missing: list[str] = []

    generated_at = bundle.get("generated_at_utc")
    if not isinstance(generated_at, str) or not generated_at.strip():
        missing.append("generated_at_utc")

    git_info = bundle.get("git")
    if not isinstance(git_info, Mapping):
        missing.extend(["git.commit_sha", "git.ref", "git.dirty"])
    else:
        if not isinstance(git_info.get("commit_sha"), str) or not git_info["commit_sha"].strip():
            missing.append("git.commit_sha")
        if not isinstance(git_info.get("ref"), str) or not git_info["ref"].strip():
            missing.append("git.ref")
        dirty = git_info.get("dirty")
        if dirty is None:
            missing.append("git.dirty")
        elif dirty is True:
            missing.append("git.working_tree_dirty")

    ci_info = bundle.get("ci")
    if not isinstance(ci_info, Mapping):
        missing.extend(["ci.run_id", "ci.run_url"])
    else:
        if not isinstance(ci_info.get("run_id"), str) or not ci_info["run_id"].strip():
            missing.append("ci.run_id")
        if not isinstance(ci_info.get("run_url"), str) or not ci_info["run_url"].strip():
            missing.append("ci.run_url")

    env_info = bundle.get("environment")
    if not isinstance(env_info, Mapping):
        missing.append("environment")
    else:
        if not isinstance(env_info.get("os"), str) or not env_info["os"].strip():
            missing.append("environment.os")
        if (
            not isinstance(env_info.get("python_version"), str)
            or not env_info["python_version"].strip()
        ):
            missing.append("environment.python_version")
        solvers = env_info.get("solvers")
        if not isinstance(solvers, Mapping):
            missing.append("environment.solvers")
        else:
            for solver_name in _EXPECTED_SOLVERS:
                solver_entry = solvers.get(solver_name)
                if not isinstance(solver_entry, Mapping) or not solver_entry.get("version"):
                    missing.append(f"environment.solvers.{solver_name}.version")

    benchmarks = bundle.get("benchmarks")
    if not isinstance(benchmarks, Mapping) or not benchmarks:
        missing.append("benchmarks")
    else:
        for bench_name in _EXPECTED_BENCHMARKS:
            bench = benchmarks.get(bench_name)
            if not isinstance(bench, Mapping):
                missing.append(f"benchmarks.{bench_name}")
            elif not bench.get("ok"):
                missing.append(f"benchmarks.{bench_name}.failed")

    artifacts = bundle.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        missing.append("artifacts")
    else:
        bench_with_valid_artifacts: set[str] = set()
        for idx, item in enumerate(artifacts):
            if not isinstance(item, Mapping):
                missing.append(f"artifacts[{idx}].invalid")
                continue
            sha = item.get("sha256")
            if not isinstance(sha, str) or not _SHA256_RE.match(sha):
                missing.append(f"artifacts[{idx}].sha256")
                continue
            bname = item.get("benchmark")
            if isinstance(bname, str) and bname:
                bench_with_valid_artifacts.add(bname)
        for bench_name in _EXPECTED_BENCHMARKS:
            if bench_name not in bench_with_valid_artifacts:
                missing.append(f"artifacts.{bench_name}")

    if missing_artifacts:
        missing.extend(missing_artifacts)

    deduped_missing = sorted(set(missing))
    return {
        "complete": len(deduped_missing) == 0,
        "missing_evidence": deduped_missing,
    }


def build_phase5_evidence_bundle(
    suite_result: Mapping[str, Any],
    *,
    output_dir: str | Path | None = None,
    repo_root: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    generated_at_utc: str | None = None,
    command: str | None = None,
) -> dict[str, Any]:
    """Build a complete Phase 5.1 provenance and evidence bundle from a Phase 5 suite result."""
    timestamp = generated_at_utc or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    git_info = collect_git_provenance(repo_root=repo_root, env=env)
    ci_info = collect_ci_provenance(env=env)
    env_info = collect_environment_provenance(suite_result)
    artifacts, missing_artifacts = collect_benchmark_artifacts(
        suite_result, output_dir=output_dir
    )
    reproducibility = build_reproducibility_metadata(command=command)

    bundle: dict[str, Any] = {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "ok": bool(suite_result.get("ok")),
        "code": suite_result.get("code"),
        "message": suite_result.get("message"),
        "generated_at_utc": timestamp,
        "git": git_info,
        "ci": ci_info,
        "environment": env_info,
        "benchmarks": dict(suite_result.get("benchmarks") or {}),
        "artifacts": artifacts,
        "reproducibility": reproducibility,
    }
    bundle["evidence_audit"] = audit_phase5_evidence(
        bundle, missing_artifacts=missing_artifacts
    )
    return bundle


def _format_number(value: Any) -> str:
    if isinstance(value, (int, float)):
        return f"{value:.6g}"
    return "n/a"


def _format_percent(value: Any) -> str:
    if isinstance(value, (int, float)):
        return f"{value * 100.0:.4f}%"
    return "n/a"


def render_phase5_markdown_report(bundle: Mapping[str, Any]) -> str:
    """Render a clean, public-facing Markdown report from a Phase 5.1 evidence bundle."""
    status_label = "PASS" if bundle.get("ok") else "FAIL"
    schema_version = bundle.get("schema_version") or "unknown"
    generated_at = bundle.get("generated_at_utc") or "unknown"

    lines: list[str] = [
        "# HelloblueGK Phase 5 Simulation Validation Report",
        "",
        f"- **Status:** `{status_label}` (`{bundle.get('code') or 'UNKNOWN'}`)",
        f"- **Schema Version:** `{schema_version}`",
        f"- **Generated (UTC):** `{generated_at}`",
        "",
        "## Benchmark Summary",
        "",
        "| Benchmark | Solver | Metric | Measured | Analytical | Relative Error | Tolerance | Status |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | :---: |",
    ]

    benchmarks = bundle.get("benchmarks")
    if isinstance(benchmarks, Mapping) and benchmarks:
        for bench_key, bench in benchmarks.items():
            if not isinstance(bench, Mapping):
                continue
            solver = str(bench.get("solver") or "unknown")
            details = bench.get("details") if isinstance(bench.get("details"), Mapping) else {}
            solver_version = details.get("solver_version")
            solver_cell = f"{solver} ({solver_version})" if solver_version else solver
            measured = bench.get("measured") if isinstance(bench.get("measured"), Mapping) else {}
            analytical = (
                bench.get("analytical") if isinstance(bench.get("analytical"), Mapping) else {}
            )
            rel_err = (
                bench.get("relative_error")
                if isinstance(bench.get("relative_error"), Mapping)
                else {}
            )
            tol = bench.get("tolerance") if isinstance(bench.get("tolerance"), Mapping) else {}
            metrics = sorted(set(rel_err.keys()) | set(tol.keys()))
            if not metrics:
                bench_status = "PASS" if bench.get("ok") else "FAIL"
                lines.append(
                    f"| `{bench_key}` | {solver_cell} | *(none)* | n/a | n/a | n/a | n/a | {bench_status} |"
                )
                continue
            for metric in metrics:
                m_val = measured.get(metric)
                if m_val is None and metric == "velocity_profile_l2":
                    m_val = measured.get("velocity_profile_l2_error")
                a_val = analytical.get(metric)
                r_val = rel_err.get(metric)
                t_val = tol.get(metric)
                metric_ok = (
                    isinstance(r_val, (int, float))
                    and isinstance(t_val, (int, float))
                    and r_val <= t_val
                )
                m_status = "PASS" if metric_ok and bench.get("ok") else "FAIL"
                lines.append(
                    f"| `{bench_key}` | {solver_cell} | `{metric}` | "
                    f"{_format_number(m_val)} | {_format_number(a_val)} | "
                    f"{_format_percent(r_val)} | <= {_format_percent(t_val)} | {m_status} |"
                )
    else:
        lines.append("| *(none)* | n/a | n/a | n/a | n/a | n/a | n/a | FAIL |")

    git_info = bundle.get("git") if isinstance(bundle.get("git"), Mapping) else {}
    ci_info = bundle.get("ci") if isinstance(bundle.get("ci"), Mapping) else {}
    env_info = bundle.get("environment") if isinstance(bundle.get("environment"), Mapping) else {}
    repro = (
        bundle.get("reproducibility")
        if isinstance(bundle.get("reproducibility"), Mapping)
        else {}
    )

    commit_sha = git_info.get("commit_sha") or "unavailable"
    git_ref = git_info.get("ref") or "unavailable"
    dirty_val = git_info.get("dirty")
    dirty_str = "clean" if dirty_val is False else ("dirty" if dirty_val is True else "unknown")

    run_url = ci_info.get("run_url")
    run_link = f"[{ci_info.get('run_id') or run_url}]({run_url})" if run_url else "N/A (local run)"

    solvers = env_info.get("solvers") if isinstance(env_info.get("solvers"), Mapping) else {}
    solver_versions = ", ".join(
        f"{name}={solvers[name].get('version') or 'unknown'}"
        for name in _EXPECTED_SOLVERS
        if isinstance(solvers.get(name), Mapping)
    ) or "unavailable"

    lines.extend(
        [
            "",
            "## Provenance & Reproducibility",
            "",
            f"- **Git Commit:** `{commit_sha}` (ref: `{git_ref}`, working tree: `{dirty_str}`)",
            f"- **CI Provider:** `{ci_info.get('provider') or 'local'}`",
            f"- **CI Run:** {run_link}",
            f"- **Repository / Workflow / Job:** `{ci_info.get('repository') or 'local'}` / `{ci_info.get('workflow') or 'n/a'}` / `{ci_info.get('job') or 'n/a'}`",
            f"- **Host Environment:** `{env_info.get('os') or 'unknown'} {env_info.get('os_release') or ''}` (`{env_info.get('machine') or 'unknown'}`), Python `{env_info.get('python_version') or 'unknown'}`",
            f"- **Solvers:** {solver_versions}",
            "",
            "### Reproduce Locally",
            "",
            "```bash",
            str(repro.get("command") or "uv run --frozen --extra cad python -m hellobluegk_cad phase5-benchmarks"),
            "```",
            "",
            "## Artifact SHA-256 Checksums",
            "",
            "| Benchmark | Role | Relative Path | Size (bytes) | SHA-256 |",
            "| --- | --- | --- | ---: | --- |",
        ]
    )

    artifacts = bundle.get("artifacts") if isinstance(bundle.get("artifacts"), list) else []
    if artifacts:
        for item in artifacts:
            if not isinstance(item, Mapping):
                continue
            lines.append(
                f"| `{item.get('benchmark', '')}` | `{item.get('role', '')}` | "
                f"`{item.get('relative_path', '')}` | {item.get('size_bytes', 0)} | "
                f"`{item.get('sha256', '')}` |"
            )
    else:
        lines.append("| *(none)* | n/a | n/a | 0 | n/a |")

    audit = (
        bundle.get("evidence_audit")
        if isinstance(bundle.get("evidence_audit"), Mapping)
        else audit_phase5_evidence(bundle)
    )
    missing = audit.get("missing_evidence") if isinstance(audit.get("missing_evidence"), list) else []
    audit_status = "COMPLETE" if audit.get("complete") else f"INCOMPLETE ({len(missing)} missing)"

    lines.extend(
        [
            "",
            "## Evidence Audit",
            "",
            f"- **Completeness:** `{audit_status}`",
        ]
    )
    if missing:
        lines.append("- **Missing Evidence:**")
        for item in missing:
            lines.append(f"  - `{item}`")

    return "\n".join(lines) + "\n"


def write_phase5_evidence_outputs(
    bundle: Mapping[str, Any],
    *,
    evidence_json_path: str | Path | None = None,
    report_md_path: str | Path | None = None,
) -> dict[str, str]:
    """Write the Phase 5.1 evidence JSON bundle and/or Markdown report to disk."""
    written: dict[str, str] = {}
    if evidence_json_path is not None:
        json_target = Path(evidence_json_path)
        json_target.parent.mkdir(parents=True, exist_ok=True)
        json_target.write_text(
            json.dumps(bundle, indent=2, sort_keys=False) + "\n",
            encoding="utf-8",
        )
        written["evidence_json"] = str(json_target)
    if report_md_path is not None:
        md_target = Path(report_md_path)
        md_target.parent.mkdir(parents=True, exist_ok=True)
        md_target.write_text(
            render_phase5_markdown_report(bundle),
            encoding="utf-8",
        )
        written["report_md"] = str(md_target)
    return written
