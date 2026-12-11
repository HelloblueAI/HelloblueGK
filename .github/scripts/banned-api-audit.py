#!/usr/bin/env python3
"""
Deterministic banned-API / unsafe-pattern scan for C# and Python production code.
Fails closed on any ERROR-level match.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Iterator

CS_RULES: list[tuple[str, re.Pattern[str], str]] = [
    (
        "csharp-unsafe-keyword",
        re.compile(
            r"\bunsafe\s+(class|struct|interface|delegate|void|static|fixed|partial|\{)"
        ),
        "unsafe context keyword",
    ),
    ("csharp-binaryformatter", re.compile(r"\bBinaryFormatter\b"), "BinaryFormatter"),
    ("csharp-marshal", re.compile(r"\bMarshal\.[A-Za-z0-9_]+\s*\("), "Marshal.* interop"),
    (
        "csharp-assembly-loadfrom",
        re.compile(r"\bAssembly\.LoadFrom\s*\("),
        "Assembly.LoadFrom",
    ),
    (
        "csharp-assembly-loadfile",
        re.compile(r"\bAssembly\.LoadFile\s*\("),
        "Assembly.LoadFile",
    ),
]

PY_RULES: list[tuple[str, re.Pattern[str], str]] = [
    ("python-eval", re.compile(r"\beval\s*\("), "eval()"),
    ("python-exec", re.compile(r"\bexec\s*\("), "exec()"),
    ("python-pickle-loads", re.compile(r"\bpickle\.loads\s*\("), "pickle.loads()"),
    (
        "python-subprocess-shell-true",
        re.compile(r"subprocess\.[A-Za-z_]+\([^)]*shell\s*=\s*True"),
        "subprocess shell=True",
    ),
    (
        "python-os-system",
        re.compile(r"\bos\.system\s*\("),
        "os.system()",
    ),
]

YAML_UNSAFE_LOAD = re.compile(r"yaml\.load\s*\(")
YAML_SAFE_LOAD = re.compile(r"yaml\.load\s*\([^)]*Loader\s*=\s*yaml\.(loader\.)?SafeLoader")

SKIP_DIRS = {"Tests", "bin", "obj", "TestResults-audit", "__pycache__"}


@dataclass
class Match:
    rule_id: str
    language: str
    file: str
    line: int
    excerpt: str
    message: str


def iter_source_files(repo: Path, suffix: str) -> Iterator[Path]:
    for path in repo.rglob(f"*{suffix}"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if suffix == ".py" and path.is_relative_to(repo / ".github" / "scripts"):
            # Audit helper sources contain pattern literals; production scan is app + viz scripts.
            continue
        yield path


def strip_csharp_line_comment(line: str) -> str:
    in_string = False
    for idx, ch in enumerate(line):
        if ch == '"' and (idx == 0 or line[idx - 1] != "\\"):
            in_string = not in_string
        if not in_string and line.startswith("//", idx):
            return line[:idx]
    return line


def scan_file(path: Path, repo: Path, rules: list[tuple[str, re.Pattern[str], str]], language: str) -> list[Match]:
    matches: list[Match] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return matches

    for lineno, raw in enumerate(lines, start=1):
        line = raw
        if language == "csharp":
            line = strip_csharp_line_comment(line)
        for rule_id, pattern, message in rules:
            if rule_id == "csharp-unsafe-keyword" and language == "csharp":
                # Ignore regex / string mentions like "unsafe" in patterns
                if '"' in raw and "unsafe" in raw and "unsafe" not in line.replace(" ", ""):
                    continue
            if pattern.search(line):
                matches.append(
                    Match(
                        rule_id=rule_id,
                        language=language,
                        file=str(path.relative_to(repo)),
                        line=lineno,
                        excerpt=raw.strip()[:200],
                        message=message,
                    )
                )
        if language == "python" and YAML_UNSAFE_LOAD.search(line) and not YAML_SAFE_LOAD.search(line):
            matches.append(
                Match(
                    rule_id="python-yaml-unsafe-load",
                    language="python",
                    file=str(path.relative_to(repo)),
                    line=lineno,
                    excerpt=raw.strip()[:200],
                    message="yaml.load without SafeLoader",
                )
            )
    return matches


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    repo = args.repo.resolve()
    all_matches: list[Match] = []
    for path in iter_source_files(repo, ".cs"):
        all_matches.extend(scan_file(path, repo, CS_RULES, "csharp"))
    for path in iter_source_files(repo, ".py"):
        all_matches.extend(scan_file(path, repo, PY_RULES, "python"))

    report = {
        "check": "banned-api",
        "status": "fail" if all_matches else "pass",
        "matchCount": len(all_matches),
        "matches": [asdict(m) for m in all_matches],
    }
    payload = json.dumps(report, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
    else:
        print(payload)
    return 1 if all_matches else 0


if __name__ == "__main__":
    sys.exit(main())