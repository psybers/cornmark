"""``requirements.txt`` policy validation for the package pipeline.

Student- and instructor-supplied requirements are untrusted input. Only
plain PEP 508 requirement lines are accepted; everything that could
redirect resolution away from the operator-approved index or pull code
from an arbitrary location is rejected:

- options (``-e``/``--editable``, ``-r``/``--requirement``, ``-c``/
  ``--constraint``, ``-f``/``--find-links``, ``--index-url``,
  ``--extra-index-url``, ``--no-index``, ``--trusted-host``, ``-i``, …) —
  any line whose first non-space character is ``-``;
- direct references and URLs (``pkg @ https://…``, ``https://…``,
  ``git+…``, ``hg+…``, ``svn+…``, ``bzr+…``, ``file:…``, ``path/…``);
- local/relative paths (``./x``, ``../x``, ``/abs``, ``~``);
- environment-variable expansion (``$VAR``, ``${VAR}``) and shell
  metacharacters that have no place in a requirement line.

Markers (``; python_version < "3.13"``) and version specifiers are
allowed; pip performs the authoritative syntax parse at install time —
this module enforces *policy*, not full PEP 508 grammar.
"""

import re
from typing import NoReturn

MAX_REQUIREMENT_LINE_LENGTH = 2000
MAX_REQUIREMENTS_BYTES = 256 * 1024

_NAME_START = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")
# First character allowed immediately after the project name: extras,
# version specifier, marker, comma-separated specifier, or whitespace.
_NAME_TAIL_OK = set("[(<>=!~, \t;")
_HASH_FRAGMENT = re.compile(r"^--hash=[A-Za-z0-9]+:[0-9A-Fa-f]+$")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
# Anything that looks like it could smuggle a path or substitution.
_BANNED_SUBSTRINGS = ("$", "`", "\\")


class RequirementsError(ValueError):
    """A requirements file violated package-fetch policy."""

    def __init__(self, message: str, *, line: int | None = None) -> None:
        self.line = line
        prefix = f"line {line}: " if line is not None else ""
        super().__init__(prefix + message)


def _fail(message: str, *, line: int | None = None) -> NoReturn:
    raise RequirementsError(message, line=line)


def _strip_comment(line: str) -> str:
    """Remove a trailing ``#`` comment, respecting quoted marker strings.

    ``#`` inside a quoted environment-marker string is preserved; an
    unquoted ``#`` preceded by whitespace (or at line start) starts a
    comment per pip's requirements-file syntax.
    """
    in_quote: str | None = None
    for i, ch in enumerate(line):
        if in_quote:
            if ch == in_quote:
                in_quote = None
        elif ch in "\"'":
            in_quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def _check_requirement(spec: str, *, line_no: int) -> str:
    """Validate one requirement line's policy; return the clean line."""
    if len(spec) > MAX_REQUIREMENT_LINE_LENGTH:
        _fail("requirement line is too long.", line=line_no)
    stripped = spec.strip()
    if not stripped:
        return ""
    if stripped.startswith("-"):
        _fail(
            "pip options are not allowed (no editable/VCS/index/find-links/constraint overrides).",
            line=line_no,
        )
    for bad in _BANNED_SUBSTRINGS:
        if bad in stripped:
            _fail(f"character {bad!r} is not allowed in requirements.", line=line_no)
    if "://" in stripped or " @ " in stripped:
        _fail("direct URLs and 'name @ url' references are not allowed.", line=line_no)
    # Split off environment markers; policy checks apply to the
    # requirement portion only (markers are pip-parsed, never fetched).
    req_part, sep, marker = stripped.partition(";")
    req_part = req_part.strip()
    if not req_part:
        _fail("missing requirement before environment marker.", line=line_no)
    # Trailing pip options on the same line: only --hash fragments are
    # permitted (they strengthen, never weaken, index policy).
    hash_split = re.search(r"\s+(--\S*)", req_part)
    options = ""
    if hash_split:
        options = req_part[hash_split.start() :]
        req_part = req_part[: hash_split.start()].rstrip()
        for fragment in options.split():
            if not _HASH_FRAGMENT.match(fragment):
                _fail(f"option {fragment!r} is not allowed.", line=line_no)
    if _SCHEME.match(req_part):
        _fail("URL/scheme requirements (VCS, file:, http:) are not allowed.", line=line_no)
    if req_part.startswith((".", "/", "~")) or "/" in req_part or req_part.startswith(".."):
        _fail("local paths are not allowed as requirements.", line=line_no)
    name_match = _NAME_START.match(req_part)
    if not name_match:
        _fail("requirement does not start with a valid project name.", line=line_no)
    tail = req_part[name_match.end() :]
    if tail and tail[0] not in _NAME_TAIL_OK:
        _fail(f"unexpected character {tail[0]!r} after project name.", line=line_no)
    # Reassemble the canonical line (requirement + marker; hashes dropped
    # is NOT acceptable — keep them if present).
    canonical = req_part + (sep + marker if sep else "")
    if options:
        canonical = f"{canonical} {options.strip()}"
    return canonical


def validate_requirements(text: str | None) -> list[str]:
    """Validate requirements text; return normalized requirement lines.

    Blank lines and comments are dropped. Raises :class:`RequirementsError`
    on the first policy violation.
    """
    if text is None:
        return []
    if not isinstance(text, str):
        _fail("requirements must be text.")
    if len(text.encode("utf-8")) > MAX_REQUIREMENTS_BYTES:
        _fail("requirements payload is too large.")
    lines: list[str] = []
    for line_no, raw in enumerate(text.splitlines(), start=1):
        # pip treats a trailing backslash as a line continuation; we do
        # not support continuations, so reject them explicitly.
        if raw.rstrip().endswith("\\"):
            _fail("line continuations are not supported.", line=line_no)
        cleaned = _strip_comment(raw).strip()
        if not cleaned:
            continue
        canonical = _check_requirement(cleaned, line_no=line_no)
        if canonical:
            lines.append(canonical)
    return lines


def requirements_to_text(lines: list[str]) -> str:
    """Render validated lines back to requirements.txt content."""
    return "\n".join(lines) + ("\n" if lines else "")
