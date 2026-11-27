"""Maven coordinate policy validation for JVM-language dependencies.

Student- and instructor-supplied Java dependencies are untrusted input.
Only plain ``groupId:artifactId:version[:classifier]`` coordinates are
accepted — anything that could redirect resolution away from the
operator-approved Maven repository or smuggle a URL/path/shell syntax
is rejected:

- options (``-D…``, ``--…``) — any line starting with ``-``;
- URLs, schemes, ``@`` references, local/relative paths;
- shell metacharacters (``$``, backtick, ``\\``, whitespace inside a
  segment, quotes).

Segment syntax follows Maven's own rules loosely: groupId/artifactId
are dot-separated Java identifiers; version is a non-empty token of
``[A-Za-z0-9._+~-]`` (covers releases, snapshots ``-SNAPSHOT``, and
common suffixes); an optional fourth segment is the classifier.
Transitive resolution and authoritative syntax checks are left to
Maven — this module enforces *policy*, not full POM grammar.
"""

import re

from cornmark_runner.requirements import RequirementsError

MAX_REQUIREMENT_LINE_LENGTH = 2000
MAX_REQUIREMENTS_BYTES = 256 * 1024

_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._~-]*$")
_GROUP_ID = re.compile(r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)+$")
_ARTIFACT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+~-]*$")
_BANNED_SUBSTRINGS = ("$", "`", "\\", '"', "'", ";", "|")


def _fail(message: str, *, line: int | None = None) -> None:
    raise RequirementsError(message, line=line)


def _strip_comment(line: str) -> str:
    """Remove a trailing ``#`` comment (no quoting rules in coord files)."""
    idx = line.find("#")
    return line if idx < 0 else line[:idx]


def _check_coordinate(spec: str, *, line_no: int) -> str:
    if len(spec) > MAX_REQUIREMENT_LINE_LENGTH:
        _fail("dependency line is too long.", line=line_no)
    for bad in _BANNED_SUBSTRINGS:
        if bad in spec:
            _fail(f"character {bad!r} is not allowed in dependencies.", line=line_no)
    if "://" in spec or " @ " in spec:
        _fail("URLs and 'name @ url' references are not allowed.", line=line_no)
    parts = spec.split(":")
    if len(parts) not in (3, 4):
        _fail(
            "expected a Maven coordinate 'groupId:artifactId:version[:classifier]'.",
            line=line_no,
        )
    group_id, artifact_id, version, *rest = parts
    classifier = rest[0] if rest else ""
    if not _GROUP_ID.match(group_id):
        _fail("groupId must be dot-separated identifiers.", line=line_no)
    if not _ARTIFACT_ID.match(artifact_id):
        _fail("artifactId must be a valid Maven artifact identifier.", line=line_no)
    if not _VERSION.match(version):
        _fail("version must be a non-empty Maven version token.", line=line_no)
    if classifier and not _SEGMENT.match(classifier):
        _fail("classifier must be a valid Maven classifier token.", line=line_no)
    canonical = ":".join([group_id, artifact_id, version] + ([classifier] if classifier else []))
    return canonical


def validate_dependencies(text: str | None) -> list[str]:
    """Validate dependency text; return normalized coordinate lines."""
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
        lines.append(_check_coordinate(cleaned, line_no=line_no))
    return lines


def dependencies_to_text(lines: list[str]) -> str:
    """Render validated lines back to manifest content."""
    return "\n".join(lines) + ("\n" if lines else "")


def dependency_key(line: str) -> str:
    """``groupId:artifactId`` identity for instructor-conflict checks.

    Maven coordinates are case-sensitive, so no lowercasing — unlike
    PEP 503 names there is no canonical-fold rule to apply.
    """
    parts = line.split(":")
    if len(parts) < 2:
        return ""
    return f"{parts[0]}:{parts[1]}"
