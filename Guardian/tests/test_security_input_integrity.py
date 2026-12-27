"""Regression tests for Guardian input, filesystem, and output security controls."""

from __future__ import annotations

from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import socket
import stat
import tempfile
import time
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from typing import Any, Iterator

from gk_guardian import checks, io_safety
from gk_guardian.__main__ import main
from gk_guardian.explanation_safety import check_explanation_safety, detect_prompt_injection
from gk_guardian.policy import load_evidence_policy, parse_evidence_policy
from gk_guardian.report import (
    UnsafeOutputPathError,
    render_json_report,
    render_markdown_report,
    write_report_output,
)
from gk_guardian.verifier import verify_report_data, verify_report_file

VERIFIED = "VERIFIED_REQUIRES_HUMAN_REVIEW"
FAILED = "FAILED"


@contextmanager
def no_hang(seconds: int = 3) -> Iterator[None]:
    """Fail a test instead of hanging if a special file blocks."""
    def expired(signum: int, frame: Any) -> None:
        raise AssertionError("Operation blocked on a special file.")

    previous = signal.signal(signal.SIGALRM, expired)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


class SecurityFixture(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()
        self.spec = self.artifacts / "spec.txt"
        self.spec.write_text("civilian steel beam specification\n", encoding="utf-8")
        self.report_path = self.root / "report.json"
        self.policy_path = self.root / "policy.json"
        self.policy: dict[str, Any] = {
            "policy_version": "1.0.0",
            "required_artifact_paths": ["spec.txt"],
            "require_complete_directory_coverage": True,
            "acceptance_criteria": {
                "beam": {
                    "deflection_mm": {"expected_unit": "mm", "max_relative_error": 0.01},
                }
            },
        }
        self.payload: dict[str, Any] = {
            "schema_version": "1.0.0",
            "evidence_type": "simulated",
            "generated_at_utc": "2026-12-26T00:00:00Z",
            "git": {"commit_sha": "a" * 40},
            "ci": {"run_url": "https://ci.example/run/1"},
            "environment": {"os": "Linux", "machine": "x86_64", "python_version": "3.12.0"},
            "benchmarks": {
                "beam": {
                    "ok": True,
                    "solver": "calculix",
                    "solver_version": "2.21",
                    "measured": {"deflection_mm": 1.0},
                    "analytical": {"deflection_mm": 1.0},
                    "relative_error": {"deflection_mm": 0.0},
                    "tolerance": {"deflection_mm": 0.01},
                    "units": {"deflection_mm": "mm"},
                }
            },
            "artifacts": [self.entry()],
        }

    @property
    def bench(self) -> dict[str, Any]:
        return self.payload["benchmarks"]["beam"]

    def entry(self, name: str = "spec.txt", actual: Path | None = None) -> dict[str, Any]:
        target = actual if actual is not None else self.artifacts / name
        return {
            "benchmark": "beam",
            "role": "input_specification",
            "path": name,
            "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        }

    def save(self, raw: str | None = None) -> None:
        self.report_path.write_text(
            json.dumps(self.payload) if raw is None else raw, encoding="utf-8"
        )
        self.policy_path.write_text(json.dumps(self.policy), encoding="utf-8")

    def verify(self, raw: str | None = None, *, policy: bool = True) -> Any:
        self.save(raw)
        return verify_report_file(
            self.report_path,
            artifacts_dir=self.artifacts,
            policy_path=self.policy_path if policy else None,
        )

    def cli(self, *args: str, report: Path | None = None, artifacts: bool = True) -> tuple[int, str, str]:
        argv = ["verify", str(report or self.report_path)]
        if artifacts:
            argv.extend(["--artifacts-dir", str(self.artifacts)])
        argv.extend(args)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def codes(self, report: Any) -> set[str]:
        return {finding.code for finding in report.failed + report.missing}

    def assertFailed(self, report: Any, code: str | None = None) -> None:
        self.assertEqual(report.verdict, FAILED, render_json_report(report))
        if code is not None:
            self.assertIn(code, self.codes(report))
        text = render_json_report(report)
        json.loads(text, parse_constant=lambda value: self.fail(f"Nonstandard JSON: {value}"))
        text.encode("utf-8")
        self.assertNotEqual(report.assessment.evidence_completeness.status, "COMPLETE")

    def csv_inputs(self) -> tuple[Path, Path]:
        source = Path(__file__).resolve().parents[1] / "examples" / "external_steel_beam"
        csv_path = self.root / "results.csv"
        metadata = self.root / "metadata.json"
        csv_path.write_bytes((source / "steel_beam_results.csv").read_bytes())
        metadata.write_bytes((source / "steel_beam_metadata.json").read_bytes())
        return csv_path, metadata


class TestOutputSanitization(SecurityFixture):
    def test_baseline_is_verified(self) -> None:
        report = self.verify()
        self.assertEqual(report.verdict, VERIFIED, render_json_report(report))

    def test_markdown_escapes_links_html_and_terminal_controls(self) -> None:
        attack = (
            "![image](https://example.invalid/a.png) [link](https://example.invalid) "
            "<img src=x onerror=alert(1)> <script>alert(1)</script> "
            + chr(27) + "[31mRED" + chr(27) + "]8;;https://example.invalid" + chr(7)
            + "LINK" + chr(27) + "]8;;" + chr(7)
            + chr(0x202E) + "reversed" + chr(0x2066) + " | injected"
        )
        report = self.verify()
        bench = report.benchmarks[0]
        metric = replace(bench.metrics[0], metric=attack, unit=attack, absolute_tolerance=0.1)
        bench = replace(bench, name=attack, metrics=[metric])
        finding = replace(report.passed[0], subject=attack, message=attack)
        report = replace(
            report,
            source_path=attack,
            benchmarks=[bench],
            provenance=[replace(report.provenance[0], value=attack, message=attack)],
            artifacts=[replace(report.artifacts[0], path=attack, role=attack, message=attack)],
            passed=[finding],
            failed=[finding],
            missing=[finding],
            human_review=[finding],
            policy_version=attack,
        )
        rendered = render_markdown_report(report)
        for forbidden in (
            "<img", "<script", "![image]", "[link](https://", chr(27), chr(7),
            chr(0x202E), chr(0x2066), " | injected",
        ):
            with self.subTest(forbidden=repr(forbidden)):
                self.assertNotIn(forbidden, rendered)
        self.assertIn("&lt;img", rendered)
        self.assertIn("RED", rendered)

    def test_end_to_end_markdown_sanitizes_submitted_fields(self) -> None:
        attack = "<img src=x>" + chr(0x202E) + chr(27) + "[2J"
        self.payload["ci"]["run_url"] = "https://ci.example/" + attack
        self.payload["environment"]["os"] = attack
        self.payload["benchmarks"] = {"beam" + attack: self.bench}
        self.payload["artifacts"][0]["benchmark"] = "beam" + attack
        self.save()
        code, out, err = self.cli()
        self.assertNotIn("Traceback", err)
        self.assertNotIn("<img", out)
        self.assertNotIn(chr(0x202E), out)
        self.assertNotIn(chr(27), out)
        self.assertIn("&lt;img", out)
        self.assertIn(code, (0, 1, 2))

    def test_cli_errors_are_sanitized(self) -> None:
        self.save()
        bad = str(self.root / ("out" + chr(27) + "[31m" + chr(0x202E)))
        Path(bad).mkdir()
        code, _, err = self.cli("--json-out", bad)
        self.assertEqual(code, 1)
        self.assertIn("Refusing to write", err)
        self.assertNotIn(chr(27), err)
        self.assertNotIn(chr(0x202E), err)

        err_stream = io.StringIO()
        with redirect_stderr(err_stream), self.assertRaises(SystemExit):
            main(["verify", str(self.report_path), "--unknown" + chr(27) + "[2J" + chr(0x202E)])
        self.assertNotIn(chr(27), err_stream.getvalue())
        self.assertNotIn(chr(0x202E), err_stream.getvalue())

    def test_benign_markdown_remains_readable(self) -> None:
        rendered = render_markdown_report(self.verify())
        self.assertIn(chr(96) + "deflection_mm" + chr(96), rendered)
        self.assertIn("deflection_mm", rendered)


class TestDirectoryAndArtifactContainment(SecurityFixture):
    def test_walk_onerror_marks_directory_incomplete(self) -> None:
        self.bench["details"] = {"case_dir": "case"}
        case = self.artifacts / "case"
        case.mkdir()
        (case / "data.txt").write_text("data", encoding="utf-8")
        self.payload["artifacts"].append(self.entry("case/data.txt"))
        real_walk = os.walk

        def failing_walk(top: Any, *args: Any, **kwargs: Any) -> Iterator[Any]:
            callback = kwargs.get("onerror")
            self.assertIsNotNone(callback)
            yield from real_walk(top, *args, **kwargs)
            callback(PermissionError(13, "Permission denied", str(case / "private")))

        with unittest.mock.patch.object(checks.os, "walk", side_effect=failing_walk):
            report = self.verify()
        self.assertNotEqual(report.verdict, VERIFIED)
        self.assertIn("DIRECTORY_TRAVERSAL_ERROR", self.codes(report))
        self.assertIn("INCOMPLETE_DIRECTORY_COVERAGE", self.codes(report))
        self.assertNotEqual(report.assessment.evidence_completeness.status, "COMPLETE")
        self.assertFalse(
            any(
                f.code == "SOURCE_ARTIFACT_ACCOUNTED" and f.subject == "beam.case_dir"
                for f in report.passed
            )
        )

    def test_unreadable_subdirectory_is_not_complete(self) -> None:
        self.bench["details"] = {"case_dir": "case"}
        private = self.artifacts / "case" / "private"
        private.mkdir(parents=True)
        (private / "hidden.txt").write_text("hidden", encoding="utf-8")
        data = self.artifacts / "case" / "data.txt"
        data.write_text("data", encoding="utf-8")
        self.payload["artifacts"].append(self.entry("case/data.txt"))
        private.chmod(0)
        try:
            if os.geteuid() == 0:
                # Root bypasses permission bits; simulate the same traversal failure.
                real_scandir = os.scandir

                def restricted(path: Any = ".") -> Any:
                    if os.fspath(path) == str(private):
                        raise PermissionError(13, "Permission denied", str(private))
                    return real_scandir(path)

                with unittest.mock.patch("os.scandir", side_effect=restricted):
                    report = self.verify()
            else:
                report = self.verify()
        finally:
            private.chmod(0o700)
        self.assertNotEqual(report.verdict, VERIFIED)
        self.assertIn("DIRECTORY_TRAVERSAL_ERROR", self.codes(report))
        self.assertNotEqual(report.assessment.evidence_completeness.status, "COMPLETE")

    def test_hardlinked_artifact_is_rejected_without_disclosure(self) -> None:
        outside = self.root / "outside-secret.txt"
        content = b"synthetic confidential content with a distinctive length"
        outside.write_bytes(content)
        linked = self.artifacts / "linked.txt"
        os.link(outside, linked)
        entry = self.entry("linked.txt")
        entry["size_bytes"] = 1
        self.payload["artifacts"].append(entry)
        report = self.verify()
        self.assertFailed(report, "ARTIFACT_HARDLINK_REJECTED")
        rendered = render_json_report(report)
        actual = [a for a in report.artifacts if a.path == "linked.txt"]
        self.assertEqual(len(actual), 1)
        self.assertIsNone(actual[0].actual_sha256)
        messages = " ".join(
            [a.message for a in report.artifacts]
            + [f.message for f in report.failed + report.missing + report.passed]
        )
        self.assertNotIn(f"{len(content)} bytes", messages)
        self.assertNotIn("found ", messages)
        self.assertNotIn(entry["sha256"][:12], messages)
        self.assertNotIn("ARTIFACT_SIZE_MISMATCH", rendered)

    def test_hardlink_created_before_open_is_rejected(self) -> None:
        outside = self.root / "outside.txt"
        real_open = io_safety._open_contained

        def racing_open(base: Path, path: Path, flags: int) -> int:
            os.link(path, outside)
            return real_open(base, path, flags)

        with unittest.mock.patch.object(io_safety, "_open_contained", side_effect=racing_open):
            report = self.verify()
        self.assertFailed(report, "ARTIFACT_HARDLINK_REJECTED")
        self.assertIsNone(report.artifacts[0].actual_sha256)

    def test_unlisted_hardlink_in_scanned_directory_fails(self) -> None:
        outside = self.root / "outside.txt"
        outside.write_text("outside", encoding="utf-8")
        os.link(outside, self.artifacts / "extra.txt")
        self.policy["require_full_artifacts_scan"] = True
        self.assertFailed(self.verify(), "ARTIFACT_HARDLINK_REJECTED")

    def test_policy_requires_full_scan_without_case_dir(self) -> None:
        for name in ("extra.txt", ".hidden"):
            with self.subTest(name=name):
                extra = self.artifacts / name
                extra.write_text("unlisted", encoding="utf-8")
                try:
                    self.policy.pop("require_full_artifacts_scan", None)
                    self.assertEqual(self.verify().verdict, VERIFIED)
                    self.policy["require_full_artifacts_scan"] = True
                    report = self.verify()
                    self.assertNotEqual(report.verdict, VERIFIED)
                    self.assertIn("INCOMPLETE_DIRECTORY_COVERAGE", self.codes(report))
                    self.assertEqual(report.assessment.evidence_completeness.status, "INCOMPLETE")
                finally:
                    extra.unlink()
        self.policy["require_full_artifacts_scan"] = True
        self.assertEqual(self.verify().verdict, VERIFIED)

    def test_full_scan_requires_artifacts_directory_and_valid_policy(self) -> None:
        self.policy["require_full_artifacts_scan"] = True
        self.save()
        report = verify_report_file(self.report_path, policy_path=self.policy_path)
        self.assertNotEqual(report.verdict, VERIFIED)
        self.assertIn("UNVERIFIED_DIRECTORY_CONTENTS", self.codes(report))

        self.payload["artifacts"] = []
        report = self.verify()
        self.assertNotEqual(report.verdict, VERIFIED)
        self.assertIn("INCOMPLETE_DIRECTORY_COVERAGE", self.codes(report))

        for value in ("yes", 1, None):
            with self.subTest(value=value):
                policy = parse_evidence_policy({"require_full_artifacts_scan": value})
                self.assertTrue(policy.parse_errors)
        conflict = parse_evidence_policy(
            {"require_full_artifacts_scan": True, "require_complete_directory_coverage": False}
        )
        self.assertTrue(conflict.parse_errors)


class TestBoundedInputs(SecurityFixture):
    def test_file_size_limits(self) -> None:
        self.save()
        with unittest.mock.patch("gk_guardian.verifier.MAX_REPORT_BYTES", 32):
            self.assertFailed(verify_report_file(self.report_path), "INPUT_LIMIT_EXCEEDED")
        with unittest.mock.patch("gk_guardian.policy.MAX_POLICY_BYTES", 8):
            policy = load_evidence_policy(self.policy_path)
            self.assertTrue(policy.parse_errors)
            self.assertIn("exceeds", policy.parse_errors[0])
        csv_path, metadata = self.csv_inputs()
        with unittest.mock.patch("gk_guardian.csv_adapter.MAX_METADATA_BYTES", 8):
            report = verify_report_file(csv_path, metadata_path=metadata)
            self.assertFailed(report, "CORRUPTED_METADATA")
        with unittest.mock.patch("gk_guardian.artifact_safety.MAX_ARTIFACT_BYTES", 4):
            self.assertFailed(self.verify(), "INPUT_LIMIT_EXCEEDED")

    def test_json_depth_limit_for_all_inputs(self) -> None:
        nested = "[" * 100 + "0" + "]" * 100
        raw = json.dumps(self.payload)[:-1] + ', "extra": ' + nested + "}"
        self.assertFailed(self.verify(raw), "INPUT_LIMIT_EXCEEDED")

        self.policy_path.write_text('{"description": ' + nested + "}", encoding="utf-8")
        self.assertTrue(load_evidence_policy(self.policy_path).parse_errors)

        csv_path, metadata = self.csv_inputs()
        metadata.write_text('{"git": ' + nested + "}", encoding="utf-8")
        self.assertFailed(verify_report_file(csv_path, metadata_path=metadata), "CORRUPTED_METADATA")

    def test_brackets_inside_json_strings_do_not_count_as_depth(self) -> None:
        self.payload["description"] = "[" * 200 + chr(92) + '"' + "{" * 200
        self.assertEqual(self.verify().verdict, VERIFIED)

    def test_csv_row_column_and_field_limits(self) -> None:
        csv_path, metadata = self.csv_inputs()
        original = csv_path.read_text(encoding="utf-8")
        lines = original.splitlines()
        cases = [
            ("rows", original.rstrip() + chr(10) + (lines[1] + chr(10)) * 3, "MAX_CSV_ROWS", 2),
            ("columns", original, "MAX_CSV_COLUMNS", 2),
            ("fields", original, "MAX_CSV_FIELD_CHARS", 3),
        ]
        for label, content, constant, limit in cases:
            with self.subTest(label=label):
                csv_path.write_text(content, encoding="utf-8")
                with unittest.mock.patch("gk_guardian.csv_adapter." + constant, limit):
                    report = verify_report_file(csv_path, metadata_path=metadata)
                self.assertFailed(report, "INPUT_LIMIT_EXCEEDED")

    def test_metric_artifact_and_directory_count_limits(self) -> None:
        self.bench["measured"]["second_mm"] = 1.0
        with unittest.mock.patch("gk_guardian.verification_safety.MAX_METRICS", 1):
            self.assertFailed(self.verify(), "INPUT_LIMIT_EXCEEDED")
        del self.bench["measured"]["second_mm"]

        other = self.artifacts / "other.txt"
        other.write_text("other", encoding="utf-8")
        self.payload["artifacts"].append(self.entry("other.txt"))
        with unittest.mock.patch("gk_guardian.verification_safety.MAX_ARTIFACTS", 1):
            self.assertFailed(self.verify(), "INPUT_LIMIT_EXCEEDED")

        self.policy["require_full_artifacts_scan"] = True
        with unittest.mock.patch("gk_guardian.checks.MAX_DIRECTORY_ENTRIES", 1):
            report = self.verify()
        self.assertNotEqual(report.verdict, VERIFIED)
        self.assertIn("DIRECTORY_TRAVERSAL_ERROR", self.codes(report))

    def test_fifo_inputs_are_rejected_without_hanging(self) -> None:
        self.save()
        fifo = self.root / "pipe.json"
        os.mkfifo(fifo)
        csv_path, _ = self.csv_inputs()
        fifo_csv = self.root / "pipe.csv"
        os.mkfifo(fifo_csv)
        with no_hang():
            self.assertFailed(
                verify_report_file(csv_path, metadata_path=fifo), "CORRUPTED_METADATA"
            )
            self.assertFailed(verify_report_file(fifo), "REPORT_FILE_NOT_FOUND")
            self.assertFailed(verify_report_file(fifo_csv), "REPORT_FILE_NOT_FOUND")
            self.assertTrue(load_evidence_policy(fifo).parse_errors)
            code, _, err = self.cli(
                "--metadata", str(fifo), "--json-out", str(self.root / "out.json"),
                report=csv_path, artifacts=False,
            )
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)

    def test_other_nonregular_inputs_are_rejected(self) -> None:
        sock_path = self.root / "socket"
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(sock.close)
        sock.bind(str(sock_path))
        for path in (self.root, sock_path, Path(os.devnull)):
            with self.subTest(path=str(path)), no_hang():
                with self.assertRaises(io_safety.InputSafetyError):
                    io_safety.read_regular_file(path)


class TestStructuredFailures(SecurityFixture):
    def assertCliFailure(self, raw: str) -> dict[str, Any]:
        self.save(raw)
        output = self.root / "result.json"
        code, out, err = self.cli("--format", "json", "--json-out", str(output))
        self.assertNotEqual(code, 0)
        self.assertNotIn("Traceback", err)
        data = json.loads(out, parse_constant=lambda value: self.fail(f"Nonstandard JSON: {value}"))
        self.assertNotEqual(data["verdict"], VERIFIED)
        self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["verdict"], data["verdict"])
        return data

    def raw_with_number(self, field: str, token: str) -> str:
        self.bench[field]["deflection_mm"] = "NUMBER_TOKEN"
        raw = json.dumps(self.payload).replace('"NUMBER_TOKEN"', token)
        self.bench[field]["deflection_mm"] = 1.0
        return raw

    def test_extreme_numbers_fail_structurally(self) -> None:
        for token in (str(10 ** 400), "1" * 5000, "1e999", "1e-999", "-2.5e-999"):
            with self.subTest(token=token[:20]):
                data = self.assertCliFailure(self.raw_with_number("measured", token))
                self.assertEqual(data["verdict"], FAILED)

    def test_arithmetic_overflow_fails_structurally(self) -> None:
        self.bench["measured"]["deflection_mm"] = 1e308
        self.bench["analytical"]["deflection_mm"] = -1e308
        data = self.assertCliFailure(json.dumps(self.payload))
        self.assertEqual(data["verdict"], FAILED)

    def test_zero_and_subnormal_numbers_remain_valid(self) -> None:
        self.assertEqual(io_safety.parse_finite_float("0.0e-999"), 0.0)
        self.assertEqual(io_safety.parse_finite_float("-0"), 0.0)
        self.assertGreater(io_safety.parse_finite_float("5e-324"), 0.0)
        self.assertEqual(self.verify().verdict, VERIFIED)

    def test_csv_underflow_is_rejected(self) -> None:
        csv_path, metadata = self.csv_inputs()
        lines = csv_path.read_text(encoding="utf-8").splitlines()
        header = lines[0].split(",")
        row = lines[1].split(",")
        row[header.index("measured")] = "1e-999"
        lines[1] = ",".join(row)
        csv_path.write_text(chr(10).join(lines) + chr(10), encoding="utf-8")
        self.assertFailed(verify_report_file(csv_path, metadata_path=metadata), "INVALID_CSV_NUMBER")

    def test_invalid_paths_and_unicode_fail_structurally(self) -> None:
        for bad in ("spec.txt" + chr(0), "x" * 300, "bad" + chr(0xD800) + ".txt"):
            with self.subTest(path=repr(bad[:20])):
                self.payload["artifacts"][0]["path"] = bad
                data = self.assertCliFailure(json.dumps(self.payload))
                self.assertEqual(data["verdict"], FAILED)

        self.payload["artifacts"][0]["path"] = "spec.txt"
        self.payload["description"] = chr(0xD800)
        self.assertCliFailure(json.dumps(self.payload))
        del self.payload["description"]

        self.bench["details"] = {"case_dir": "case" + chr(0)}
        self.assertCliFailure(json.dumps(self.payload))
        del self.bench["details"]

        self.save()
        for bad_path in (str(self.root / ("a" + chr(0))), str(self.root / ("x" * 300))):
            with self.subTest(report_path=repr(bad_path[-10:])):
                report = verify_report_file(bad_path)
                self.assertFailed(report)
                self.assertTrue(load_evidence_policy(bad_path).parse_errors)

    def test_deep_json_and_in_memory_extremes(self) -> None:
        deep = "[" * 10000 + "]" * 10000
        self.save(deep)
        code, out, err = self.cli("--format", "json")
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)
        self.assertEqual(json.loads(out)["verdict"], FAILED)
        code, _, err = self.cli("--json-out", str(self.root / "deep-out.json"))
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)
        self.bench["measured"]["deflection_mm"] = 10 ** 400
        self.assertFailed(verify_report_data(self.payload, artifacts_dir=self.artifacts))

    def test_nonfinite_values_never_serialize_as_nonstandard_json(self) -> None:
        for token in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(token=token):
                data = self.assertCliFailure(self.raw_with_number("measured", token))
                self.assertEqual(data["verdict"], FAILED)


