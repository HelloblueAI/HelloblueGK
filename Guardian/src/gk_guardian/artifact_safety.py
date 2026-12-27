"""Manifest path validation, duplicate detection, and artifact read checks."""

from __future__ import annotations

import os
from pathlib import Path
import stat
from typing import Any

from .io_safety import (
    MAX_ARTIFACT_BYTES,
    MAX_TOTAL_ARTIFACT_BYTES,
    InputSafetyError,
    canonical_relative_path,
    hash_artifact,
)
from .models import STATUS_FAIL, ArtifactAuditEntry, Finding


def failure(
    item: dict[str, Any],
    path: str,
    code: str,
    message: str,
    entries: list[ArtifactAuditEntry],
    findings: list[Finding],
) -> None:
    bench = str(item.get("benchmark") or "unknown")
    role = str(item.get("role") or "artifact")
    entries.append(
        ArtifactAuditEntry(
            benchmark=bench, role=role, path=path, status=STATUS_FAIL, message=message
        )
    )
    findings.append(
        Finding(
            code=code,
            category="failed",
            subject=f"artifacts.{bench}.{role}",
            message=message,
        )
    )


def _resolved_target(base: Path | None, path: str) -> Path | None:
    if base is None:
        return None
    try:
        target = (base / path).resolve()
        target.relative_to(base)
        return target
    except (OSError, ValueError, RuntimeError):
        return None


def _identity(target: Path | None) -> tuple[int, int] | None:
    if target is None:
        return None
    try:
        info = os.stat(target)
    except OSError:
        return None
    if stat.S_ISREG(info.st_mode):
        return info.st_dev, info.st_ino
    return None


class ManifestGuard:
    """Track manifest targets and total artifact bytes during one verification."""

    def __init__(self, base: Path | None) -> None:
        self.base = base
        self.paths: set[str] = set()
        self.targets: set[Path] = set()
        self.identities: set[tuple[int, int]] = set()
        self.total_bytes = 0

    def reject(
        self,
        item: dict[str, Any],
        path: str,
        entries: list[ArtifactAuditEntry],
        findings: list[Finding],
    ) -> bool:
        """Record and reject noncanonical, duplicate, or hard-linked manifest entries."""
        problem = self._path_problem(item, path)
        if problem is None:
            problem = self._duplicate_problem(path)
        if problem is None:
            problem = self._hardlink_problem(path)
        if problem is None:
            return False
        failure(item, path, problem[0], problem[1], entries, findings)
        return True

    def _path_problem(self, item: dict[str, Any], path: str) -> tuple[str, str] | None:
        values = [path]
        for key in ("path", "relative_path"):
            value = item.get(key)
            if isinstance(value, str):
                values.append(value)
        for value in values:
            if canonical_relative_path(value) is None:
                return (
                    "UNSAFE_ARTIFACT_PATH",
                    f"Rejected artifact path {value!r}: manifest paths must be canonical "
                    "POSIX relative paths without backslashes, empty segments, '.' or '..'.",
                )
        return None

    def _duplicate_problem(self, path: str) -> tuple[str, str] | None:
        target = _resolved_target(self.base, path)
        identity = _identity(target)
        duplicate = (
            path in self.paths
            or (target is not None and target in self.targets)
            or (identity is not None and identity in self.identities)
        )
        self.paths.add(path)
        if target is not None:
            self.targets.add(target)
        if identity is not None:
            self.identities.add(identity)
        if duplicate:
            return (
                "DUPLICATE_ARTIFACT_PATH",
                f"Artifact manifest declares duplicate or aliased target '{path}'.",
            )
        return None

    def _hardlink_problem(self, path: str) -> tuple[str, str] | None:
        target = _resolved_target(self.base, path)
        if target is None:
            return None
        try:
            info = os.lstat(target)
        except FileNotFoundError:
            return None
        if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            return (
                "ARTIFACT_HARDLINK_REJECTED",
                f"Rejected artifact '{path}': hard-linked artifact files are not allowed.",
            )
        return None

    def read(self, path: Path) -> tuple[str, int]:
        if self.base is None:
            raise InputSafetyError("Artifact directory was not supplied.")
        remaining = MAX_TOTAL_ARTIFACT_BYTES - self.total_bytes
        digest, size = hash_artifact(
            self.base, path, limit=min(MAX_ARTIFACT_BYTES, remaining)
        )
        self.total_bytes += size
        return digest, size
