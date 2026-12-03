"""Go module dependency policy validation.

Student- and instructor-supplied Go dependencies are untrusted input.
Only ``module/path@version`` module requirements are accepted — anything
that could redirect resolution away from the operator-approved Go module
proxy or smuggle a URL/path/shell syntax is rejected:

- URLs, schemes, ``git:``/``file:``/``replace:`` directives, local or
  relative paths (any ``:`` or ``//``);
- shell metacharacters and whitespace;
- unpinned specs (every requirement must name an exact semver version —
  ``latest``, branches, and pseudo-version queries are not accepted).

Module paths follow the proxy's module-path rules loosely: slash-
separated identifier-ish segments whose first element contains a dot
(the domain), matching how ``proxy.golang.org`` serves modules. Version
syntax follows semantic versioning with the mandatory ``v`` prefix
(``vMAJOR.MINOR.PATCH`` plus optional pre-release/build suffixes).
Transitive resolution and authoritative syntax checks are left to the
Go toolchain — this module enforces *policy*, not full module grammar.
"""

import re

from cornmark_runner.requirements import RequirementsError

MAX_REQUIREMENT_LINE_LENGTH = 2000
MAX_REQUIREMENTS_BYTES = 256 * 1024

_SEGMENT = r"[A-Za-z0-9][A-Za-z0-9._~-]*"
_MODULE = re.compile(rf"^{_SEGMENT}(?:/{_SEGMENT})+$")
_VERSION = re.compile(
    r"^v\d+\.\d+\.\d+(?:-[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?(?:\+[0-9A-Za-z]+(?:[.-][0-9A-Za-z]+)*)?$"
)
_BANNED_SUBSTRINGS = ("$", "`", "\\", '"', "'", ";", "&", "(", ")", "{", "}", "[", "]", "?", "!")


def _fail(message: str, *, line: int | None = None) -> None:
    raise RequirementsError(message, line=line)


def _strip_comment(line: str) -> str:
    """Remove a trailing ``#`` comment (``#`` is never legal in a spec)."""
    idx = line.find("#")
    return line if idx < 0 else line[:idx]


def _check_spec(spec: str, *, line_no: int) -> str:
    if len(spec) > MAX_REQUIREMENT_LINE_LENGTH:
        _fail("dependency line is too long.", line=line_no)
    for bad in _BANNED_SUBSTRINGS:
        if bad in spec:
            _fail(f"character {bad!r} is not allowed in dependencies.", line=line_no)
    if ":" in spec or "//" in spec:
        _fail("URLs and protocol specs are not allowed.", line=line_no)
    if spec.startswith((".", "/", "-")):
        _fail("local/relative paths and options are not allowed.", line=line_no)

    module, sep, version = spec.rpartition("@")
    if not sep or not module or not version:
        _fail("expected 'module/path@version' with a pinned version.", line=line_no)
    if not _MODULE.match(module):
        _fail("module path must be a valid Go module path.", line=line_no)
    first = module.split("/", 1)[0]
    if "." not in first:
        _fail("module path must start with a domain containing a dot.", line=line_no)
    if not _VERSION.match(version):
        _fail("version must be an exact semantic version like 'v1.2.3'.", line=line_no)
    return f"{module}@{version}"


def validate_dependencies(text: str | None) -> list[str]:
    """Validate dependency text; return normalized requirement lines."""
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
        lines.append(_check_spec(cleaned, line_no=line_no))
    return lines


def dependencies_to_text(lines: list[str]) -> str:
    """Render validated lines back to manifest content."""
    return "\n".join(lines) + ("\n" if lines else "")


def dependency_key(line: str) -> str:
    """Module path for instructor-conflict checks (version dropped)."""
    spec = line.strip()
    if not spec:
        return ""
    module, sep, _version = spec.rpartition("@")
    return (module if sep else spec).lower()
