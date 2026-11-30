"""npm dependency policy validation for JavaScript dependencies.

Student- and instructor-supplied JavaScript dependencies are untrusted
input. Only plain ``name`` or ``name@range`` npm package specs are
accepted — anything that could redirect resolution away from the
operator-approved npm registry or smuggle a URL/path/shell syntax is
rejected:

- options (``-D…``, ``--…``) — any line starting with ``-``;
- URLs, schemes, ``git:``/``file:``/``npm:`` aliases (any ``:``),
  local/relative paths (a ``/`` is only legal as the scope separator);
- shell metacharacters (``$``, backtick, ``\\``, quotes, ``;``, ``|``,
  ``&``, parens, braces, brackets, ``?``, ``!``, whitespace);
- environment-variable expansion.

Name syntax follows npm's own rules loosely: an optional
``@scope/`` prefix, then a name of ``[A-Za-z0-9][A-Za-z0-9._-]*``
(npm registry names are lowercase by convention; uppercase is tolerated
for older packages). The optional version/range token after the last
``@`` accepts semver-ish single tokens — exact versions, ``^``/``~``
ranges, ``x`` wildcards, dist-tags (``latest``), and ``||`` unions —
but never whitespace, so hyphen-range forms with spaces are rejected.
Transitive resolution and authoritative syntax checks are left to npm —
this module enforces *policy*, not full npm spec grammar.
"""

import re

from cornmark_runner.requirements import RequirementsError

MAX_REQUIREMENT_LINE_LENGTH = 2000
MAX_REQUIREMENTS_BYTES = 256 * 1024

_SCOPE = re.compile(r"^@[A-Za-z0-9][A-Za-z0-9._-]*/")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_RANGE = re.compile(r"^[A-Za-z0-9._~^*+<>=|xX-]+$")
_BANNED_SUBSTRINGS = ("$", "`", "\\", '"', "'", ";", "&", "(", ")", "{", "}", "[", "]", "?", "!")


def _fail(message: str, *, line: int | None = None) -> None:
    raise RequirementsError(message, line=line)


def _strip_comment(line: str) -> str:
    """Remove a trailing ``#`` comment (no quoting rules in dep files)."""
    idx = line.find("#")
    return line if idx < 0 else line[:idx]


def _check_spec(spec: str, *, line_no: int) -> str:
    if len(spec) > MAX_REQUIREMENT_LINE_LENGTH:
        _fail("dependency line is too long.", line=line_no)
    for bad in _BANNED_SUBSTRINGS:
        if bad in spec:
            _fail(f"character {bad!r} is not allowed in dependencies.", line=line_no)
    if ":" in spec:
        _fail("URLs, aliases, and protocol specs are not allowed.", line=line_no)
    if "//" in spec or spec.startswith(".") or spec.startswith("/"):
        _fail("URLs and local/relative paths are not allowed.", line=line_no)

    rest = spec
    scope = ""
    scope_match = _SCOPE.match(rest)
    if scope_match:
        scope = scope_match.group(0)[:-1].lower()  # "@scope/name" → "@scope"
        rest = rest[scope_match.end() :]
    if "/" in rest:
        _fail("only scoped packages may contain '/'.", line=line_no)

    if "@" in rest:
        name, _, range_token = rest.rpartition("@")
        if not range_token:
            _fail("expected 'name@version' with a non-empty version.", line=line_no)
        if not _RANGE.match(range_token):
            _fail("version must be a single semver-ish token (no spaces).", line=line_no)
    else:
        name, range_token = rest, ""

    if not _NAME.match(name):
        _fail("package name must be a valid npm package identifier.", line=line_no)
    canonical_name = f"{scope}/{name}".lower() if scope else name.lower()
    return f"{canonical_name}@{range_token}" if range_token else canonical_name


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
    """Package name (scope included) for instructor-conflict checks.

    The ``@range`` suffix is stripped; a leading ``@`` only marks a
    scope, never a version, so the name is everything before the last
    ``@`` that is not at position 0 — or the whole line when the last
    ``@`` is the scope marker.
    """
    spec = line.strip()
    if not spec:
        return ""
    if spec.startswith("@"):
        slash = spec.find("/")
        if slash < 0:
            return ""
        rest = spec[slash + 1 :]
        at = rest.rfind("@")
        name = rest[:at] if at > 0 else rest
        return f"{spec[: slash + 1]}{name}".lower()
    at = spec.rfind("@")
    return (spec[:at] if at > 0 else spec).lower()
