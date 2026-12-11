#!/usr/bin/env python3
"""
Deterministic cyclomatic complexity audit for C# and Python production trees.
Outputs JSON and exits non-zero when any symbol exceeds --fail-threshold.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Iterable, Iterator

CS_KEYWORD_DECISION_RE = re.compile(
    r"\b(if|else\s+if|while|for|foreach|case|catch)\b"
)
CS_METHOD_HEAD_RE = re.compile(
    r"(?:public|private|protected|internal|static|async|virtual|override|sealed|partial|\s)+"
    r"[\w<>,\s\[\]?]+\s+(\w+)\s*\([^;{]*\)\s*(?:where[^{]+)?\{",
    re.MULTILINE,
)

DEFAULT_CS_SKIP_DIR_NAMES = {"Tests", "bin", "obj", "TestResults-audit", "__pycache__"}


@dataclass
class Finding:
    language: str
    file: str
    symbol: str
    complexity: int
    line: int
    severity: str  # advisory | fail


def iter_files(roots: list[str], suffix: str, skip_dirs: set[str], repo: Path) -> Iterator[Path]:
    if roots:
        for root in roots:
            base = repo / root
            if not base.exists():
                continue
            for path in base.rglob(f"*{suffix}"):
                if any(part in skip_dirs for part in path.parts):
                    continue
                yield path
    else:
        for path in repo.rglob(f"*{suffix}"):
            if any(part in skip_dirs for part in path.parts):
                continue
            if suffix == ".py" and path.is_relative_to(repo / ".github" / "scripts"):
                continue
            yield path


def strip_csharp_comments_and_strings(text: str) -> str:
    """Remove strings/chars and comments so complexity counts ignore literals."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text.startswith("//", i):
            i = text.find("\n", i)
            if i == -1:
                break
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end == -1:
                break
            i = end + 2
            continue
        ch = text[i]
        if ch == '"':
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == '"':
                    i += 1
                    break
                i += 1
            continue
        if ch == "'":
            i += 1
            while i < n and text[i] != "'":
                if text[i] == "\\":
                    i += 2
                    continue
                i += 1
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def iter_csharp_methods(text: str) -> Iterator[tuple[str, str, int]]:
    """Yield (name, body, start_line) using brace-balanced extraction."""
    cleaned = strip_csharp_comments_and_strings(text)
    lines = cleaned.splitlines()
    joined = "\n".join(lines)
    for match in CS_METHOD_HEAD_RE.finditer(joined):
        name = match.group(1)
        if name in {"get", "set", "add", "remove"}:
            continue
        brace_start = match.end() - 1
        if brace_start >= len(joined) or joined[brace_start] != "{":
            continue
        depth = 0
        end = brace_start
        for idx in range(brace_start, len(joined)):
            if joined[idx] == "{":
                depth += 1
            elif joined[idx] == "}":
                depth -= 1
                if depth == 0:
                    end = idx + 1
                    break
        body = joined[brace_start:end]
        start_line = joined.count("\n", 0, match.start()) + 1
        yield name, body, start_line


def csharp_complexity(body: str) -> int:
    # McCabe: 1 + decision points (&&/||/? are not word characters — count explicitly)
    decisions = len(CS_KEYWORD_DECISION_RE.findall(body))
    decisions += body.count("&&")
    decisions += body.count("||")
    decisions += body.count("?")
    return 1 + decisions


class ComplexityVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.findings: list[tuple[str, int, int]] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._record(node)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._record(node)
        self.generic_visit(node)

    def _record(self, node: ast.AST) -> None:
        complexity = python_complexity(node)
        self.findings.append((getattr(node, "name", "<lambda>"), complexity, node.lineno))


def python_complexity(node: ast.AST) -> int:
    """McCabe complexity for a Python function AST node."""
    complexity = 1
    for child in ast.walk(node):
        if child is node:
            continue
        if isinstance(child, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith)):
            complexity += 1
        elif isinstance(child, ast.ExceptHandler):
            complexity += 1
        elif isinstance(child, ast.BoolOp):
            complexity += len(child.values) - 1
        elif isinstance(child, ast.comprehension):
            complexity += 1
    return complexity


def scan_csharp(
    repo: Path,
    roots: list[str],
    advisory: int,
    fail: int,
) -> list[Finding]:
    findings: list[Finding] = []
    for path in iter_files(roots, ".cs", DEFAULT_CS_SKIP_DIR_NAMES, repo):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for name, body, line in iter_csharp_methods(text):
            score = csharp_complexity(body)
            if score < advisory:
                continue
            severity = "fail" if score > fail else "advisory"
            findings.append(
                Finding(
                    language="csharp",
                    file=str(path.relative_to(repo)),
                    symbol=name,
                    complexity=score,
                    line=line,
                    severity=severity,
                )
            )
    return findings


def scan_python(
    repo: Path,
    roots: list[str],
    advisory: int,
    fail: int,
) -> list[Finding]:
    findings: list[Finding] = []
    skip_dirs = DEFAULT_CS_SKIP_DIR_NAMES | {"__pycache__"}
    for path in iter_files(roots, ".py", skip_dirs, repo):
        try:
            source = path.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(source, filename=str(path))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        visitor = ComplexityVisitor()
        visitor.visit(tree)
        for name, score, line in visitor.findings:
            if score < advisory:
                continue
            severity = "fail" if score > fail else "advisory"
            findings.append(
                Finding(
                    language="python",
                    file=str(path.relative_to(repo)),
                    symbol=name,
                    complexity=score,
                    line=line,
                    severity=severity,
                )
            )
    return findings


def build_report(
    repo: Path,
    advisory: int,
    fail: int,
    cs_roots: list[str],
    py_roots: list[str],
) -> dict:
    all_findings = scan_csharp(repo, cs_roots, advisory, fail) + scan_python(
        repo, py_roots, advisory, fail
    )
    all_findings.sort(key=lambda f: (-f.complexity, f.file, f.symbol))
    fail_count = sum(1 for f in all_findings if f.severity == "fail")
    advisory_count = sum(1 for f in all_findings if f.severity == "advisory")
    status = "fail" if fail_count else "pass"
    return {
        "check": "cyclomatic-complexity",
        "status": status,
        "advisoryThreshold": advisory,
        "failThreshold": fail,
        "advisoryCount": advisory_count,
        "failCount": fail_count,
        "findings": [asdict(f) for f in all_findings],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--advisory-threshold", type=int, default=15)
    parser.add_argument("--fail-threshold", type=int, default=30)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--csharp-root", action="append", default=[])
    parser.add_argument("--python-root", action="append", default=[])
    args = parser.parse_args(argv)

    repo = args.repo.resolve()
    cs_roots = args.csharp_root or []
    py_roots = args.python_root or []

    report = build_report(repo, args.advisory_threshold, args.fail_threshold, cs_roots, py_roots)
    payload = json.dumps(report, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
    else:
        print(payload)

    return 1 if report["status"] == "fail" else 0


if __name__ == "__main__":
    sys.exit(main())