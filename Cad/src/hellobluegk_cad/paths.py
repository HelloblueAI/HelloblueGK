"""Resolve output directories without embedding machine-specific paths."""

from __future__ import annotations

import os
from pathlib import Path

from .errors import CadError

OUTPUT_ENV = "HELLOBLUEGK_CAD_OUTPUT"


def default_output_dir() -> Path:
    configured = os.environ.get(OUTPUT_ENV)
    if configured:
        return Path(configured).expanduser()
    return Path.cwd() / "Cad" / "output"


def prepare_output_dir(path: str | Path | None) -> Path:
    directory = Path(path).expanduser() if path else default_output_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CadError(
            "OUTPUT_DIR_UNWRITABLE",
            "The CAD output directory could not be created.",
            {"path": str(directory), "error": str(exc)},
        ) from exc
    if not directory.is_dir():
        raise CadError(
            "OUTPUT_DIR_INVALID",
            "The CAD output path is not a directory.",
            {"path": str(directory)},
        )
    return directory.resolve()