class TestCanonicalPathsAndDuplicates(SecurityFixture):
    def test_duplicate_json_keys_rejected_at_every_depth(self) -> None:
        base = json.dumps(self.payload)
        cases = [
            base[:-1] + ', "schema_version": "1.0.0"}',
            base.replace('"deflection_mm": 1.0', '"deflection_mm": 99.0, "deflection_mm": 1.0', 1),
            base.replace('"os": "Linux"', '"os": "Other", "os": "Linux"', 1),
        ]
        for raw in cases:
            with self.subTest(raw=raw[:80]):
                self.assertNotEqual(raw, base)
                self.assertFailed(self.verify(raw), "DUPLICATE_JSON_KEY")

    def test_noncanonical_manifest_paths_rejected(self) -> None:
        sub = self.artifacts / "sub"
        sub.mkdir()
        (sub / "spec.txt").write_bytes(self.spec.read_bytes())
        bad_paths = [
            "sub" + chr(92) + "spec.txt",
            "./sub/spec.txt",
            "sub/../sub/spec.txt",
            "sub//spec.txt",
            "sub/spec.txt/",
            " sub/spec.txt",
            "../artifacts/sub/spec.txt",
            str(sub / "spec.txt"),
        ]
        for bad in bad_paths:
            for local in (True, False):
                with self.subTest(path=bad, local=local):
                    self.payload["artifacts"] = [self.entry(bad, actual=sub / "spec.txt")]
                    report = verify_report_data(
                        self.payload,
                        artifacts_dir=self.artifacts if local else None,
                        policy=self.policy,
                    )
                    self.assertFailed(report, "UNSAFE_ARTIFACT_PATH")

        self.payload["artifacts"] = [self.entry("sub/spec.txt")]
        self.policy["required_artifact_paths"] = ["sub/spec.txt"]
        self.assertEqual(self.verify().verdict, VERIFIED)

    def test_noncanonical_and_duplicate_policy_paths_rejected(self) -> None:
        for paths in (
            ["sub" + chr(92) + "spec.txt"],
            ["./spec.txt"],
            ["sub/../spec.txt"],
            ["spec.txt", "spec.txt"],
        ):
            with self.subTest(paths=paths):
                self.policy["required_artifact_paths"] = paths
                self.assertFailed(self.verify(), "INVALID_POLICY")

    def test_duplicate_manifest_targets_rejected(self) -> None:
        self.payload["artifacts"].append(dict(self.payload["artifacts"][0]))
        self.assertFailed(self.verify(), "DUPLICATE_ARTIFACT_PATH")
        self.assertFailed(
            verify_report_data(self.payload, policy=self.policy), "DUPLICATE_ARTIFACT_PATH"
        )

        alias = self.artifacts / "alias.txt"
        alias.symlink_to(self.spec)
        self.payload["artifacts"] = [self.entry(), self.entry("alias.txt")]
        self.assertFailed(self.verify(), "DUPLICATE_ARTIFACT_PATH")

    def test_conflicting_path_fields_are_not_normalized_together(self) -> None:
        self.payload["artifacts"][0]["relative_path"] = "./spec.txt"
        self.assertFailed(self.verify(), "CONTRADICTORY_ARTIFACT_PATH")


