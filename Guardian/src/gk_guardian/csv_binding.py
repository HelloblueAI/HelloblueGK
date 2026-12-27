"""Bind a verified CSV input file to its declared artifact manifest."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .models import Finding


def _manifest_path(item: dict[str, Any]) -> str | None:
    value = item.get("path")
    if value is None:
        value = item.get("relative_path")
    return value.strip() if isinstance(value, str) and value.strip() else None


def _same_file(candidate: Path, actual: Path) -> bool:
    try:
        return candidate.resolve() == actual.resolve()
    except (OSError, ValueError, RuntimeError):
        return False


def check_csv_binding(
    csv_path: Path,
    content: bytes,
    payload: dict[str, Any],
    artifacts_dir: str | Path | None,
) -> list[Finding]:
    """Ensure the CSV being audited is itself covered by the supplied manifest.

    Other verified artifacts cannot establish the integrity of the audited CSV.
    """
    artifacts = payload.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        return []

    base = Path(artifacts_dir) if artifacts_dir is not None else csv_path.parent
    digest = hashlib.sha256(content).hexdigest()
    matched = False
    findings: list[Finding] = []
    for item in artifacts:
        if not isinstance(item, dict):
            continue
        rel = _manifest_path(item)
        if rel is None:
            continue
        if chr(0) in rel:
            continue
        if not _same_file(base / rel, csv_path):
            continue
        matched = True
        expected = item.get("sha256")
        if isinstance(expected, str) and expected.strip().lower() != digest:
            findings.append(
                Finding(
                    code="CSV_INPUT_SHA256_MISMATCH",
                    category="failed",
                    subject="input",
                    message=(
                        f"The audited CSV '{csv_path}' does not match the SHA-256 digest "
                        f"declared for manifest artifact '{rel}'."
                    ),
                )
            )
    if not matched:
        findings.append(
            Finding(
                code="CSV_INPUT_NOT_IN_MANIFEST",
                category="missing",
                subject="input",
                message=(
                    f"The audited CSV '{csv_path}' is not listed in the artifact manifest; "
                    "other artifacts do not establish its integrity."
                ),
            )
        )
    return findings
