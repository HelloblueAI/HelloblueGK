"""Bounded, regular-file input and private atomic output for GK Guardian."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
from typing import Any, BinaryIO

MIB = 1024 * 1024
MAX_REPORT_BYTES = 8 * MIB
MAX_POLICY_BYTES = 2 * MIB
MAX_METADATA_BYTES = 2 * MIB
MAX_JSON_DEPTH = 64
MAX_JSON_NODES = 200_000
MAX_CSV_ROWS = 5_000
MAX_CSV_COLUMNS = 32
MAX_CSV_FIELD_CHARS = 16_384
MAX_METRICS = 5_000
MAX_BENCHMARKS = 5_000
MAX_ARTIFACTS = 5_000
MAX_DIRECTORY_ENTRIES = 10_000
MAX_ARTIFACT_BYTES = 256 * MIB
MAX_TOTAL_ARTIFACT_BYTES = 1024 * MIB
MAX_PATH_BYTES = 4096
MAX_FILENAME_BYTES = 255

_SURROGATE_RE = re.compile("[\ud800-\udfff]")
_JSON_TOKENS = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"|[\[\]{}]', re.DOTALL)


class InputSafetyError(ValueError):
    """An input violates a file, size, structure, or path safety requirement."""

    def __init__(self, message: str, code: str = "UNSAFE_INPUT") -> None:
        super().__init__(message)
        self.code = code


class DuplicateJSONKeyError(InputSafetyError):
    """A JSON object declares the same key more than once."""

    def __init__(self, key: str) -> None:
        super().__init__(f"JSON contains duplicate key {key!r}.", "DUPLICATE_JSON_KEY")


class UnsafeDestinationError(ValueError):
    """An output destination is a symlink or is not a regular file."""


def has_surrogate(text: str) -> bool:
    return _SURROGATE_RE.search(text) is not None


def validate_filesystem_path(path: str | Path) -> Path:
    """Reject paths that the operating system cannot safely interpret."""
    text = os.fspath(path)
    if not isinstance(text, str):
        raise InputSafetyError("Filesystem path must be text.", "UNSAFE_PATH")
    if "\x00" in text:
        raise InputSafetyError("Filesystem path contains a NUL character.", "UNSAFE_PATH")
    if has_surrogate(text):
        raise InputSafetyError("Filesystem path contains a lone Unicode surrogate.", "UNSAFE_PATH")
    if len(text.encode("utf-8")) > MAX_PATH_BYTES:
        raise InputSafetyError(
            f"Filesystem path exceeds {MAX_PATH_BYTES} bytes.", "UNSAFE_PATH"
        )
    for part in re.split(r"[/\\]" if os.name == "nt" else "/", text):
        if len(part.encode("utf-8")) > MAX_FILENAME_BYTES:
            raise InputSafetyError(
                f"Filename exceeds {MAX_FILENAME_BYTES} bytes.", "UNSAFE_PATH"
            )
    return Path(text)


def canonical_relative_path(raw: str) -> str | None:
    """Return raw only when it is a canonical POSIX relative path."""
    if not isinstance(raw, str) or not raw or raw != raw.strip():
        return None
    if "\\" in raw or raw.startswith("/"):
        return None
    if len(raw) > 1 and raw[1] == ":":
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw) or has_surrogate(raw):
        return None
    parts = raw.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    try:
        validate_filesystem_path(raw)
    except InputSafetyError:
        return None
    return raw


def _check_regular(info: os.stat_result, *, reject_hardlinks: bool, limit: int) -> None:
    if not stat.S_ISREG(info.st_mode):
        raise InputSafetyError("Input is not a regular file.", "NON_REGULAR_FILE")
    if reject_hardlinks and info.st_nlink != 1:
        raise InputSafetyError(
            "Hard-linked artifact files are rejected.", "ARTIFACT_HARDLINK_REJECTED"
        )
    if info.st_size > limit:
        raise InputSafetyError(f"Input file exceeds the limit of {limit} bytes.", "INPUT_LIMIT_EXCEEDED")


def _open_contained(base: Path, path: Path, flags: int) -> int:
    """Open an artifact without following any symlink below the resolved base directory."""
    parts = path.relative_to(base).parts
    if not parts:
        raise InputSafetyError("Artifact path does not name a file.", "UNSAFE_PATH")
    if os.open not in os.supports_dir_fd or not hasattr(os, "O_DIRECTORY"):
        return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0))
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    current = os.open(base, directory_flags)
    try:
        for part in parts[:-1]:
            following = os.open(part, directory_flags, dir_fd=current)
            os.close(current)
            current = following
        return os.open(parts[-1], flags | getattr(os, "O_NOFOLLOW", 0), dir_fd=current)
    finally:
        os.close(current)


@contextmanager
def open_regular_file(
    path: str | Path,
    *,
    limit: int,
    reject_hardlinks: bool = False,
    base_dir: Path | None = None,
) -> Iterator[tuple[BinaryIO, os.stat_result]]:
    """Open a regular file without blocking on FIFOs and verify the opened descriptor."""
    target = validate_filesystem_path(path)
    before = os.lstat(target) if base_dir is not None else os.stat(target)
    _check_regular(before, reject_hardlinks=reject_hardlinks, limit=limit)
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_BINARY", 0) | getattr(os, "O_NOCTTY", 0)
    fd = _open_contained(base_dir, target, flags) if base_dir is not None else os.open(target, flags)
    try:
        info = os.fstat(fd)
        _check_regular(info, reject_hardlinks=reject_hardlinks, limit=limit)
        if (info.st_dev, info.st_ino) != (before.st_dev, before.st_ino):
            raise InputSafetyError("Input file changed while it was being opened.")
        handle = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
    with handle:
        yield handle, info


def read_regular_file(path: str | Path, *, limit: int = MAX_REPORT_BYTES) -> bytes:
    """Read at most limit bytes from a regular file."""
    with open_regular_file(path, limit=limit) as (handle, _):
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise InputSafetyError(
            f"Input file exceeds the limit of {limit} bytes.", "INPUT_LIMIT_EXCEEDED"
        )
    return data


def hash_artifact(base: Path, path: Path, *, limit: int = MAX_ARTIFACT_BYTES) -> tuple[str, int]:
    """Hash a contained, singly linked regular artifact and return its digest and size."""
    digest = hashlib.sha256()
    total = 0
    effective = min(limit, MAX_ARTIFACT_BYTES)
    with open_regular_file(
        path, limit=effective, reject_hardlinks=True, base_dir=base
    ) as (handle, info):
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > effective:
                raise InputSafetyError(
                    f"Artifact exceeds the limit of {effective} bytes.", "INPUT_LIMIT_EXCEEDED"
                )
            digest.update(chunk)
        after = os.fstat(handle.fileno())
        _check_regular(after, reject_hardlinks=True, limit=effective)
        if total != info.st_size or after.st_size != info.st_size:
            raise InputSafetyError("Artifact changed while it was being read.")
    return digest.hexdigest(), total


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateJSONKeyError(key)
        result[key] = value
    return result


def parse_finite_float(value: str) -> float:
    """Parse a decimal float, rejecting overflow and nonzero values that underflow to zero."""
    number = float(value)
    if not math.isfinite(number):
        raise InputSafetyError("Numeric value is outside the finite floating-point range.")
    if number == 0.0:
        mantissa = re.split("[eE]", value, maxsplit=1)[0]
        if any(ch in "123456789" for ch in mantissa):
            raise InputSafetyError("Nonzero numeric value underflows to zero.")
    from .numeric_precision import preserve_decimal

    try:
        return preserve_decimal(number, value)
    except ValueError as exc:
        raise InputSafetyError(str(exc), "INPUT_LIMIT_EXCEEDED") from exc


def _parse_int(value: str) -> int:
    from .numeric_precision import bounded_decimal

    number = int(value)
    try:
        bounded_decimal(value)
    except ValueError as exc:
        raise InputSafetyError(str(exc), "INPUT_LIMIT_EXCEEDED") from exc
    try:
        float(number)
    except OverflowError as exc:
        raise InputSafetyError("Integer is outside the finite floating-point range.") from exc
    return number


def _reject_constant(value: str) -> Any:
    raise InputSafetyError(f"JSON contains non-finite number {value}.")


def check_json_depth(text: str, *, limit: int = MAX_JSON_DEPTH) -> None:
    """Check nesting before decoding, ignoring brackets inside JSON strings."""
    depth = 0
    for match in _JSON_TOKENS.finditer(text):
        token = match.group(0)
        if token == "[" or token == "{":
            depth += 1
            if depth > limit:
                raise InputSafetyError(
                    f"JSON nesting exceeds the limit of {limit} levels.", "INPUT_LIMIT_EXCEEDED"
                )
        elif token == "]" or token == "}":
            depth -= 1


def _check_text(value: str) -> None:
    if "\x00" in value:
        raise InputSafetyError("Input text contains a NUL character.")
    if has_surrogate(value):
        raise InputSafetyError("Input text contains a lone Unicode surrogate.")


def _children(value: Any) -> list[Any]:
    if isinstance(value, Mapping):
        children: list[Any] = []
        for key, item in value.items():
            if isinstance(key, str):
                _check_text(key)
            children.append(item)
        return children
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def _check_scalar(value: Any, *, allow_nonfinite: bool) -> None:
    if isinstance(value, str):
        _check_text(value)
    elif isinstance(value, bool) or value is None:
        return
    elif isinstance(value, int):
        try:
            float(value)
        except OverflowError as exc:
            raise InputSafetyError("Integer is outside the finite floating-point range.") from exc
    elif isinstance(value, float) and not math.isfinite(value) and not allow_nonfinite:
        raise InputSafetyError("Input contains a non-finite number.")


def validate_structure(value: Any, *, allow_nonfinite: bool = False) -> None:
    """Iteratively validate depth, node count, text, and numeric range of decoded input."""
    stack: list[tuple[Any, int]] = [(value, 0)]
    count = 0
    while stack:
        node, depth = stack.pop()
        count += 1
        if count > MAX_JSON_NODES:
            raise InputSafetyError(
                f"Input exceeds the limit of {MAX_JSON_NODES} values.", "INPUT_LIMIT_EXCEEDED"
            )
        if isinstance(node, (Mapping, list, tuple)):
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise InputSafetyError(
                    f"JSON nesting exceeds the limit of {MAX_JSON_DEPTH} levels.",
                    "INPUT_LIMIT_EXCEEDED",
                )
            if len(node) + len(stack) + count > MAX_JSON_NODES:
                raise InputSafetyError(
                    f"Input exceeds the limit of {MAX_JSON_NODES} values.",
                    "INPUT_LIMIT_EXCEEDED",
                )
            stack.extend((child, depth) for child in _children(node))
        else:
            _check_scalar(node, allow_nonfinite=allow_nonfinite)


def parse_json(
    text: str,
    *,
    object_hook: Callable[[list[tuple[str, Any]]], dict[str, Any]] = unique_object,
    allow_nonfinite: bool = False,
    max_bytes: int = MAX_REPORT_BYTES,
) -> Any:
    """Parse bounded JSON with unique keys and strict numeric handling."""
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise InputSafetyError("Input text contains a lone Unicode surrogate.") from exc
    if size > max_bytes:
        raise InputSafetyError(
            f"Input exceeds the limit of {max_bytes} bytes.", "INPUT_LIMIT_EXCEEDED"
        )
    check_json_depth(text)
    try:
        data = json.loads(
            text,
            object_pairs_hook=object_hook,
            parse_float=parse_finite_float,
            parse_int=_parse_int,
            parse_constant=float if allow_nonfinite else _reject_constant,
        )
    except RecursionError as exc:
        raise InputSafetyError("JSON nesting is too deep.") from exc
    validate_structure(data, allow_nonfinite=allow_nonfinite)
    return data


def check_output_destination(path: str | Path) -> Path:
    """Require an absent or regular destination; never follow a final symlink."""
    try:
        target = validate_filesystem_path(path)
    except InputSafetyError as exc:
        raise UnsafeDestinationError(f"Refusing to write output: {exc}") from exc
    if not str(path) or str(path).endswith(os.sep):
        raise UnsafeDestinationError(f"Refusing to write output '{path}': destination is not a file.")
    try:
        info = os.lstat(target)
    except FileNotFoundError:
        return target
    if stat.S_ISLNK(info.st_mode):
        raise UnsafeDestinationError(
            f"Refusing to write output '{path}': destination is a symbolic link."
        )
    if not stat.S_ISREG(info.st_mode):
        raise UnsafeDestinationError(
            f"Refusing to write output '{path}': destination is not a regular file."
        )
    return target


def _create_temp(parent: Path) -> tuple[int, Path]:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_BINARY", 0)
    for _ in range(100):
        temp = parent / (".gk-guardian-" + secrets.token_hex(12) + ".tmp")
        try:
            return os.open(temp, flags, 0o600), temp
        except FileExistsError:
            continue
    raise FileExistsError("Could not create a temporary output file.")


def atomic_write_private(path: str | Path, text: str) -> None:
    """Atomically replace a regular output file with a private UTF-8 file."""
    target = check_output_destination(path)
    data = text.encode("utf-8")
    fd, temp = _create_temp(target.parent)
    try:
        try:
            handle = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)
            raise
        with handle:
            if hasattr(os, "fchmod"):
                os.fchmod(handle.fileno(), 0o600)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        check_output_destination(target)
        os.replace(temp, target)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            # A successful os.replace already moved the temporary file.
            pass
