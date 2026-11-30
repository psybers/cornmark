"""Racket package-catalog dependency policy (ADR 0092).

Student- and instructor-supplied Racket dependencies are untrusted input.
Each ``dependencies.txt`` line names a package from the configured
catalogs (pkgs.racket-lang.org by default) with an optional content
checksum pin::

    data
    math-lib:9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08

Catalog packages have no release version numbers — the catalog's
version *is* a content checksum (git SHA-1, 40 hex chars; SHA-256
catalogs use 64). The checksum becomes ``raco pkg install
--checksum <sum> <name>`` at install time.

Only bare catalog names are accepted — everything that could redirect
resolution away from the operator-approved catalogs or smuggle a
URL/path/flag is rejected:

- options (any line starting with ``-``);
- URLs, schemes, ``@``/``pkg:`` references, local/relative paths;
- shell metacharacters (``$``, backtick, ``\\``, whitespace inside a
  line, quotes, ``;``, ``|``);
- ``git``/``github``/``file``/``dir`` source syntax — catalog names only.

Transitive resolution and authoritative syntax checks are left to
``raco pkg`` — this module enforces *policy*, not catalog grammar, in
the same spirit as :mod:`cornmark_runner.maven`.
"""

import re

from cornmark_runner.requirements import RequirementsError

MAX_REQUIREMENT_LINE_LENGTH = 2000
MAX_REQUIREMENTS_BYTES = 256 * 1024
MAX_REQUIREMENT_LINES = 500

# Catalog package names are path-like identifiers: dot/dash/underscore
# segments, optionally ``author/pkg`` style with a single ``/``. No
# ``.``/``..`` segments, no leading/trailing separators.
_NAME_SEGMENT = r"[A-Za-z0-9][A-Za-z0-9._-]*"
_NAME = re.compile(rf"^{_NAME_SEGMENT}(/{_NAME_SEGMENT})*$")
_CHECKSUM = re.compile(r"^[0-9a-fA-F]{40}([0-9a-fA-F]{24})?$")
_BANNED_SUBSTRINGS = ("$", "`", "\\", '"', "'", ";", "|", "@", " ", "\t")


def _fail(message: str, *, line: int | None = None) -> None:
    raise RequirementsError(message, line=line)


def _strip_comment(line: str) -> str:
    """Remove a trailing ``#`` comment (no quoting rules in manifest)."""
    idx = line.find("#")
    return line if idx < 0 else line[:idx]


def _check_spec(spec: str, *, line_no: int) -> str:
    if len(spec) > MAX_REQUIREMENT_LINE_LENGTH:
        _fail("dependency line is too long.", line=line_no)
    for bad in _BANNED_SUBSTRINGS:
        if bad in spec:
            _fail(f"character {bad!r} is not allowed in dependencies.", line=line_no)
    if "://" in spec:
        _fail("URLs are not allowed in dependencies.", line=line_no)
    name, sep, checksum = spec.partition(":")
    if not name:
        _fail("missing package name.", line=line_no)
    if not _NAME.match(name):
        _fail("package name must be a catalog identifier.", line=line_no)
    if not sep:
        return name
    if not _CHECKSUM.match(checksum):
        _fail(
            "checksum pin must be 40 or 64 hexadecimal characters.",
            line=line_no,
        )
    return f"{name}:{checksum.lower()}"


def validate_dependencies(text: str | None) -> list[str]:
    """Validate dependency text; return normalized ``name[:checksum]`` lines."""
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
        if len(lines) > MAX_REQUIREMENT_LINES:
            _fail("too many dependency lines.", line=line_no)
    return lines


def dependencies_to_text(lines: list[str]) -> str:
    """Render validated lines back to manifest content."""
    return "\n".join(lines) + ("\n" if lines else "")


def dependency_key(line: str) -> str:
    """Package-name identity for instructor-conflict checks.

    Catalog names are matched case-insensitively in practice; the
    checksum pin is ignored — the conflict rule cares that the same
    package is mandated, not which revision.
    """
    name = line.split(":", 1)[0]
    return name.lower()
