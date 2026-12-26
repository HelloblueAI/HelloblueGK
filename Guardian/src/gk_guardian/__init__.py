"""GK Guardian Phase 1 — Independent, read-only engineering evidence verifier."""

from .models import (
    EVIDENCE_HYBRID,
    EVIDENCE_PHYSICAL,
    EVIDENCE_SIMULATED,
    EVIDENCE_UNKNOWN,
    GUARDIAN_SCHEMA_VERSION,
    VERDICT_FAILED,
    VERDICT_INCOMPLETE,
    VERDICT_VERIFIED,
    GuardianReport,
)
from .report import render_json_report, render_markdown_report
from .verifier import verify_report_data, verify_report_file

__all__ = [
    "EVIDENCE_HYBRID",
    "EVIDENCE_PHYSICAL",
    "EVIDENCE_SIMULATED",
    "EVIDENCE_UNKNOWN",
    "GUARDIAN_SCHEMA_VERSION",
    "GuardianReport",
    "VERDICT_FAILED",
    "VERDICT_INCOMPLETE",
    "VERDICT_VERIFIED",
    "render_json_report",
    "render_markdown_report",
    "verify_report_data",
    "verify_report_file",
]
