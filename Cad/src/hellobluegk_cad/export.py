"""STEP and STL export, plus STEP reimport."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .errors import CadError
from .geometry import require_cadquery


def export_shape(shape: Any, path: Path, export_type: str) -> Path:
    cq = require_cadquery()
    path = Path(path)
    try:
        cq.exporters.export(shape, str(path), exportType=export_type)
    except Exception as exc:
        raise CadError(
            "EXPORT_FAILED",
            f"{export_type} export failed.",
            {"path": str(path), "export_type": export_type, "error": str(exc)},
        ) from exc
    if not path.is_file() or path.stat().st_size <= 0:
        raise CadError(
            "EXPORT_EMPTY",
            f"{export_type} export produced no file.",
            {"path": str(path), "export_type": export_type},
        )
    return path


def export_step(shape: Any, path: Path) -> Path:
    return export_shape(shape, path, "STEP")


def export_stl(shape: Any, path: Path) -> Path:
    return export_shape(shape, path, "STL")


def import_step(path: Path) -> Any:
    cq = require_cadquery()
    path = Path(path)
    if not path.is_file():
        raise CadError(
            "STEP_MISSING",
            "STEP file was not found for reimport.",
            {"path": str(path)},
        )
    try:
        return cq.importers.importStep(str(path))
    except Exception as exc:
        raise CadError(
            "STEP_REIMPORT_FAILED",
            "STEP reimport failed.",
            {"path": str(path), "error": str(exc)},
        ) from exc