class TestAtomicPrivateOutputs(SecurityFixture):
    flags = ("--json-out", "--md-out", "--explain-markdown", "--explain-json", "--prompt-bundle")

    def test_all_outputs_are_private_and_replace_existing_files(self) -> None:
        self.save()
        args: list[str] = []
        paths: list[Path] = []
        for index, flag in enumerate(self.flags):
            path = self.root / f"output-{index}"
            if index % 2:
                path.write_text("old", encoding="utf-8")
                path.chmod(0o644)
            paths.append(path)
            args.extend([flag, str(path)])
        code, _, err = self.cli(*args, "--policy", str(self.policy_path))
        self.assertEqual(code, 0, err)
        for path in paths:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertNotEqual(path.read_text(encoding="utf-8"), "old")
        self.assertEqual(list(self.root.glob(".gk-guardian-*")), [])

    def test_symlink_and_fifo_destinations_rejected_for_all_outputs(self) -> None:
        self.save()
        target = self.root / "target.txt"
        target.write_text("keep", encoding="utf-8")
        link = self.root / "link"
        link.symlink_to(target)
        dangling = self.root / "dangling"
        dangling.symlink_to(self.root / "absent")
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        directory = self.root / "directory"
        directory.mkdir()
        for flag in self.flags:
            for destination in (link, dangling, fifo, directory):
                with self.subTest(flag=flag, destination=destination.name), no_hang():
                    code, _, err = self.cli(flag, str(destination))
                    self.assertEqual(code, 1)
                    self.assertIn("Refusing to write", err)
                    self.assertNotIn("Traceback", err)
        self.assertEqual(target.read_text(encoding="utf-8"), "keep")
        self.assertTrue(link.is_symlink())
        self.assertFalse((self.root / "absent").exists())
        self.assertTrue(stat.S_ISFIFO(fifo.lstat().st_mode))

    def test_failed_write_preserves_existing_file_and_cleans_up(self) -> None:
        self.save()
        destination = self.root / "existing.json"
        destination.write_text("original", encoding="utf-8")
        for target in ("gk_guardian.io_safety.os.fsync", "gk_guardian.io_safety.os.replace"):
            with self.subTest(target=target):
                with unittest.mock.patch(target, side_effect=OSError(28, "No space left on device")):
                    code, _, err = self.cli("--json-out", str(destination))
                self.assertEqual(code, 1)
                self.assertNotIn("Traceback", err)
                self.assertEqual(destination.read_text(encoding="utf-8"), "original")
                self.assertEqual(list(self.root.glob(".gk-guardian-*")), [])

        with self.assertRaises(UnicodeEncodeError):
            write_report_output(destination, chr(0xD800), input_path=self.report_path)
        self.assertEqual(destination.read_text(encoding="utf-8"), "original")

    def test_writer_rechecks_destination_before_replacing(self) -> None:
        destination = self.root / "result"
        target = self.root / "target"
        target.write_text("keep", encoding="utf-8")
        real_fsync = os.fsync

        def swap(fd: int) -> None:
            real_fsync(fd)
            destination.symlink_to(target)

        with unittest.mock.patch("gk_guardian.io_safety.os.fsync", side_effect=swap):
            with self.assertRaises(io_safety.UnsafeDestinationError):
                io_safety.atomic_write_private(destination, "new")
        self.assertEqual(target.read_text(encoding="utf-8"), "keep")
        self.assertEqual(list(self.root.glob(".gk-guardian-*")), [])

    def test_existing_overwrite_guard_still_protects_duplicate_key_input(self) -> None:
        self.save()
        raw = json.dumps(self.payload)
        external = self.root / "external-evidence.txt"
        external.write_text("evidence", encoding="utf-8")
        raw = raw[:-1] + ', "source_artifacts": ' + json.dumps([str(external)]) + ', "source_artifacts": []}'
        self.report_path.write_text(raw, encoding="utf-8")
        with self.assertRaises(UnsafeOutputPathError):
            write_report_output(external, "overwrite", input_path=self.report_path)
        self.assertEqual(external.read_text(encoding="utf-8"), "evidence")


class TestLinearSafetyScanning(unittest.TestCase):
    def test_adversarial_inputs_complete_quickly(self) -> None:
        cases = (
            "<untrusted " * 2000,
            "not approved " * (16000 // 13),
            "<|" * 10000,
            "<" + " " * 20000,
        )
        for text in cases:
            with self.subTest(prefix=text[:15]):
                start = time.perf_counter()
                check_explanation_safety(text, 0)
                elapsed = time.perf_counter() - start
                self.assertLess(elapsed, 0.5)

    def test_detection_is_preserved_and_oversized_text_fails_closed(self) -> None:
        for text in ("<untrusted data>", "</system>", "< / untrusted>", "<|im_start|>"):
            with self.subTest(text=text):
                self.assertIn("delimiter_breakout", detect_prompt_injection(text))
        self.assertEqual(detect_prompt_injection("<untrusted without closing delimiter"), ())
        self.assertEqual(check_explanation_safety("This is not approved.", 0), [])
        self.assertTrue(check_explanation_safety("This design is approved.", 0))
        self.assertTrue(check_explanation_safety("a" * 70000, 0))


if __name__ == "__main__":
    unittest.main()
