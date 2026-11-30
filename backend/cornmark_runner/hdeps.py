"""Hackage dependency policy for Haskell code projects.

Student- and instructor-supplied Haskell dependencies are untrusted
input. Only plain Hackage package targets are accepted — anything that
could redirect resolution away from the operator-approved Hackage index
or smuggle a URL/path/shell syntax is rejected:

- options or flags (any line starting with ``-``);
- URLs, schemes, ``@`` references, local/relative paths;
- shell metacharacters, quotes, whitespace inside a spec.

Accepted line shapes are deliberately small (ADR 0091):

- ``name`` — newest compatible Hackage release at install time;
- ``name==version`` — an exact package version.

The manifest is rendered to ``cabal install --lib`` targets as
``name`` or ``name-version``. Cabal performs the authoritative package
parse/resolution — this module enforces *policy*, not full Cabal
grammar.
"""

import re
from typing import NoReturn

from cornmark_runner.requirements import RequirementsError

MAX_REQUIREMENT_LINE_LENGTH = 2000
MAX_REQUIREMENTS_BYTES = 256 * 1024

_PKG_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9-]*$")
_VERSION = re.compile(r"^[0-9][A-Za-z0-9._+-]*$")
_SPEC = re.compile(r"^([A-Za-z][A-Za-z0-9-]*)(?:==([0-9][A-Za-z0-9._+-]*))?$")
_BANNED_SUBSTRINGS = ("$", "`", "\\", '"', "'", ";", "|")


def _fail(message: str, *, line: int | None = None) -> NoReturn:
    raise RequirementsError(message, line=line)


def _strip_comment(line: str) -> str:
    """Remove a trailing ``#`` comment (package specs contain no ``#``)."""
    idx = line.find("#")
    return line if idx < 0 else line[:idx]


def _check_spec(spec: str, *, line_no: int) -> str:
    if len(spec) > MAX_REQUIREMENT_LINE_LENGTH:
        _fail("dependency line is too long.", line=line_no)
    for bad in _BANNED_SUBSTRINGS:
        if bad in spec:
            _fail(f"character {bad!r} is not allowed in dependencies.", line=line_no)
    if "://" in spec or " @ " in spec:
        _fail("URLs and 'name @ url' references are not allowed.", line=line_no)
    match = _SPEC.match(spec)
    if match is None:
        _fail(
            "expected a Hackage package 'name' or exact pin 'name==version'.",
            line=line_no,
        )
    name, version = match.group(1), match.group(2)
    if not _PKG_NAME.match(name):
        _fail("package name must be a Hackage package identifier.", line=line_no)
    if version is not None and not _VERSION.match(version):
        _fail("version must be a non-empty Hackage version token.", line=line_no)
    return f"{name}=={version}" if version is not None else name


def validate_dependencies(text: str | None) -> list[str]:
    """Validate dependency text; return normalized spec lines."""
    if text is None:
        return []
    if not isinstance(text, str):
        _fail("dependencies must be text.")
    if len(text.encode("utf-8")) > MAX_REQUIREMENTS_BYTES:
        _fail("dependencies payload is too large.")
    lines: list[str] = []
    for line_no, raw in enumerate(text.splitlines(), start=1):
        if raw.rstrip().endswith("\\"):
            _fail("line continuations are not supported.", line=line_no)
        cleaned = _strip_comment(raw).strip()
        if not cleaned:
            continue
        if cleaned.startswith("-"):
            _fail("options are not allowed in dependencies.", line=line_no)
        lines.append(_check_spec(cleaned, line_no=line_no))
    return lines


def dependencies_to_text(lines: list[str]) -> str:
    """Render validated lines back to manifest content."""
    return "\n".join(lines) + ("\n" if lines else "")


def dependency_key(line: str) -> str:
    """Hackage package identity for instructor-conflict checks.

    Hackage package names are case-insensitive, so the key is the
    lowercased package-name portion (version is intentionally ignored —
    the same package at a different pin is still the same dependency).
    """
    name = line.split("==", 1)[0].strip()
    return name.lower() if name else ""


def cabal_target(line: str) -> str:
    """Render one validated spec as a ``cabal install`` target."""
    name, sep, version = line.partition("==")
    return f"{name}-{version}" if sep else name
