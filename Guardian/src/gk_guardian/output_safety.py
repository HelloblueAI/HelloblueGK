"""Shared neutralization of untrusted text rendered as Markdown or terminal output."""

from __future__ import annotations

import html
import re
from typing import Any

_BACKSLASH = chr(92)
_TICK = chr(96)
_ESC = chr(27)
_MARKDOWN_CHARS = frozenset(chr(code) for code in (92, 96, 42, 95, 91, 93, 124, 35, 33, 126))


def _terminal_pattern() -> re.Pattern[str]:
    esc = re.escape(_ESC)
    string_start = "(?:" + esc + "(?:]|P|X|^|_)|[" + "".join(chr(c) for c in (0x90, 0x98, 0x9D, 0x9E, 0x9F)) + "])"
    terminators = chr(7) + _ESC + chr(0x9C)
    string_end = "(?:" + chr(7) + "|" + esc + re.escape(_BACKSLASH) + "|" + chr(0x9C) + "|$)"
    strings = string_start + "[^" + terminators + "]*" + string_end
    csi = "(?:" + esc + re.escape("[") + "|" + chr(0x9B) + ")[0-?]*[ -/]*[@-~]"
    other = esc + "[@-_]"
    return re.compile(strings + "|" + csi + "|" + other)


_TERMINAL_SEQUENCES = _terminal_pattern()


def strip_terminal_controls(value: Any, *, preserve_newlines: bool = False) -> str:
    """Remove terminal escape sequences and replace nonprintable characters."""
    text = _TERMINAL_SEQUENCES.sub("", str(value))
    return "".join(
        ch if ch.isprintable() or (preserve_newlines and ch == chr(10)) else " "
        for ch in text
    )


def _word_char(ch: str) -> bool:
    return bool(ch) and (ch.isalnum() or ch == "_")


def _preserve_benign(text: str, index: int) -> bool:
    ch = text[index]
    if ch == "_":
        before = text[index - 1] if index > 0 else ""
        after = text[index + 1] if index + 1 < len(text) else ""
        return _word_char(before) and _word_char(after)
    if ch in "[]":
        return True
    if ch == "#":
        return index > 0
    return False


_LINK_END = re.compile("](?=[([:])")


def escape_markdown(value: Any, *, preserve_benign: bool = False) -> str:
    """Escape untrusted text for Markdown, HTML, tables, and terminal display."""
    text = strip_terminal_controls(value)
    out: list[str] = []
    for index, ch in enumerate(text):
        if ch in "&<>":
            out.append(html.escape(ch, quote=False))
        elif ch in _MARKDOWN_CHARS and not (preserve_benign and _preserve_benign(text, index)):
            out.append(_BACKSLASH + ch)
        else:
            out.append(ch)
    escaped = "".join(out)
    if preserve_benign:
        # Closing brackets followed by a link destination or reference delimiter
        # create links. Standalone brackets, such as units in brackets, remain literal.
        escaped = _LINK_END.sub(lambda match: _BACKSLASH + match.group(0), escaped)
    return escaped


def markdown_text(value: Any) -> str:
    """Render a verification-report value as inert Markdown text."""
    return escape_markdown(value, preserve_benign=True)


def markdown_code(value: Any) -> str:
    """Render a verification-report value inside an existing single-backtick code span."""
    text = strip_terminal_controls(value)
    # Code spans are literal, but backticks and table separators can still
    # terminate the span or alter the surrounding table.
    text = text.replace(_TICK, "'").replace("|", "&#124;")
    # Neutralize markup even inside code spans, so the rendered source contains
    # no raw HTML or Markdown link syntax.
    text = text.replace("<", "&lt;").replace(">", "&gt;")
    return text.replace("[", "&#91;").replace("]", "&#93;")
