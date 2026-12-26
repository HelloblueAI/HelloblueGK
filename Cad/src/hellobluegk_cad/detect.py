"""Detect an optional CadQuery install without requiring it for the .NET build."""

from __future__ import annotations

import importlib
import sys
from typing import Any


def detect_cadquery() -> dict[str, Any]:
    result: dict[str, Any] = {
        "ok": False,
        "python_executable": sys.executable,
        "python_version": sys.version.split()[0],
        "cadquery_available": False,
        "cadquery_version": None,
        "ocp_available": False,
        "ocp_version": None,
    }
    try:
        cadquery = importlib.import_module("cadquery")
    except ImportError as exc:
        result["code"] = "CADQUERY_MISSING"
        result["message"] = "CadQuery is not importable in this interpreter."
        result["details"] = {"error": str(exc)}
        return result

    result["cadquery_available"] = True
    result["cadquery_version"] = getattr(cadquery, "__version__", None)

    try:
        ocp = importlib.import_module("OCP")
        result["ocp_available"] = True
        result["ocp_version"] = getattr(ocp, "__version__", None)
    except ImportError as exc:
        result["code"] = "OCP_MISSING"
        result["message"] = "CadQuery imported, but OCP is not importable."
        result["details"] = {"error": str(exc)}
        return result

    result["ok"] = True
    result["code"] = "CADQUERY_AVAILABLE"
    result["message"] = "CadQuery and OCP are importable."
    return result
